"""Tenant-scoped hosted Stripe Checkout; no card data handled here."""
import hashlib
import hmac
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from core import Failure, uid, utc, value
from release import settings
from sales_gate import evidence_errors

ID = re.compile(r'[A-Za-z0-9_-]{12,80}')
SLUG = re.compile(r'[a-z0-9][a-z0-9_-]{0,39}')
STATUSES = {'incomplete','incomplete_expired','trialing','active','past_due','canceled','unpaid','paused'}
EVENTS = {'checkout.session.completed','customer.subscription.created','customer.subscription.updated','customer.subscription.deleted','invoice.paid'}
TERMINAL = {'canceled','incomplete_expired'}
ORDER = {'active':0,'trialing':0,'pending':1,'incomplete':2,'past_due':3,'paused':4,'unpaid':5,'review':6,'incomplete_expired':7,'canceled':8}

def init(store):
    with store.tx() as c:
        c.executescript("""
            CREATE TABLE IF NOT EXISTS stripe_checkout_intents(
              tenant TEXT REFERENCES tenants(id), request_id TEXT, ref TEXT UNIQUE, plan TEXT, price TEXT,
              created INTEGER, expires INTEGER, session_url TEXT, PRIMARY KEY(tenant,request_id));
            CREATE TABLE IF NOT EXISTS stripe_state(
              tenant TEXT PRIMARY KEY REFERENCES tenants(id), ref TEXT NOT NULL, customer TEXT NOT NULL UNIQUE,
              subscription TEXT NOT NULL UNIQUE, plan TEXT NOT NULL, status TEXT NOT NULL,
              period_end INTEGER, changed INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS stripe_intent_modes(ref TEXT PRIMARY KEY REFERENCES stripe_checkout_intents(ref),live INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS stripe_subscription_modes(tenant TEXT PRIMARY KEY, subscription TEXT, live INTEGER);
            CREATE TABLE IF NOT EXISTS stripe_events(event_id TEXT PRIMARY KEY, created INTEGER);
            CREATE TABLE IF NOT EXISTS stripe_paid_periods(
             subscription TEXT,live INTEGER,ref TEXT REFERENCES stripe_checkout_intents(ref),customer TEXT,
             paid_through INTEGER,invoice TEXT,PRIMARY KEY(subscription,live));
            INSERT OR IGNORE INTO stripe_intent_modes
              SELECT s.ref,m.live FROM stripe_state s JOIN stripe_subscription_modes m
              ON s.tenant=m.tenant AND s.subscription=m.subscription JOIN stripe_checkout_intents i ON s.ref=i.ref
              WHERE m.live IN (0,1);
        """)

def config(continuity=False):
    key=settings('STRIPE_SECRET_KEY'); hook=settings('STRIPE_WEBHOOK_SECRET')
    if not re.fullmatch(r'(?:sk|rk)_(?:test|live)_[A-Za-z0-9]+',key):return None
    if not hook.startswith('whsec_') or len(hook)<12:return None
    live='_live_' in key
    if live and settings('BRANDX_RELEASE_MODE')!='1':return None
    if live and not continuity and (settings('STRIPE_LIVE_ENABLED')!='1'
                 or evidence_errors(settings('BRANDX_SALES_EVIDENCE_FILE'))):return None
    try:
        base=urllib.parse.urlsplit(settings('PUBLIC_BASE_URL').rstrip('/'))
        if base.scheme!='https' or not base.hostname or base.path or base.username or base.password or base.query or base.fragment:return None
        plans=json.loads(settings('STRIPE_PRICES_JSON') or '{}')
        if not isinstance(plans,dict) or not 0<len(plans)<=30:return None
        if any(not SLUG.fullmatch(p) or not isinstance(price,str) or not re.fullmatch(r'price_[A-Za-z0-9]+',price) for p,price in plans.items()):return None
        if len(set(plans.values()))!=len(plans):return None
        version=settings('STRIPE_API_VERSION') or '2025-02-24.acacia'
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}\.[a-z]+',version):return None
    except (ValueError,TypeError):return None
    return dict(key=key,hook=hook,plans=plans,live=live,base=base.geturl(),version=version)

