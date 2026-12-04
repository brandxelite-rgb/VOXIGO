"""Tenant-scoped Razorpay hosted Subscription Links without handling payment details."""
import base64
import hashlib
import hmac
import json
import re
import urllib.parse
import urllib.request
from core import Failure, uid, utc, value
from release import settings
from sales_gate import evidence_errors

ID = re.compile(r'[A-Za-z0-9_-]{12,80}')
SLUG = re.compile(r'[a-z0-9][a-z0-9_-]{0,39}')
PLAN_ID = re.compile(r'plan_[A-Za-z0-9]+')
SUB_ID = re.compile(r'sub_[A-Za-z0-9]+')
ACCOUNT_ID = re.compile(r'acc_[A-Za-z0-9]+')
STATES = {'created':'pending', 'authenticated':'pending', 'active':'active', 'pending':'past_due',
          'halted':'unpaid', 'cancelled':'canceled', 'completed':'completed', 'expired':'expired',
          'paused':'paused', 'resumed':'pending'}
EVENTS = {'subscription.' + n for n in ('authenticated','activated','charged','completed','updated',
          'pending','halted','cancelled','paused','resumed','expired')}
TERMINAL = {'canceled','completed','expired'}
WEIGHT = {'active':0,'pending':1,'past_due':2,'paused':3,'unpaid':4,'review':5,'completed':6,'expired':7,'canceled':8}
HOSTS = {'rzp.io','pay.razorpay.com'}

