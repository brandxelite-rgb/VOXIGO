"""Deterministic, offline call preparation and review. Never places a call."""
import json
from core import Failure

def _entry(title,description,role,example):
    return {'title':title,'description':description,'role':role,'input_type':'json','example':example,'ai_refinement':False}

SKILLS={
 'call_consent_check':_entry('Callback consent review','Check documented permission, opt-outs, timing and approval before human review.','reception',{
   'purpose':'requested_callback','basis':'inbound_request','suppression':'clear','permission_scope_matches':True,
   'contact_verified':True,'time_window':'inside','owner_approved':True}),
 'call_reception_script':_entry('Reception call script','Create an AI-disclosing opening, safe intake questions and a human handoff.','reception',{
   'company':'Brandx','agent':'Asha','department':'reception','context':'incoming'}),
 'call_lead_qualification':_entry('Lead qualification','Identify known sales details, missing questions and a suggested disposition.','sales',{
   'need':'Product demo','timeframe':'This month','budget_confirmed':False,'decision_contact_confirmed':True,
   'fit_confirmed':True,'follow_up_requested':True,'opted_out':False}),
 'call_sales_objection':_entry('Sales objection response','Draft respectful replies that do not invent terms or use pressure.','sales',{
   'objection':'price','verified_offer':'A written quote is available','opted_out':False}),
 'call_followup_plan':_entry('Call follow-up planner','Create a manual next-action plan with consent and scheduling checks.','sales',{
   'disposition':'interested','contact_allowed':True,'opted_out':False,
   'agreed_window':'Next Tuesday afternoon, customer local time','promise':'Share the approved quote'}),
 'call_support_triage':_entry('Support call triage','Route a support issue to the right queue without collecting secrets.','support',{
   'category':'account_access','impact':'multiple_users','identity_verified':False,'sensitive_data_exposed':False}),
 'call_qa_disposition':_entry('Call QA and disposition','Score factual checklist inputs, flag compliance risks and record a disposition.','support',{
   'checks':{'ai_disclosed':True,'security_respected':True,'optout_respected':True,'accurate_claims':True,'clear_next_step':False},
   'outcome':'follow_up','customer_requested_followup':True,'contact_allowed':True,'opted_out':False})
}

def _str(d,key,limit,optional=False):
    raw=d.get(key,'') if optional else d.get(key)
    if not isinstance(raw,str) or len(raw)>limit or (not optional and not raw.strip()):
        raise Failure('Invalid '+key)
    if any(ord(char)<32 and char not in '\n\t' for char in raw):
        raise Failure('Invalid characters in '+key)
    return raw.strip()

def _enum(d,key,allowed):
    raw=_str(d,key,60)
    if raw not in allowed:raise Failure('Choose a valid '+key)
    return raw

def _flag(d,key):
    raw=d.get(key)
    if not isinstance(raw,bool):raise Failure(key+' must be true or false')
    return raw

def _consent(d):
    purpose=_enum(d,'purpose',{'requested_callback','existing_case','marketing'})
    basis=_enum(d,'basis',{'documented_opt_in','inbound_request','none','unknown'})
    suppression=_enum(d,'suppression',{'clear','opted_out','do_not_contact','unknown'})
    window=_enum(d,'time_window',{'inside','outside','unknown'})
    scope=_flag(d,'permission_scope_matches')
    verified=_flag(d,'contact_verified')
    approved=_flag(d,'owner_approved')
    blockers=[]
    if suppression in {'opted_out','do_not_contact'}:
        return {'disposition':'suppress_contact','eligible_for_manual_review':False,'blockers':['Do not call or switch channels to bypass the opt-out.'],
                'places_call':False}
    if suppression=='unknown':blockers.append('Verify suppression status first.')
    if basis in {'none','unknown'} or not scope: blockers.append('Verify documented permission for this exact purpose.')
    if purpose=='marketing' and basis!='documented_opt_in': blockers.append('An inbound inquiry is not a marketing opt-in.')
    if window!='inside':blockers.append('Verify that timing is allowed in the recipient’s local time.')
    if not verified:blockers.append('Verify the destination independently.')
    if not approved:blockers.append('Obtain approval for this exact callback.')
    return {'disposition':'hold_for_review' if blockers else 'eligible_for_manual_review',
            'eligible_for_manual_review':not blockers,'blockers':blockers,'places_call':False,
            'note':'Operational checklist only. Verify the rules that apply to your business and recipient.'}