def need_config(continuity=False):
    cfg=config(continuity=continuity)
    if not cfg:raise Failure('Hosted billing is not configured',503)
    return cfg

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def stripe_post(cfg,path,fields,key):
    req=urllib.request.Request('https://api.stripe.com/v1/'+path,data=urllib.parse.urlencode(fields).encode(),
        headers={'Authorization':'Bearer '+cfg['key'],'Content-Type':'application/x-www-form-urlencoded',
                 'Idempotency-Key':key,'Stripe-Version':cfg['version']})
    try:
        with urllib.request.build_opener(_NoRedirect()).open(req,timeout=10) as resp:
            return json.loads(resp.read(128000))
    except (OSError,ValueError):
        raise Failure('Billing provider did not confirm the request. Retry with the same request ID.',502)

def redirect_url(doc,host):
    try: url=urllib.parse.urlsplit(doc['url'])
    except (ValueError,KeyError,TypeError,AttributeError):raise Failure('Billing provider returned no valid hosted URL',502)
    if url.scheme!='https' or url.netloc!=host or not url.path or len(doc['url'])>2048:
        raise Failure('Billing provider returned no valid hosted URL',502)
    return doc['url']

def owner_approved(d):
    if d.get('approved') is not True:raise Failure('Explicit approval is required',400)
    request=value(d,'request_id',80)
    if not ID.fullmatch(request):raise Failure('Provide a stable request ID',400)
    return request

def idem(tenant,action,request):
    return 'brandx-'+action+'-'+hashlib.sha256((tenant+'\x00'+request).encode()).hexdigest()

def checkout(store,t,d):
    request=owner_approved(d);cfg=need_config()
    plan=value(d,'plan',40)
    if plan not in cfg['plans']:raise Failure('Choose a listed plan',400)
    now=utc()
    with store.tx(True) as c:
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='razorpay_state'").fetchone():
            if c.execute("SELECT 1 FROM razorpay_state WHERE tenant=? AND status NOT IN ('canceled','completed','expired')",(t,)).fetchone():
                raise Failure('Resolve this company’s existing Razorpay subscription first',409)
            if c.execute("SELECT 1 FROM razorpay_intents WHERE tenant=? AND (stage IN ('creating','review') OR (stage='issued' AND expires>?))",(t,now)).fetchone():
                raise Failure('Resolve the open Razorpay checkout before using Stripe',409)
        current=c.execute('SELECT s.customer,s.status,m.live FROM stripe_state s LEFT JOIN stripe_subscription_modes m ON s.tenant=m.tenant AND s.subscription=m.subscription WHERE s.tenant=?',(t,)).fetchone()
        if current and current['live']!=int(cfg['live']):raise Failure('Existing Stripe state uses a different or unverified mode',409)
        if current and current['status'] not in TERMINAL:
            raise Failure('Manage this company’s existing subscription in Billing Portal',409)
        pending=c.execute('SELECT i.*,m.live FROM stripe_checkout_intents i LEFT JOIN stripe_intent_modes m USING(ref) WHERE i.tenant=? AND i.request_id=?',(t,request)).fetchone()
        if not pending:
            if c.execute('SELECT 1 FROM stripe_checkout_intents WHERE tenant=? AND expires>? LIMIT 1',(t,now)).fetchone():
                raise Failure('A checkout is already open. Use the original checkout or wait for it to expire.',409)
            ref=uid();expires=now+2700;price=cfg['plans'][plan]
            c.execute('INSERT INTO stripe_checkout_intents VALUES(?,?,?,?,?,?,?,NULL)',(t,request,ref,plan,price,now,expires))
            c.execute('INSERT INTO stripe_intent_modes VALUES(?,?)',(ref,int(cfg['live'])))
        else:
            if pending['live']!=int(cfg['live']):raise Failure('Use a checkout in the configured billing mode',409)
            if pending['plan']!=plan:raise Failure('This request ID already belongs to another plan',409)
            if pending['expires']<=now or pending['price']!=cfg['plans'][plan]:raise Failure('Checkout is expired or the plan changed',409)
            if pending['session_url']:return {'url':pending['session_url']}
            ref,expires,price=pending['ref'],pending['expires'],pending['price']
            if expires-now<1800:raise Failure('Checkout recovery window ended; wait for the intent to expire.',409)
    fields={'mode':'subscription','line_items[0][price]':price,'line_items[0][quantity]':1,
            'client_reference_id':ref,'metadata[brandx_intent]':ref,'subscription_data[metadata][brandx_intent]':ref,
            'expires_at':expires,'success_url':cfg['base']+'/studio?billing=returned','cancel_url':cfg['base']+'/studio?billing=cancelled'}
    if current:fields['customer']=current['customer']
    url=redirect_url(stripe_post(cfg,'checkout/sessions',fields,idem(t,'checkout',request)),'checkout.stripe.com')
    with store.tx(True) as c:
        c.execute('UPDATE stripe_checkout_intents SET session_url=? WHERE tenant=? AND request_id=?',(url,t,request))
    return {'url':url}

