"""Deterministic specialist playbooks. All outputs are review artifacts."""
import json, re
from core import Failure

SKILLS={}
RUNNERS={}
MAX=10**12
def registrar(role,title,description,example):
    def register(fn):
        key=role+'_'+fn.__name__
        SKILLS[key]={'title':title,'description':description,'role':role,'input_type':'json','example':example,'ai_refinement':False}
        RUNNERS[key]=fn
        return fn
    return register
def integer(d,k,minimum=0,maximum=MAX,default=None):
    x=d.get(k,default)
    if type(x) is not int or not minimum<=x<=maximum: raise Failure('Enter a valid integer for '+k)
    return x
def flag(d,k,default=False):
    x=d.get(k,default)
    if type(x) is not bool:raise Failure('Use true or false for '+k)
    return x
def text(d,k,default='',max_len=100):
    x=d.get(k,default)
    if not isinstance(x,str) or len(x)>max_len:raise Failure('Enter valid text for '+k)
    return x.strip()
def choice(d,k,choices):
    x=text(d,k)
    if x not in choices:raise Failure(k+' must be one of: '+', '.join(choices))
    return x
def entries(d,k,allow_empty=False):
    v=d.get(k)
    if not isinstance(v,list) or not (0 if allow_empty else 1)<=len(v)<=60 or any(not isinstance(x,dict) for x in v):raise Failure(k+(' allows up to 60 records' if allow_empty else ' requires 1 to 60 records'))
    return v
def checks(d,labels):
    return [label for key,label in labels.items() if not flag(d,key)]
def bps(n,d):
    return None if not d else (n*10000)//d
def output(**data):return {'mode':'review_only',**data}
def agreement_fields(d,fields):
    absent=checks(d,fields)
    return output(ready=not absent,missing=absent)
def uniquify(rows):
    out={}
    for row in rows:
        key=text(row,'id')
        if not key or key in out:raise Failure('Record IDs must be present and unique')
        out[key]=row
    return out

@registrar('reception','Intake completeness','Catch missing details before sending an inquiry to a department.',{'request':True,'contact':True,'language':True,'next_owner':False})
def intake(d):return agreement_fields(d,{'request':'What the customer needs','contact':'Verified callback channel','language':'Preferred language','next_owner':'Named receiving team'})

@registrar('reception','Request routing','Choose the first receiving team from a declared request category.',{'category':'new_sale','urgent':False})
def routing(d):
    routes={'new_sale':'Sales','existing_order':'Support','invoice':'Finance','delivery':'Operations','other':'Reception'}
    x=choice(d,'category',tuple(routes)); urgent=flag(d,'urgent')
    return output(next_team='Human escalation' if urgent else routes[x],category=x,escalate=urgent,assigned=False)

@registrar('reception','Callback readiness','Check the facts a staff member needs before making a callback.',{'consent':True,'verified_number':True,'local_window':False,'reason':True})
def callback(d):return agreement_fields(d,{'consent':'Explicit callback consent','verified_number':'Verified destination','local_window':'Agreed local time window','reason':'Clear reason for calling'})

@registrar('sales','Lead qualification score','Score discovery completeness using transparent, fixed criteria.',{'need':True,'budget':False,'authority':True,'timeline':True,'next_step':False})
def qualification(d):
    weights={'need':30,'budget':20,'authority':20,'timeline':15,'next_step':15}
    gap=[k for k in weights if not flag(d,k)]
    score=sum(weights[k] for k in weights if k not in gap)
    return output(score_out_of_100=score,missing=gap,criterion_weights=weights,ready_for_review=score>=75 and flag(d,'need'))

@registrar('sales','Quote margin check','Check contribution margin in minor currency units before a quote is approved.',{'price':120000,'direct_cost':80000,'floor_bps':2500})
def margin(d):
    p=integer(d,'price',1); cost=integer(d,'direct_cost'); floor=integer(d,'floor_bps',0,10000)
    contribution=p-cost; rate=bps(contribution,p)
    return output(contribution_minor=contribution,margin_bps=rate,meets_supplied_floor=rate>=floor,approved=False)