def _reception(d):
    company=_str(d,'company',70)
    agent=_str(d,'agent',45)
    label=_enum(d,'department',{'reception','sales','support'})
    context=_enum(d,'context',{'incoming','approved_callback'})
    opening=f'Hello, this is {agent}, an AI assistant with {company}.'
    opening+= ' You requested a callback. Is now a good time?' if context=='approved_callback' else ' How can I help today?'
    prompts={
      'reception':['Is this about a new inquiry or an existing case?','Which team were you trying to reach?'],
      'sales':['What would you like help with?','What timing would work for you?'],
      'support':['What is the issue and when did it start?','Do you have a case reference you can share?']
    }
    return {'opening':opening,'questions':prompts[label],
            'decline':'No problem. I’ll stop here and respect your contact preference.',
            'handoff':'I can request a human handoff. I cannot promise that someone is available now.',
            'privacy':'Do not ask for passwords, one-time codes, or payment card details.'}

def _qualify(d):
    need=_str(d,'need',300,True); timeframe=_str(d,'timeframe',100,True)
    budget=_flag(d,'budget_confirmed'); decision=_flag(d,'decision_contact_confirmed'); fit=_flag(d,'fit_confirmed')
    follow=_flag(d,'follow_up_requested'); opt=_flag(d,'opted_out')
    questions=[]
    if not need:questions.append('What outcome are you trying to achieve?')
    if not timeframe:questions.append('Is there a target date, or are you still exploring?')
    if not budget:questions.append('If you want to share it, is there a budget range we should work within?')
    if not decision:questions.append('Who else would you like involved in a follow-up?')
    if not fit:questions.append('Which requirements must the proposed solution meet?')
    if opt:disposition, next_step='do_not_contact','Record the opt-out. Do not follow up.'
    elif fit and need and follow:disposition,next_step='qualified_for_review','Have a human review the requirements and confirm the requested next step.'
    else:disposition,next_step='needs_discovery','Capture missing details if the customer wishes to continue.'
    return {'disposition':disposition,'need':need,'timeframe':timeframe,'questions':[] if opt else questions,
            'next_step':next_step,'signals_confirmed':sum(bool(v) for v in [need,timeframe,budget,decision,fit,follow])}

def _objection(d):
    reason=_enum(d,'objection',{'price','timing','trust','existing_supplier','not_interested','needs_approval','other'})
    offer=_str(d,'verified_offer',300,True)
    opt=_flag(d,'opted_out')
    if opt or reason=='not_interested':
        return {'reply':'Understood. Thanks for your time. I’ll end the call here.',
                'question':None,'next_step':'Record any explicit opt-out. Do not push or continue pitching.','safe_to_continue':False}
    responses={
      'price':('I understand that cost matters.','Would you like to compare the essentials with optional items?'),
      'timing':('I understand this may not be the right time.','Would you prefer to stop here, or choose a time yourself?'),
      'trust':('It makes sense to verify who you are dealing with.','Would a link to our verified company contact or written information help?'),
      'existing_supplier':('You may not need another supplier.','Is there anything your current arrangement does not cover?'),
      'needs_approval':('Of course. You should review this with the right people.','Would a written summary help that review?'),
      'other':('Thanks for explaining your concern.','What would you need clarified before deciding whether to continue?')
    }
    reply,question=responses[reason]
    return {'reply':reply,'question':question,'verified_fact_for_review':offer or None,
            'next_step':'Use only approved facts. Do not offer unapproved discounts or create urgency.','safe_to_continue':True}