def portal(store,t,d):
    request=owner_approved(d);cfg=need_config(continuity=True)
    with store.tx() as c:
        current=c.execute('SELECT s.customer FROM stripe_state s JOIN stripe_subscription_modes m ON s.tenant=m.tenant AND s.subscription=m.subscription WHERE s.tenant=? AND m.live=?',(t,int(cfg['live']))).fetchone()
    if not current:raise Failure('No verified billing account for this company',404)
    fields={'customer':current['customer'],'return_url':cfg['base']+'/studio'}
    return {'url':redirect_url(stripe_post(cfg,'billing_portal/sessions',fields,idem(t,'portal',request)),'billing.stripe.com')}

def summary(store,t):
    cfg=config(); continuity=config(continuity=True)
    with store.tx() as c:
        current=c.execute('SELECT s.status,s.plan,s.period_end FROM stripe_state s JOIN stripe_subscription_modes m ON s.tenant=m.tenant AND s.subscription=m.subscription WHERE s.tenant=? AND m.live=?',(t,int(continuity['live']))).fetchone() if continuity else None
    return {'configured':bool(cfg),'portal_available':bool(current and continuity),'plans':[{'id':p} for p in sorted(cfg['plans'])] if cfg else [],
            'subscription':dict(current) if current else None}

def verified(raw,header,secret,now=None):
    if not isinstance(header,str) or len(header)>16384:return False
    fields={}
    for pair in header.split(','):
        if '=' in pair:
            k,v=pair.split('=',1)
            fields.setdefault(k,[]).append(v)
    times=fields.get('t',[])
    if len(times)!=1 or not re.fullmatch(r'\d{1,13}',times[0]):return False
    if abs((utc() if now is None else now)-int(times[0]))>300:return False
    tag=hmac.new(secret.encode(),times[0].encode()+b'.'+raw,hashlib.sha256).hexdigest()
    return any(re.fullmatch(r'[0-9a-f]{64}',x) and hmac.compare_digest(x,tag) for x in fields.get('v1',[]))