def init(store):
    with store.tx() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS razorpay_intents(
            tenant TEXT REFERENCES tenants(id), request_id TEXT, ref TEXT UNIQUE,
            plan TEXT, plan_id TEXT, cycles INTEGER, mode TEXT, account TEXT,
            created INTEGER, expires INTEGER, stage TEXT, subscription TEXT UNIQUE, url TEXT,
            PRIMARY KEY(tenant,request_id));
        CREATE TABLE IF NOT EXISTS razorpay_state(
            tenant TEXT PRIMARY KEY REFERENCES tenants(id), ref TEXT NOT NULL,
            subscription TEXT NOT NULL UNIQUE, plan TEXT NOT NULL, status TEXT NOT NULL,
            period_end INTEGER, changed INTEGER NOT NULL, mode TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS razorpay_paid_periods(
            subscription TEXT,mode TEXT,ref TEXT REFERENCES razorpay_intents(ref),paid_through INTEGER,payment TEXT,
            PRIMARY KEY(subscription,mode));
        CREATE TABLE IF NOT EXISTS razorpay_events(
            account TEXT, mode TEXT, event_id TEXT, digest TEXT, created INTEGER,
            PRIMARY KEY(account,mode,event_id), UNIQUE(account,mode,digest));
        """)

def config(continuity=False):
    key=settings('RAZORPAY_KEY_ID')
    if not re.fullmatch(r'rzp_(test|live)_[A-Za-z0-9]+',key):return None
    mode='live' if key.startswith('rzp_live_') else 'test'
    if mode=='live' and settings('BRANDX_RELEASE_MODE')!='1':return None
    if mode=='live' and not continuity and (settings('RAZORPAY_LIVE_ENABLED')!='1' or
        evidence_errors(settings('BRANDX_SALES_EVIDENCE_FILE'))):return None
    secret=settings('RAZORPAY_KEY_SECRET'); hook=settings('RAZORPAY_WEBHOOK_SECRET'); account=settings('RAZORPAY_ACCOUNT_ID')
    if len(secret)<12 or len(hook)<12 or not ACCOUNT_ID.fullmatch(account):return None
    try:
        plans=json.loads(settings('RAZORPAY_PLANS_JSON') or '{}')
        if not isinstance(plans,dict) or not 0<len(plans)<=30:return None
        for name,p in plans.items():
            if not SLUG.fullmatch(name) or not isinstance(p,dict):return None
            if not isinstance(p.get('plan_id'),str) or not PLAN_ID.fullmatch(p['plan_id']):return None
            if type(p.get('total_count')) is not int or not 1<=p['total_count']<=120:return None
        if len({p['plan_id'] for p in plans.values()})!=len(plans):return None
    except (ValueError,TypeError):return None
    return dict(key=key,secret=secret,hook=hook,account=account,plans=plans,mode=mode)

def need_config(continuity=False):
    cfg=config(continuity)
    if not cfg:raise Failure('Hosted Razorpay billing is not configured',503)
    return cfg

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def provider_create(cfg,payload):
    credentials=base64.b64encode((cfg['key']+':'+cfg['secret']).encode()).decode()
    req=urllib.request.Request('https://api.razorpay.com/v1/subscriptions',
        data=json.dumps(payload,separators=(',',':')).encode(),method='POST',
        headers={'Authorization':'Basic '+credentials,'Content-Type':'application/json'})
    try:
        with urllib.request.build_opener(_NoRedirect()).open(req,timeout=10) as response:
            return json.loads(response.read(128001))
    except (OSError,ValueError):
        raise Failure('Razorpay did not confirm the request. An operator must review it; do not retry.',502)

def hosted_url(url):
    if not isinstance(url,str) or len(url)>2048:return False
    try:u=urllib.parse.urlsplit(url)
    except ValueError:return False
    return u.scheme=='https' and u.netloc in HOSTS and u.path not in ('','/') and not u.fragment

def summary(store,t):
    cfg=config()
    account=config(continuity=True)
    with store.tx() as c:
        row=c.execute('SELECT plan,status,period_end,mode FROM razorpay_state WHERE tenant=?',(t,)).fetchone()
        review=c.execute("SELECT 1 FROM razorpay_intents WHERE tenant=? AND (stage='review' OR (stage='creating' AND created<?)) LIMIT 1",(t,utc()-30)).fetchone()
    subscription=dict(row) if row and account and row['mode']==account['mode'] else None
    if subscription: subscription.pop('mode')
    return {'configured':bool(cfg),'plans':[{'id':k} for k in sorted(cfg['plans'])] if cfg else [],
            'subscription':subscription,'requires_review':bool(review)}

def _guard_stripe(c,t,now):
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='stripe_state'").fetchone():
        if c.execute("SELECT 1 FROM stripe_state WHERE tenant=? AND status NOT IN ('canceled','incomplete_expired')",(t,)).fetchone():
            raise Failure('Manage the existing Stripe subscription before switching providers',409)
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='stripe_checkout_intents'").fetchone():
        if c.execute('SELECT 1 FROM stripe_checkout_intents WHERE tenant=? AND expires>?',(t,now)).fetchone():
            raise Failure('A Stripe Checkout is already open',409)

def checkout(store,t,d):
    if d.get('approved') is not True:raise Failure('Explicit approval is required',400)
    req=value(d,'request_id',80);plan=value(d,'plan',40)
    if not ID.fullmatch(req):raise Failure('Provide a stable request ID',400)
    cfg=need_config()
    if plan not in cfg['plans']:raise Failure('Choose a listed plan',400)
    now=utc();p=cfg['plans'][plan];ref=uid();expires=now+3600
    with store.tx(True) as c:
        _guard_stripe(c,t,now)
        entitled=c.execute('SELECT status,mode FROM razorpay_state WHERE tenant=?',(t,)).fetchone()
        if entitled and (entitled['mode']!=cfg['mode'] or entitled['status'] not in TERMINAL):
            raise Failure('Resolve the existing Razorpay subscription before starting another',409)
        row=c.execute('SELECT * FROM razorpay_intents WHERE tenant=? AND request_id=?',(t,req)).fetchone()
        if row:
            if row['plan']!=plan or row['mode']!=cfg['mode'] or row['account']!=cfg['account']:
                raise Failure('Request ID already belongs to another plan or mode',409)
            if row['stage']=='review':raise Failure('This checkout requires operator review; do not retry it',409)
            if row['url'] and row['expires']>now:return {'url':row['url']}
            if row['stage']=='creating':raise Failure('Creation is unresolved; an operator must reconcile it before retrying',409)
            raise Failure('This checkout has expired; use a new request ID',409)
        if c.execute("SELECT 1 FROM razorpay_intents WHERE tenant=? AND (stage IN ('review','creating') OR (stage='issued' AND expires>?)) LIMIT 1",(t,now)).fetchone():
            raise Failure('Another Razorpay checkout is open or requires review',409)
        c.execute("INSERT INTO razorpay_intents VALUES(?,?,?,?,?,?,?,?,?,?,'creating',NULL,NULL)",
                  (t,req,ref,plan,p['plan_id'],p['total_count'],cfg['mode'],cfg['account'],now,expires))
    payload={'plan_id':p['plan_id'],'total_count':p['total_count'],'quantity':1,'customer_notify':False,
             'expire_by':expires,'notes':{'brandx_intent':ref}}
    try:
        doc=provider_create(cfg,payload)
        sub=doc.get('id') if isinstance(doc,dict) else None
        url=doc.get('short_url') if isinstance(doc,dict) else None
        notes=doc.get('notes') if isinstance(doc,dict) else None
        if (not isinstance(sub,str) or not SUB_ID.fullmatch(sub) or doc.get('plan_id')!=p['plan_id']
                or not isinstance(notes,dict) or notes.get('brandx_intent')!=ref or not hosted_url(url)):
            raise Failure('Razorpay returned an unexpected response; an operator must review it',502)
        with store.tx(True) as c:
            row=c.execute('SELECT subscription FROM razorpay_intents WHERE tenant=? AND ref=?',(t,ref)).fetchone()
            if row['subscription'] and row['subscription']!=sub:
                raise Failure('Razorpay subscription references conflict; an operator must review them',502)
            c.execute("UPDATE razorpay_intents SET stage='issued',subscription=?,url=? WHERE tenant=? AND ref=?",(sub,url,t,ref))
    except Exception as e:
        with store.tx(True) as c:
            c.execute("UPDATE razorpay_intents SET stage='review' WHERE tenant=? AND ref=?",(t,ref))
        if isinstance(e,Failure):raise
        raise Failure('Razorpay checkout requires operator review; do not retry it',502)
    return {'url':url}

def verified(raw,signature,secret):
    return isinstance(signature,str) and bool(re.fullmatch(r'[0-9a-f]{64}',signature)) and hmac.compare_digest(
        hmac.new(secret.encode(),raw,hashlib.sha256).hexdigest(),signature)

def event(store,cfg,raw,signature,event_id):
    if not verified(raw,signature,cfg['hook']):raise Failure('Invalid webhook signature',401)
    if not isinstance(event_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,150}',event_id):
        raise Failure('Missing or invalid provider event ID',400)
    try:d=json.loads(raw)
    except ValueError:raise Failure('Malformed webhook payload',400)
    if not isinstance(d,dict) or d.get('account_id')!=cfg['account']:raise Failure('Wrong Razorpay account',400)
    kind=d.get('event');ts=d.get('created_at');now=utc()
    if not isinstance(kind,str) or kind not in EVENTS:return {'received':True}
    if type(ts) is not int or ts<now-7*86400 or ts>now+300:raise Failure('Event time outside allowed window',400)
    try:s=d['payload']['subscription']['entity']
    except (KeyError,TypeError):raise Failure('Missing subscription payload',400)
    if not isinstance(s,dict):raise Failure('Invalid subscription payload',400)
    ref=s['notes'].get('brandx_intent') if isinstance(s.get('notes'),dict) else None
    if not isinstance(ref,str):return {'received':True}
    sub=s.get('id');state=s.get('status')
    if not isinstance(sub,str) or not SUB_ID.fullmatch(sub) or not isinstance(state,str) or state not in STATES:
        raise Failure('Invalid subscription identifier or state',400)
    state=STATES[state];end=s.get('current_end')
    if type(end) is not int or end<1:end=None
    fingerprint=hashlib.sha256(raw).hexdigest()
    with store.tx(True) as c:
        i=c.execute('SELECT * FROM razorpay_intents WHERE ref=? AND mode=? AND account=?',(ref,cfg['mode'],cfg['account'])).fetchone()
        if not i:return {'received':True}
        if ts<i['created']:raise Failure('Event predates the approved checkout',400)
        if i['subscription'] and i['subscription']!=sub:raise Failure('Subscription reference conflict',409)
        if c.execute('SELECT 1 FROM razorpay_events WHERE account=? AND mode=? AND (event_id=? OR digest=?)',
                     (cfg['account'],cfg['mode'],event_id,fingerprint)).fetchone():return {'received':True}
        if c.execute('SELECT 1 FROM razorpay_intents WHERE subscription=? AND ref<>?',(sub,ref)).fetchone():
            raise Failure('Subscription is linked to another checkout',409)
        t=i['tenant']
        cur=c.execute('SELECT * FROM razorpay_state WHERE tenant=?',(t,)).fetchone()
        matched=(s.get('plan_id')==i['plan_id'] and type(s.get('quantity')) is int and s['quantity']==1
                 and type(s.get('total_count')) is int and s['total_count']==i['cycles'])
        if not matched:
            if not cur or cur['subscription']!=sub or cur['ref']!=ref or cur['mode']!=cfg['mode']:
                raise Failure('Subscription terms differ from the approved plan',400)
            if state not in TERMINAL:state='review'
            end=None
        allow=True
        if cur:
            if cur['subscription']!=sub:
                old=c.execute('SELECT created FROM razorpay_intents WHERE ref=?',(cur['ref'],)).fetchone()
                allow=cur['status'] in TERMINAL and bool(old and i['created']>old['created']) and cur['mode']==cfg['mode']
            else:
                allow=ts>=cur['changed']
                if ts==cur['changed'] and WEIGHT[state]<WEIGHT[cur['status']]:allow=False
                if cur['status'] in TERMINAL and state!=cur['status']:allow=False
        c.execute("UPDATE razorpay_intents SET subscription=?,stage='issued' WHERE ref=?",(sub,ref))
        if allow:
            c.execute('INSERT INTO razorpay_state VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(tenant) DO UPDATE SET ref=excluded.ref,subscription=excluded.subscription,plan=excluded.plan,status=excluded.status,period_end=excluded.period_end,changed=excluded.changed,mode=excluded.mode',
                      (t,ref,sub,i['plan'],state,end,ts,cfg['mode']))
        if kind=='subscription.charged' and matched and type(end) is int and end>ts:
            payment=d['payload'].get('payment')
            pay=payment.get('entity') if isinstance(payment,dict) else None
            if (isinstance(pay,dict) and pay.get('status')=='captured'
                and type(pay.get('amount')) is int and pay['amount']>0
                and isinstance(pay.get('id'),str) and re.fullmatch(r'pay_[A-Za-z0-9]+',pay['id'])
                and isinstance(pay.get('invoice_id'),str) and re.fullmatch(r'inv_[A-Za-z0-9]+',pay['invoice_id'])):
                c.execute('''INSERT INTO razorpay_paid_periods VALUES(?,?,?,?,?)
                  ON CONFLICT(subscription,mode) DO UPDATE SET paid_through=excluded.paid_through,payment=excluded.payment
                  WHERE razorpay_paid_periods.ref=excluded.ref AND razorpay_paid_periods.paid_through<excluded.paid_through''',
                  (sub,cfg['mode'],ref,end,pay['id']))
        c.execute('INSERT INTO razorpay_events VALUES(?,?,?,?,?)',(cfg['account'],cfg['mode'],event_id,fingerprint,ts))
    return {'received':True}

def route(handler,store,method,path):
    root='/api/full/razorpay'
    if path=='/hooks/full/billing/razorpay' and method=='POST':
        cfg=need_config(continuity=True)
        handler.reply(data=event(store,cfg,handler.body(),handler.headers.get('X-Razorpay-Signature',''),
                                 handler.headers.get('X-Razorpay-Event-Id','')))
        return True
    if path not in (root,root+'/checkout'):return False
    who=handler.auth(True)
    if method=='GET' and path==root:
        handler.reply(data=summary(store,who['tenant']))
    elif method=='POST' and path==root+'/checkout':
        data=handler.json_body(handler.body())
        if not isinstance(data,dict):raise Failure('Expected a JSON object',400)
        handler.reply(data=checkout(store,who['tenant'],data))
    else:raise Failure('Billing route not found',404)
    return True

def entitlement_record(c,tenant):
    """Only the signed webhook processor populates this state table."""
    return c.execute("SELECT plan,status,period_end,CASE mode WHEN 'live' THEN 1 ELSE 0 END AS live FROM razorpay_state WHERE tenant=?",(tenant,)).fetchone()


def paid_period(c,tenant,live):
    row=c.execute('''SELECT p.paid_through FROM razorpay_state s JOIN razorpay_paid_periods p
      ON s.subscription=p.subscription AND s.mode=p.mode AND s.ref=p.ref WHERE s.tenant=? AND s.mode=?''',
      (tenant,'live' if live else 'test')).fetchone()
    return row['paid_through'] if row else None