@registrar('sales','Weighted pipeline forecast','Calculate expected value from user-supplied probabilities and one currency.',{'currency':'AED','opportunities':[{'value':150000,'probability_bps':5000},{'value':80000,'probability_bps':2500}]})
def forecast(d):
    cur=currency(d);rows=entries(d,'opportunities')
    pairs=[(integer(r,'value'),integer(r,'probability_bps',0,10000)) for r in rows]
    return output(currency=cur,gross_minor=sum(v for v,_ in pairs),weighted_minor=sum(v*p for v,p in pairs)//10000,opportunities=len(rows),estimate_only=True)

@registrar('support','Ticket severity triage','Recommend severity from the affected users, outage, and workaround.',{'affected_users':25,'complete_outage':False,'workaround':False,'suspected_data_exposure':False})
def triage(d):
    n=integer(d,'affected_users',1,10**7)
    exposure=flag(d,'suspected_data_exposure');outage=flag(d,'complete_outage');work=flag(d,'workaround')
    level='P1' if exposure or (outage and n>=10) else 'P2' if outage or (not work and n>=10) else 'P3' if not work else 'P4'
    return output(priority=level,escalate_to_human=exposure or level=='P1',basis={'affected_users':n,'complete_outage':outage,'workaround':work})

@registrar('support','SLA breach check','Compute minutes remaining from the supplied contractual target and elapsed time.',{'target_minutes':90,'elapsed_minutes':75,'warning_minutes':20})
def sla(d):
    target=integer(d,'target_minutes',1,100000);elapsed=integer(d,'elapsed_minutes',0,1000000);warn=integer(d,'warning_minutes',0,100000)
    remaining=target-elapsed
    return output(minutes_remaining=remaining,state='breached' if remaining<=0 else 'at_risk' if remaining<=warn else 'on_track')

@registrar('support','Root-cause evidence review','Separate observed evidence from assumptions and flag missing validation.',{'timeline':True,'definition':True,'reproduced_safely':False,'evidence':True,'fix_verified':False})
def cause(d):return agreement_fields(d,{'timeline':'Time-ordered events','definition':'Affected behavior and expected behavior','reproduced_safely':'Authorized non-production reproduction','evidence':'Independent verification evidence','fix_verified':'Regression and recovery verification'})

@registrar('operations','Capacity allocation','Compare committed workload with available team capacity.',{'workers':4,'minutes_each':360,'reserved_minutes':300,'committed_minutes':1300})
def capacity(d):
    people=integer(d,'workers',1,1000);mins=integer(d,'minutes_each',1,100000)
    reserved=integer(d,'reserved_minutes');committed=integer(d,'committed_minutes')
    available=max(people*mins-reserved,0)
    return output(available_minutes=available,overallocated_minutes=max(committed-available,0),spare_minutes=max(available-committed,0),utilization_bps=bps(committed,available))

@registrar('operations','Delivery risk register','Prioritize likelihood × impact using supplied estimates.',{'risks':[{'id':'vendor','likelihood':4,'impact':5,'owner':True},{'id':'review','likelihood':2,'impact':3,'owner':False}]})
def risks(d):
    records=uniquify(entries(d,'risks'))
    r=[{'id':k,'score':integer(v,'likelihood',1,5)*integer(v,'impact',1,5),'owner_assigned':flag(v,'owner')} for k,v in records.items()]
    r.sort(key=lambda x:(-x['score'],x['id']))
    return output(ranked_risks=r,missing_owners=sum(not x['owner_assigned'] for x in r))

@registrar('operations','Shift or project handoff','Check whether the next team has what it needs to take over.',{'owner':True,'deadline':True,'dependencies':False,'rollback':False,'acceptance':True})
def handoff(d):return agreement_fields(d,{'owner':'Receiving owner','deadline':'Deadline and time zone','dependencies':'Unresolved dependencies','rollback':'Fallback or rollback plan','acceptance':'Acceptance criteria'})

def currency(d):
    cur=text(d,'currency',max_len=3)
    if not re.fullmatch(r'[A-Z]{3}',cur):raise Failure('Use a single uppercase three-letter currency code')
    return cur

@registrar('finance','Invoice reconciliation','Compare invoice and payment totals by a unique reference, with no money movement.',{'currency':'AED','invoices':[{'id':'INV-1','minor':100000}], 'payments':[{'id':'INV-1','minor':85000}]})
def reconcile(d):
    cur=currency(d); left=uniquify(entries(d,'invoices',True));right=uniquify(entries(d,'payments',True))
    result=[]
    for k in sorted(set(left)|set(right)):
        a=integer(left.get(k,{}),'minor',default=0);b=integer(right.get(k,{}),'minor',default=0)
        result.append({'reference':k,'invoice_minor':a,'payment_minor':b,'balance_minor':a-b,
                       'state':'unmatched_payment' if k not in left else 'unpaid' if k not in right else 'matched' if a==b else 'difference'})
    return output(currency=cur,records=result,net_difference_minor=sum(r['balance_minor'] for r in result),payments_made=False)

@registrar('finance','Receivables aging','Summarize open invoice balances by days past due under one currency.',{'currency':'AED','invoices':[{'open_minor':10000,'days_past_due':0},{'open_minor':25000,'days_past_due':40}]})
def aging(d):
    cur=currency(d);totals={'current':0,'1_to_30':0,'31_to_60':0,'61_to_90':0,'over_90':0}
    for r in entries(d,'invoices',True):
        n=integer(r,'days_past_due',-36500,36500)
        k='current' if n<=0 else '1_to_30' if n<=30 else '31_to_60' if n<=60 else '61_to_90' if n<=90 else 'over_90'
        totals[k]+=integer(r,'open_minor')
    return output(currency=cur,buckets_minor=totals,total_minor=sum(totals.values()))

@registrar('finance','Cash-flow scenario','Compare supplied inflows and outflows against a cash buffer. No forecasts are inferred.',{'currency':'AED','opening':1000000,'inflow':300000,'outflow':500000,'buffer':850000})
def cashflow(d):
    cur=currency(d); start=integer(d,'opening',-MAX,MAX)
    inflow=integer(d,'inflow'); out=integer(d,'outflow'); buffer=integer(d,'buffer')
    close=start+inflow-out
    return output(currency=cur,net_change_minor=inflow-out,closing_minor=close,buffer_shortfall_minor=max(buffer-close,0),scenario_only=True)

@registrar('marketing','Campaign economics','Calculate CPC, CPA, conversion and return from supplied counts and revenue.',{'currency':'AED','spend':75000,'clicks':500,'conversions':25,'revenue':150000})
def economics(d):
    cur=currency(d);s=integer(d,'spend'); c=integer(d,'clicks');n=integer(d,'conversions');r=integer(d,'revenue')
    if n>c:raise Failure('Conversions exceed clicks. Supply consistently attributed click data.')
    return output(currency=cur,cpc_minor=s//c if c else None,cpa_minor=s//n if n else None,conversion_bps=bps(n,c),roas_bps=bps(r,s),estimate_only=False)

@registrar('marketing','Experiment readiness','Check the design of a campaign A/B test before launch.',{'one_variable':True,'primary_metric':True,'audience_split':True,'duration':False,'stop_rule':False})
def experiment(d):return agreement_fields(d,{'one_variable':'One treatment variable','primary_metric':'Primary metric','audience_split':'Randomized and comparable audience split','duration':'Defined measurement window','stop_rule':'Predeclared stop and decision rule'})

@registrar('marketing','Content calendar capacity','Compare planned publishing slots with available content.',{'weeks':4,'posts_per_week':3,'ready_assets':8,'review_capacity':10})
def calendar(d):
    requested=integer(d,'weeks',1,52)*integer(d,'posts_per_week',1,100)
    ready=integer(d,'ready_assets');review=integer(d,'review_capacity')
    possible=min(requested,ready,review)
    return output(planned_posts=requested,reviewable_ready_posts=possible,gap=requested-possible,published=False)

@registrar('creative','Client brief completeness','Find missing requirements before design or production.',{'audience':True,'objective':True,'format':True,'rights':False,'feedback_owner':True})
def brief(d):return agreement_fields(d,{'audience':'Primary audience','objective':'Measurable objective','format':'Delivery format and dimensions','rights':'Source asset usage rights','feedback_owner':'Named approver'})

@registrar('creative','Asset delivery validation','Verify dimensions, aspect ratio, and duration against supplied delivery requirements.',{'width':1080,'height':1920,'ratio_width':9,'ratio_height':16,'duration_seconds':35,'max_seconds':30})
def delivery(d):
    w=integer(d,'width',1,20000);h=integer(d,'height',1,20000); rw=integer(d,'ratio_width',1,50);rh=integer(d,'ratio_height',1,50)
    actual=integer(d,'duration_seconds',0,864000);maximum=integer(d,'max_seconds',1,864000)
    return output(aspect_matches=w*rh==h*rw,duration_within_limit=actual<=maximum,duration_over_seconds=max(actual-maximum,0),ready=w*rh==h*rw and actual<=maximum)

@registrar('creative','Storyboard review','Check narrative and production readiness without rendering a video.',{'opening_hook':True,'payoff':True,'readable_cta':False,'audio_plan':True,'legal_assets':False})
def story(d):return agreement_fields(d,{'opening_hook':'Opening hook','payoff':'Narrative payoff','readable_cta':'Readable call to action','audio_plan':'Audio and caption plan','legal_assets':'Approved asset usage'})

@registrar('people','New starter readiness','Review administrative onboarding prerequisites without making hiring decisions.',{'manager':True,'equipment':False,'least_privilege_access':False,'training':True,'start_confirmed':True})
def onboarding(d):return agreement_fields(d,{'manager':'Named manager','equipment':'Required equipment','least_privilege_access':'Role-appropriate access','training':'First-week training','start_confirmed':'Confirmed start plan'})

@registrar('people','Policy answer verification','Flag policy responses that lack a current source or human review.',{'official_source':True,'current_version':False,'applicable_region':True,'needs_exception':True})
def policy(d):
    missing=checks(d,{'official_source':'Official source','current_version':'Current revision','applicable_region':'Applicable region or team'})
    exception=flag(d,'needs_exception')
    return output(ready_for_review=not missing and not exception,missing=missing,refer_to_human=bool(missing or exception),policy_decided=False)

@registrar('people','Training plan capacity','Calculate available training time and identify gaps.',{'learners':5,'minutes_per_learner':90,'weeks':2,'facilitator_minutes_per_week':180})
def training(d):
    learners=integer(d,'learners',1,1000);require=learners*integer(d,'minutes_per_learner',1,10000)
    available=integer(d,'weeks',1,52)*integer(d,'facilitator_minutes_per_week',1,10000)
    return output(needed_facilitator_minutes=require,available_facilitator_minutes=available,gap_minutes=max(require-available,0),assumption='One-to-one instruction; no evaluation of individuals')

@registrar('coordinator','Executive status rollup','Summarize owners, overdue items, and blockages from a supplied work list.',{'items':[{'id':'website','open':True,'owner':True,'overdue':True,'blocked':False},{'id':'billing','open':True,'owner':False,'overdue':False,'blocked':True}]})
def briefing(d):
    open_items=[(k,v) for k,v in uniquify(entries(d,'items')).items() if flag(v,'open')]
    return output(open_count=len(open_items),overdue=[k for k,v in open_items if flag(v,'overdue')],blocked=[k for k,v in open_items if flag(v,'blocked')],unowned=[k for k,v in open_items if not flag(v,'owner')])

@registrar('coordinator','Cross-team priority queue','Rank submitted tasks by urgency, impact, and blocking dependency.',{'tasks':[{'id':'release','impact':5,'urgency':4,'blocks_others':True}]})
def priority(d):
    tasks=uniquify(entries(d,'tasks'))
    q=[{'id':k,'score':integer(x,'impact',1,5)*3+integer(x,'urgency',1,5)*2+int(flag(x,'blocks_others'))*2} for k,x in tasks.items()]
    q.sort(key=lambda x:(-x['score'],x['id']))
    return output(ranked_tasks=q,ordering_rule='3×impact + 2×urgency + 2 if blocking',assigned=False)

@registrar('coordinator','Approval packet check','Verify ownership, cost, reversibility, and evidence before requesting approval.',{'named_owner':True,'cost_disclosed':True,'impact_disclosed':True,'rollback':False,'evidence':True})
def approval(d):return agreement_fields(d,{'named_owner':'Named approver','cost_disclosed':'Cost and limits','impact_disclosed':'Affected people and systems','rollback':'Rollback or explicit irreversible warning','evidence':'Evidence and source of truth'})

def run(skill_id,payload):
    s=payload.get('input')
    if not isinstance(s,str) or len(s)>32000:raise Failure('Use a JSON object of at most 32,000 characters')
    def pairs(pp):
        obj={}
        for k,v in pp:
            if k in obj:raise ValueError('duplicate key')
            obj[k]=v
        return obj
    def constant(_):raise ValueError('non-finite number')
    try:d=json.loads(s,object_pairs_hook=pairs,parse_constant=constant)
    except (ValueError,RecursionError) as exc:raise Failure('Paste a valid JSON object without duplicate keys') from exc
    if not isinstance(d,dict):raise Failure('Paste a JSON object')
    return RUNNERS[skill_id](d)


@registrar('creative','Photo export preflight','Compare image dimensions, delivery size and transparency requirements.',{
    'width':1600,'height':900,'max_width':1920,'max_height':1080,'size_kib':630,'max_kib':500,
    'transparent_source':True,'format':'jpeg'})
def photo_export(d):
    width=integer(d,'width',1,40000);height=integer(d,'height',1,40000)
    mw=integer(d,'max_width',1,40000);mh=integer(d,'max_height',1,40000)
    size=integer(d,'size_kib',0,MAX);limit=integer(d,'max_kib',1,MAX)
    fmt=choice(d,'format',('jpeg','png')); needs_alpha=flag(d,'transparent_source')
    return output(dimensions_ok=width<=mw and height<=mh,size_ok=size<=limit,
                  over_kib=max(size-limit,0),preserves_transparency=not needs_alpha or fmt=='png')

@registrar('creative','Video delivery preflight','Compare video width, height, duration and frame rate against a supplied brief.',{
    'width':1080,'height':1920,'required_width':1080,'required_height':1920,'fps':30,'required_fps':30,
    'duration_seconds':52,'maximum_seconds':60,'captions_checked':True})
def video_preflight(d):
    dims=integer(d,'width',1,40000)==integer(d,'required_width',1,40000)
    dims=integer(d,'height',1,40000)==integer(d,'required_height',1,40000) and dims
    fps=integer(d,'fps',1,240)==integer(d,'required_fps',1,240)
    secs=integer(d,'duration_seconds',0,86400);maxs=integer(d,'maximum_seconds',1,86400)
    captions=flag(d,'captions_checked')
    return output(dimensions_match=dims,frame_rate_matches=fps,duration_over_seconds=max(secs-maxs,0),
                  captions_checked=captions,ready=dims and fps and secs<=maxs and captions)

@registrar('creative','Asset production capacity','Calculate how many deliverables can be edited and checked this week.',{
    'requested_assets':18,'edit_minutes':400,'minutes_per_asset':25,'review_minutes':180,'review_minutes_per_asset':12})
def asset_plan(d):
    requested=integer(d,'requested_assets',1,10000)
    editing=integer(d,'edit_minutes',0,MAX)//integer(d,'minutes_per_asset',1,10000)
    review=integer(d,'review_minutes',0,MAX)//integer(d,'review_minutes_per_asset',1,10000)
    possible=min(editing,review,requested)
    return output(edit_capacity=editing,review_capacity=review,ready_capacity=possible,gap=requested-possible)

@registrar('marketing','Short-form hook readiness','Check the opening timing, mobile legibility and review gates for an ad.',{
    'hook_seconds':4,'hook_limit_seconds':3,'mobile_text_readable':True,'clear_offer':True,'cta_visible':False,'claims_verified':True})
def hook_review(d):
    hook=integer(d,'hook_seconds',0,3600);limit=integer(d,'hook_limit_seconds',1,60)
    missing=checks(d,{'mobile_text_readable':'Readable mobile text','clear_offer':'Clear offer','cta_visible':'Visible next action','claims_verified':'Verified marketing claims'})
    return output(hook_within_budget=hook<=limit,over_seconds=max(hook-limit,0),missing=missing,ready=hook<=limit and not missing,published=False)