def _invoice(store,cfg,obj,eid,created):
    # Both legacy and current Stripe invoice shapes use an immutable subscription association.
    parent=obj.get('parent')
    details=parent.get('subscription_details') if isinstance(parent,dict) else None
    if not isinstance(details,dict):details=obj.get('subscription_details')
    if not isinstance(details,dict):details={}
    sub=details.get('subscription') or obj.get('subscription')
    customer=obj.get('customer'); inv=obj.get('id')
    amount=obj.get('amount_paid')
    if obj.get('status')!='paid' or type(amount) is not int or amount<=0 or obj.get('paid_out_of_band') is True:
        return {'received':True}
    if not all(isinstance(v,str) and re.fullmatch(p,v) for v,p in (
        (sub,r'sub_[A-Za-z0-9]+'),(customer,r'cus_[A-Za-z0-9]+'),(inv,r'in_[A-Za-z0-9]+'))):
        return {'received':True}
    metadata=details.get('metadata');ref=metadata.get('brandx_intent') if isinstance(metadata,dict) else None
    with store.tx(True) as c:
        if c.execute('SELECT 1 FROM stripe_events WHERE event_id=?',(eid,)).fetchone():return {'received':True}
        verified=c.execute('''SELECT s.ref,s.customer FROM stripe_state s JOIN stripe_subscription_modes m
              ON s.tenant=m.tenant AND s.subscription=m.subscription WHERE s.subscription=? AND m.live=?''',(sub,int(cfg['live']))).fetchone()
        if verified:
            if customer!=verified['customer'] or (isinstance(ref,str) and ref!=verified['ref']):return {'received':True}
            ref=verified['ref']
        if not isinstance(ref,str):return {'received':True}
        intent=c.execute('SELECT i.price,i.created FROM stripe_checkout_intents i JOIN stripe_intent_modes m USING(ref) WHERE i.ref=? AND m.live=?',(ref,int(cfg['live']))).fetchone()
        if not intent or created<intent['created']:return {'received':True}
        lines=obj.get('lines')
        data=lines.get('data') if isinstance(lines,dict) and lines.get('has_more') is not True else None
        ends=[]
        for line in data if isinstance(data,list) else ():
            if not isinstance(line,dict) or type(line.get('quantity')) is not int or line['quantity']!=1:continue
            price=line.get('price')
            if isinstance(price,dict):price=price.get('id')
            else:
                pricing=line.get('pricing')
                detail=pricing.get('price_details') if isinstance(pricing,dict) else None
                price=detail.get('price') if isinstance(detail,dict) else None
            period=line.get('period')
            end=period.get('end') if isinstance(period,dict) else None
            if price==intent['price'] and type(end) is int and end>created:ends.append(end)
        if len(ends)!=1:return {'received':True}
        c.execute('''INSERT INTO stripe_paid_periods VALUES(?,?,?,?,?,?)
          ON CONFLICT(subscription,live) DO UPDATE SET paid_through=excluded.paid_through,invoice=excluded.invoice
          WHERE stripe_paid_periods.ref=excluded.ref AND stripe_paid_periods.customer=excluded.customer
            AND stripe_paid_periods.paid_through<excluded.paid_through''',(sub,int(cfg['live']),ref,customer,ends[0],inv))
        c.execute('INSERT INTO stripe_events VALUES(?,?)',(eid,created))
    return {'received':True}

def paid_period(c,tenant,live):
    r=c.execute('''SELECT p.paid_through FROM stripe_state s JOIN stripe_paid_periods p
      ON p.subscription=s.subscription AND p.ref=s.ref AND p.customer=s.customer
      WHERE s.tenant=? AND p.live=?''',(tenant,int(live))).fetchone()
    return r['paid_through'] if r else None