def _followup(d):
    disposition=_enum(d,'disposition',{'interested','information_requested','action_required','no_answer','declined','resolved'})
    allowed=_flag(d,'contact_allowed'); opt=_flag(d,'opted_out')
    window=_str(d,'agreed_window',120,True); promised=_str(d,'promise',250,True)
    if opt or disposition=='declined':return {'state':'no_contact','draft_action':None,'send_automatically':False}
    if not allowed:return {'state':'hold_for_permission','draft_action':None,'send_automatically':False}
    if disposition=='resolved' and not promised:return {'state':'close_case','draft_action':None,'send_automatically':False}
    if not window:return {'state':'hold_for_agreed_time','draft_action':None,'send_automatically':False}
    return {'state':'ready_for_human_review','draft_action':{'window':window,'task':promised or 'Review the agreed follow-up.'},
            'send_automatically':False,'note':'Confirm time zone and channel before scheduling or sending.'}

def _triage(d):
    category=_enum(d,'category',{'account_access','billing','service_outage','security','general','immediate_danger'})
    impact=_enum(d,'impact',{'one_user','multiple_users','unknown'})
    verified=_flag(d,'identity_verified'); data=_flag(d,'sensitive_data_exposed')
    if category=='immediate_danger':return {'queue':'human_escalation','priority':'urgent',
        'next_step':'Do not try to manage an emergency on this line. Direct the caller to their local emergency service and alert a human supervisor.'}
    security=data or category=='security'
    high=security or (category=='service_outage' and impact=='multiple_users')
    return {'queue':'security_response' if security else category,'priority':'urgent' if security else 'high' if high else 'normal',
            'identity_required_before_account_action':not verified and category in {'account_access','billing','security'},
            'next_step':'Escalate to a human promptly.' if high else 'Capture the symptom and case reference, and route to support.',
            'privacy':'Do not request passwords, one-time codes, full card numbers, or unnecessary personal details.'}

def _qa(d):
    checks=d.get('checks')
    if not isinstance(checks,dict):raise Failure('checks must be an object')
    recorded={k:_flag(checks,k) for k in ('ai_disclosed','security_respected','optout_respected','accurate_claims','clear_next_step')}
    outcome=_enum(d,'outcome',{'resolved','follow_up','not_interested','escalated','no_answer'})
    requested=_flag(d,'customer_requested_followup'); allowed=_flag(d,'contact_allowed'); opt=_flag(d,'opted_out')
    critical=[k for k in ('ai_disclosed','security_respected','optout_respected','accurate_claims') if not recorded[k]]
    disposition='suppress_contact' if opt else 'supervisor_review' if critical else outcome
    if disposition=='follow_up' and not (requested and allowed):disposition='hold_for_permission'
    return {'disposition':disposition,'passed':not critical and all(recorded.values()),'score_percent':20*sum(recorded.values()),
            'critical_flags':critical,'coaching':[k for k,ok in recorded.items() if not ok],'dispatches_action':False}

_RUNNERS={'call_consent_check':_consent,'call_reception_script':_reception,'call_lead_qualification':_qualify,
          'call_sales_objection':_objection,'call_followup_plan':_followup,
          'call_support_triage':_triage,'call_qa_disposition':_qa}

def run(skill_id,payload):
    if skill_id not in _RUNNERS:raise Failure('Telecalling skill not found',404)
    raw=payload.get('input') if isinstance(payload,dict) else None
    if not isinstance(raw,str) or len(raw)>8000:raise Failure('Enter a JSON object under 8,000 characters')
    def unique(pairs):
        result={}
        for key,v in pairs:
            if key in result:raise ValueError('Duplicate JSON key')
            result[key]=v
        return result
    try:d=json.loads(raw,object_pairs_hook=unique)
    except (ValueError,RecursionError):raise Failure('Enter valid JSON with unique field names')
    if not isinstance(d,dict):raise Failure('Input must be a JSON object')
    return _RUNNERS[skill_id](d)
