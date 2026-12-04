"""Server-side paid-plan projection, separate from provider checkout redirects."""
import json, re
from core import Failure, utc
from release import settings, production

def enabled(): return settings('BRANDX_ENFORCE_PLAN_LIMITS')=='1'

def plan_limits():
    try:
        root=json.loads(settings('BRANDX_PLAN_LIMITS_JSON') or '{}')
        if not isinstance(root,dict) or len(root)>40:return {}
        out={}
        for name,d in root.items():
            if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,39}',name) or not isinstance(d,dict):return {}
            agents,numbers=d.get('agents'),d.get('number_slots')
            if type(agents) is not int or type(numbers) is not int or not 0<=agents<=200 or not 0<=numbers<=400:return {}
            out[name]={'agents':agents,'number_slots':numbers}
        return out
    except (TypeError,ValueError):return {}

def _stripe(c,t):
    return c.execute("""SELECT s.plan,s.status,s.period_end,m.live FROM stripe_state s
        JOIN stripe_subscription_modes m ON s.tenant=m.tenant AND s.subscription=m.subscription
        WHERE s.tenant=?""",(t,)).fetchone()

def _razorpay(c,t):
    # The Razorpay module owns its projection and never returns unverified checkout state.
    from features import razorpay
    return razorpay.entitlement_record(c,t)

def project(c,t):
    choices=[]
    current=utc()
    policy=plan_limits()
    for name,fn in [('stripe',_stripe),('razorpay',_razorpay)]:
        r=fn(c,t)
        if not r:continue
        if type(r['live']) is not int or r['live'] not in (0,1) or bool(r['live'])!=production():continue
        state=r['status']
        if state not in {'active','trialing'} or type(r['period_end']) is not int or r['period_end']<=current:continue
        if settings('BRANDX_REQUIRE_PAID_RECEIPT')=='1':
            from features import billing, razorpay
            paid_through=(billing if name=='stripe' else razorpay).paid_period(c,t,r['live'])
            if state!='active' or type(paid_through) is not int or paid_through<r['period_end']:continue
        limits=policy.get(r['plan'])
        if limits:choices.append({'provider':name,'plan':r['plan'],'state':state,'period_end':r['period_end'],'limits':limits})
    # One plan grants access. If two providers are active, do not stack or mix quotas.
    # Highest workspace allowance wins, deterministically.
    choices.sort(key=lambda x:(x['limits']['agents'],x['limits']['number_slots'],x['period_end'],x['provider']),reverse=True)
    return choices[0] if choices else None

def check(store,t):
    if not enabled():return
    with store.tx() as c:
        grant=project(c,t)
        if not grant:raise Failure('No current verified subscription. Review Billing to activate access.',402)
        used=c.execute('SELECT COALESCE(SUM(enabled),0),COALESCE(SUM((phone IS NOT NULL)+(whatsapp_id IS NOT NULL)),0) FROM agents WHERE tenant=?',(t,)).fetchone()
        if used[0]>grant['limits']['agents'] or used[1]>grant['limits']['number_slots']:
            raise Failure('This workspace exceeds its current plan. Disable agents or release number slots before using paid tools.',409)

def limit_agent_change(c,t,aid,values):
    if not enabled():return
    name,role,audience,voice,avatar,wa,phone,is_enabled=values
    old=c.execute('SELECT enabled,phone,whatsapp_id FROM agents WHERE tenant=? AND id=?',(t,aid)).fetchone() if aid else None
    wanted=int(bool(is_enabled)); had=int(bool(old and old['enabled']))
    wanted_numbers=int(bool(wa))+int(bool(phone))
    had_numbers=int(bool(old and old['whatsapp_id']))+int(bool(old and old['phone']))
    grants=project(c,t)
    if not grants and (wanted or wanted_numbers):
        # Allow an existing expired workspace to disable agents without deleting data.
        if not old or wanted or (wa and wa!=old['whatsapp_id']) or (phone and phone!=old['phone']):
            raise Failure('A current verified subscription is required to enable or bind an agent',402)
    if not grants:return
    counts=c.execute("""SELECT COALESCE(SUM(enabled),0) AS agents,
         COALESCE(SUM((phone IS NOT NULL)+(whatsapp_id IS NOT NULL)),0) AS numbers FROM agents WHERE tenant=?""",(t,)).fetchone()
    quotas=grants['limits']
    if wanted>had and counts['agents']+wanted-had>quotas['agents']:
        raise Failure('This plan has no available active agent slots',409)
    if wanted_numbers>had_numbers and counts['numbers']+wanted_numbers-had_numbers>quotas['number_slots']:
        raise Failure('This plan has no available number slots',409)

def init(store):
    with store.tx() as c:c.execute('CREATE TABLE IF NOT EXISTS stripe_subscription_modes(tenant TEXT PRIMARY KEY,subscription TEXT,live INTEGER)')

def route(handler,store,method,path):
    if method!='GET' or path!='/api/full/entitlements':return False
    t=handler.auth(True)['tenant']
    with store.tx() as c:
        grant=project(c,t)
        counts=c.execute("""SELECT COALESCE(SUM(enabled),0) AS agents,
          COALESCE(SUM((phone IS NOT NULL)+(whatsapp_id IS NOT NULL)),0) AS number_slots FROM agents WHERE tenant=?""",(t,)).fetchone()
    handler.reply(data={'enforced':enabled(),'grant':grant,'used':dict(counts)})
    return True