def event(store,cfg,raw,signature):
    if not verified(raw,signature,cfg['hook']):raise Failure('Invalid webhook signature',401)
    try:e=json.loads(raw)
    except ValueError:raise Failure('Malformed event',400)
    if not isinstance(e,dict) or e.get('livemode') is not cfg['live']:raise Failure('Wrong billing mode',400)
    kind=e.get('type');eid=e.get('id');created=e.get('created')
    if not isinstance(kind,str):raise Failure('Malformed event type',400)
    if kind not in EVENTS:return {'received':True}
    if not isinstance(eid,str) or not re.fullmatch(r'evt_[A-Za-z0-9]+',eid) or type(created) is not int or created<1 or created>utc()+300:
        raise Failure('Malformed event',400)
    data=e.get('data');obj=data.get('object') if isinstance(data,dict) else None
    if not isinstance(obj,dict):raise Failure('Malformed event object',400)
    if kind=='invoice.paid':return _invoice(store,cfg,obj,eid,created)
    meta=obj.get('metadata')
    ref=meta.get('brandx_intent') if isinstance(meta,dict) else None
    if not isinstance(ref,str):return {'received':True}
    cust=obj.get('customer'); sub=obj.get('subscription') if kind=='checkout.session.completed' else obj.get('id')
    if not isinstance(cust,str) or not re.fullmatch(r'cus_[A-Za-z0-9]+',cust) or not isinstance(sub,str) or not re.fullmatch(r'sub_[A-Za-z0-9]+',sub):
        raise Failure('Malformed billing identifiers',400)
    with store.tx(True) as c:
        it=c.execute('SELECT i.tenant,i.plan,i.price,i.created FROM stripe_checkout_intents i JOIN stripe_intent_modes m USING(ref) WHERE i.ref=? AND m.live=?',(ref,int(cfg['live']))).fetchone()
        if not it:return {'received':True}
        if c.execute('SELECT 1 FROM stripe_events WHERE event_id=?',(eid,)).fetchone():return {'received':True}
        t=it['tenant']; plan=it['plan']
        current=c.execute('SELECT s.*,m.live FROM stripe_state s LEFT JOIN stripe_subscription_modes m ON s.tenant=m.tenant AND s.subscription=m.subscription WHERE s.tenant=?',(t,)).fetchone()
        if current and current['live']!=int(cfg['live']):raise Failure('Existing Stripe state uses a different or unverified mode',409)
        if c.execute('SELECT 1 FROM stripe_state WHERE tenant<>? AND (customer=? OR subscription=?)',(t,cust,sub)).fetchone():
            raise Failure('Billing identifiers already linked to another workspace',409)
        accept=created>=it['created']
        if current:
            if current['customer']!=cust:raise Failure('Billing customer changed unexpectedly',409)
            if current['subscription']!=sub:
                older=c.execute('SELECT created FROM stripe_checkout_intents WHERE ref=?',(current['ref'],)).fetchone()
                accept=accept and current['status'] in TERMINAL and bool(older and it['created']>older['created'])
            elif current['ref']!=ref:
                accept=False
            elif current['changed']>created:
                accept=False
        if kind=='checkout.session.completed':
            if obj.get('mode')!='subscription' or obj.get('client_reference_id')!=ref:raise Failure('Checkout reference mismatch',400)
            status='pending';end=None
            if current and current['subscription']==sub:accept=False
        else:
            status='canceled' if kind=='customer.subscription.deleted' else obj.get('status')
            if not isinstance(status,str) or status not in STATUSES:raise Failure('Unrecognized subscription status',400)
            items=obj.get('items',{});entries=items.get('data',[]) if isinstance(items,dict) else []
            item=entries[0] if isinstance(entries,list) and len(entries)==1 and items.get('has_more') is not True else None
            price=item.get('price') if isinstance(item,dict) else None
            matched=(isinstance(price,dict) and price.get('id')==it['price'] and type(item.get('quantity',1)) is int and item.get('quantity',1)==1)
            if not matched:
                if not current or current['subscription']!=sub or current['ref']!=ref:
                    raise Failure('Subscription terms are not allowlisted',400)
                # An existing verified subscription with edited terms must not retain old entitlements.
                if status not in TERMINAL:status='review'
            end=item.get('current_period_end',obj.get('current_period_end')) if matched else None
            if type(end) is not int or end<1:end=None
        if current and current['subscription']==sub:
            if current['status'] in TERMINAL and status not in TERMINAL:accept=False
            if current['changed']==created and current['status']!='pending' and ORDER.get(status,-1)<ORDER.get(current['status'],99):accept=False
        if accept:
            c.execute('INSERT INTO stripe_state VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(tenant) DO UPDATE SET ref=excluded.ref,customer=excluded.customer,subscription=excluded.subscription,plan=excluded.plan,status=excluded.status,period_end=excluded.period_end,changed=excluded.changed',
                      (t,ref,cust,sub,plan,status,end,created))
            c.execute('INSERT INTO stripe_subscription_modes VALUES(?,?,?) ON CONFLICT(tenant) DO UPDATE SET subscription=excluded.subscription,live=excluded.live',(t,sub,int(cfg['live'])))
        c.execute('INSERT INTO stripe_events VALUES(?,?)',(eid,created))
    return {'received':True}

def route(handler,store,method,path):
    prefix='/api/full/billing'
    if method=='POST' and path=='/hooks/full/billing/stripe':
        cfg=need_config(continuity=True)
        handler.reply(data=event(store,cfg,handler.body(),handler.headers.get('Stripe-Signature','')))
        return True
    if path not in (prefix,prefix+'/checkout',prefix+'/portal'):return False
    who=handler.auth(True)
    t=who['tenant']
    if path==prefix and method=='GET':handler.reply(data=summary(store,t))
    elif path in (prefix+'/checkout',prefix+'/portal') and method=='POST':
        d=handler.json_body(handler.body())
        if not isinstance(d,dict):raise Failure('Expected a JSON object',400)
        handler.reply(data=(checkout if path.endswith('/checkout') else portal)(store,t,d))
    else:raise Failure('Billing route not found',404)
    return True
