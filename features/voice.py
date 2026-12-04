"""Twilio PSTN -> OpenAI Realtime SIP with verified tenant routing."""
import base64
import binascii
import hashlib
import hmac
import json
import re
import secrets
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, quote, urlencode
from urllib.request import Request, HTTPRedirectHandler, build_opener
from xml.etree import ElementTree as ET

from core import Failure, digest, utc, value
from release import origin, settings

PHONE = re.compile(r'\+[1-9][0-9]{7,14}')
IDENT = re.compile(r'[A-Za-z0-9_-]{8,128}')
TOKEN = re.compile(r'[A-Za-z0-9_-]{30,96}')
VOICE = {'neutral':'marin','warm':'cedar','bright':'coral'}
CARRIER_CALL = re.compile(r'CA[0-9a-fA-F]{32}')
SIP_HOSTS = {'global':'sip.api.openai.com','eu':'sip-eu.api.openai.com','in':'sip-in.api.openai.com'}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None
PSTN = '/hooks/full/voice/carrier'
OPENAI = '/hooks/full/voice/openai'
API = '/api/full/voice'


def init(store):
    with store.tx() as c:
        c.executescript("""
          CREATE TABLE IF NOT EXISTS audio_settings(
             tenant TEXT REFERENCES tenants(id), agent TEXT REFERENCES agents(id),
             transfer_to TEXT, PRIMARY KEY(tenant,agent));
          CREATE TABLE IF NOT EXISTS audio_routes(
             route_hash TEXT PRIMARY KEY, tenant TEXT REFERENCES tenants(id),
             agent TEXT REFERENCES agents(id), carrier_id TEXT, direction TEXT, expires INT,
             call_id TEXT UNIQUE);
          CREATE TABLE IF NOT EXISTS audio_calls(
             id TEXT PRIMARY KEY, tenant TEXT REFERENCES tenants(id), agent TEXT REFERENCES agents(id),
             direction TEXT, state TEXT, created INT);
          CREATE TABLE IF NOT EXISTS audio_callbacks(
             tenant TEXT REFERENCES tenants(id), request_id TEXT, agent TEXT REFERENCES agents(id),
             recipient TEXT, state TEXT, carrier_id TEXT, created INT, PRIMARY KEY(tenant,request_id));
        """)


def sign_openai(secret, headers, raw, now):
    if not secret.startswith('whsec_'):
        return False
    try:
        epoch = headers.get('webhook-timestamp','')
        event_id = headers.get('webhook-id','')
        sig = headers.get('webhook-signature','')
        if not IDENT.fullmatch(event_id) or len(sig)>3072 or not re.fullmatch(r'[0-9]{1,12}', epoch) or abs(now-int(epoch))>300:
            return False
        key=base64.b64decode(secret[6:],validate=True)
        if len(key)<16:return False
        data=(event_id+'.'+epoch+'.').encode()+raw
        expected=base64.b64encode(hmac.new(key,data,hashlib.sha256).digest())
        return any(v.startswith('v1,') and hmac.compare_digest(expected,v[3:].encode())
                   for v in sig.split())
    except (ValueError, binascii.Error, UnicodeError):
        return False


def carrier_fields(secret, headers, raw, url):
    if not secret or not url.startswith('https://'):
        raise Failure('Voice webhook is not configured',503)
    try:
        fields=dict(parse_qsl(raw.decode(),keep_blank_values=True,max_num_fields=100))
        # Twilio sorts form parameters by name and appends each name/value to the exact public URL.
        # Reject duplicate keys rather than collapsing differently than the upstream signer.
        if len(fields)!=len(parse_qsl(raw.decode(),keep_blank_values=True,max_num_fields=100)):
            raise ValueError()
        data=url+''.join(k+fields[k] for k in sorted(fields))
        expected=base64.b64encode(hmac.new(secret.encode(),data.encode(),hashlib.sha1).digest())
        if not hmac.compare_digest(expected,headers.get('X-Twilio-Signature','').encode()):
            raise ValueError()
        if fields.get('AccountSid')!=settings('VOICE_TWILIO_ACCOUNT_SID'):
            raise ValueError()
        return fields
    except (ValueError,UnicodeError):
        raise Failure('Invalid carrier webhook signature',403)


def _api(url,payload,authorization,form=False):
    req=Request(url,data=(urlencode(payload).encode() if form else json.dumps(payload).encode()),
                headers={'Authorization':authorization,'Content-Type':'application/x-www-form-urlencoded' if form else 'application/json'},
                method='POST')
    try:
        with build_opener(NoRedirect()).open(req,timeout=7) as response:
            raw=response.read(262145)
            if len(raw)>262144:raise ValueError()
            result=json.loads(raw) if raw else {}
            if not isinstance(result,dict):raise ValueError()
            return result
    except (HTTPError,URLError,TimeoutError,ValueError,OSError):
        # Network errors after dispatch are ambiguous; callers persist review states and never retry.
        raise Failure('Voice provider result could not be confirmed; reconcile before retrying',502)


def _openai(call_id,action,payload):
    key=settings('OPENAI_API_KEY')
    if not key or not IDENT.fullmatch(call_id):
        raise Failure('Realtime voice is not configured',503)
    return _api('https://api.openai.com/v1/realtime/calls/'+quote(call_id,safe='')+'/'+action,payload,'Bearer '+key)


def active():
    return (settings('VOICE_ENABLED')=='1' and bool(settings('OPENAI_API_KEY'))
            and bool(settings('VOICE_OPENAI_WEBHOOK_SECRET'))
            and bool(settings('VOICE_TWILIO_AUTH_TOKEN'))
            and bool(re.fullmatch(r'AC[0-9a-fA-F]{32}',settings('VOICE_TWILIO_ACCOUNT_SID')))
            and bool(re.fullmatch(r'proj_[A-Za-z0-9_-]{6,100}',settings('VOICE_OPENAI_PROJECT')))
            and bool(settings('VOICE_REALTIME_MODEL'))
            and (settings('VOICE_SIP_REGION') or 'global') in SIP_HOSTS)


def _number_allowed(number, name):
    prefixes=[p for p in settings(name).split(',') if re.fullmatch(r'\+[1-9][0-9]{0,5}',p)]
    return bool(PHONE.fullmatch(number) and any(number.startswith(p) for p in prefixes))


def _twiml(token=None):
    root=ET.Element('Response')
    if token:
        host=SIP_HOSTS.get(settings('VOICE_SIP_REGION') or 'global')
        if not host:raise Failure('Invalid SIP region',503)
        ET.SubElement(root,'Say').text='You are speaking with the Brandx automated AI assistant.'
        dial=ET.SubElement(root,'Dial',answerOnBridge='true',timeLimit='900')
        ET.SubElement(dial,'Sip').text='sip:'+settings('VOICE_OPENAI_PROJECT')+'@'+host+';transport=tls?x-brandx-route='+token
        ET.SubElement(root,'Say').text='Thanks for calling. Goodbye.'
    else:
        ET.SubElement(root,'Say').text='This voice line is unavailable.'
        ET.SubElement(root,'Hangup')
    return ET.tostring(root,encoding='unicode')


def _create_route(c, tenant, agent, direction, carrier_id=None):
    now=utc()
    c.execute('DELETE FROM audio_routes WHERE expires<?',(now-3600,))
    token=(base64.urlsafe_b64encode(hmac.new(settings('VOICE_TWILIO_AUTH_TOKEN').encode(),
           ('brandx-route:v1:'+tenant+':'+agent+':'+carrier_id).encode(),hashlib.sha256).digest()).decode().rstrip('=')
           if carrier_id else secrets.token_urlsafe(32))
    c.execute('INSERT OR IGNORE INTO audio_routes VALUES(?,?,?,?,?,?,NULL)',(digest(token),tenant,agent,carrier_id,direction,now+120))
    return token


def _scoped_phone(c, t, aid):
    a=c.execute('SELECT * FROM agents WHERE tenant=? AND id=? AND enabled=1 AND NOT EXISTS(SELECT 1 FROM locked_tenants WHERE tenant=?)',(t,aid,t)).fetchone()
    if not a or not a['phone'] or not PHONE.fullmatch(a['phone']):
        raise Failure('Choose an active agent with a verified phone line',404)
    if not c.execute("SELECT 1 FROM verified_channels WHERE tenant=? AND channel='phone' AND address=?",(t,a['phone'])).fetchone():
        raise Failure('Agent phone channel is not verified',403)
    return a


def inbound_carrier(store, raw, headers, path):
    f=carrier_fields(settings('VOICE_TWILIO_AUTH_TOKEN'),headers,raw,origin()+path)
    if not active():return _twiml()
    called=f.get('To',''); caller=f.get('From',''); sid=f.get('CallSid','')
    a=store.agent('phone',called)
    if not a or not CARRIER_CALL.fullmatch(sid):return _twiml()
    t,aid=a['tenant'],a['id']
    with store.tx(True) as c:
        try:_scoped_phone(c,t,aid)
        except Failure:return _twiml()
        if a['audience']!='public':
            level=c.execute('SELECT level FROM contacts WHERE tenant=? AND contact=?',(t,caller.lstrip('+'))).fetchone()
            if not level or (a['audience']=='owner' and level['level']!='owner'):return _twiml()
        exists=c.execute("SELECT 1 FROM audio_routes WHERE tenant=? AND carrier_id=?",(t,sid)).fetchone()
        limit=settings('VOICE_MAX_INBOUND_HOUR') or '120'
        if not re.fullmatch(r'[1-9][0-9]{0,3}',limit):raise Failure('Invalid voice limits',503)
        count=c.execute("SELECT COUNT(*) FROM audio_routes WHERE tenant=? AND direction='inbound' AND expires>?",(t,utc()-3480)).fetchone()[0]
        if not exists and count>=int(limit):return _twiml()
        token=_create_route(c,t,aid,'inbound',sid)
    return _twiml(token)


def inbound_openai(store, body):
    if body.get('type')!='realtime.call.incoming':return {'ignored':True}
    if not active():raise Failure('Realtime voice is not configured',503)
    d=body.get('data') or {}
    if not isinstance(d,dict):raise Failure('Invalid voice event')
    call=d.get('call_id'); headers=d.get('sip_headers',[])
    if not isinstance(call,str) or not IDENT.fullmatch(call) or not isinstance(headers,list):
        raise Failure('Invalid voice event')
    tokens=[h.get('value') for h in headers if isinstance(h,dict) and isinstance(h.get('name'),str) and h['name'].lower()=='x-brandx-route']
    token=tokens[0] if len(tokens)==1 else None
    with store.tx(True) as c:
        prior=c.execute('SELECT state FROM audio_calls WHERE id=?',(call,)).fetchone()
        if prior:return {'state':prior['state'],'duplicate':True}
        r=c.execute("""SELECT r.*,a.name,a.voice FROM audio_routes r JOIN agents a
            ON a.id=r.agent AND a.tenant=r.tenant AND a.enabled=1
            WHERE r.route_hash=? AND r.expires>=? AND r.call_id IS NULL
              AND NOT EXISTS(SELECT 1 FROM locked_tenants x WHERE x.tenant=r.tenant)""",
            (digest(token),utc())).fetchone() if isinstance(token,str) and TOKEN.fullmatch(token) else None
        if r:
            c.execute('UPDATE audio_routes SET call_id=? WHERE route_hash=?',(call,r['route_hash']))
            c.execute('INSERT INTO audio_calls VALUES(?,?,?,?,?,?)',(call,r['tenant'],r['agent'],r['direction'],'accepting',utc()))
            store.log(c,r['tenant'],'voice.accepting',call)
    if not r:
        try:_openai(call,'reject',{'status_code':403})
        except Failure:pass
        return {'state':'rejected'}
    try:
        _openai(call,'accept',{'type':'realtime','model':settings('VOICE_REALTIME_MODEL'),
                               'instructions':'You are the spoken AI assistant for this company, named '+r['name']+
                                              '. State that you are an AI assistant. Be concise. Do not promise or execute purchases, payments, or callbacks. Never ask for passwords or payment card details. If asked for human support, explain the owner may transfer the call. Never claim transfer completed.',
                               'audio':{'output':{'voice':VOICE.get(r['voice'],'marin')},
                                        'input':{'turn_detection':{'type':'server_vad','create_response':True,'interrupt_response':True}}}})
        state='accepted'
    except Failure:
        state='accept_needs_review'
    with store.tx(True) as c:
        c.execute('UPDATE audio_calls SET state=? WHERE id=? AND state=?',(state,call,'accepting'))
        store.log(c,r['tenant'],'voice.'+state,call)
    return {'state':state}


def callback(store,t,d):
    if not active() or settings('VOICE_CALLBACKS_ENABLED')!='1':raise Failure('Callbacks are disabled',503)
    aid=value(d,'agent',40); to=value(d,'to',20); request_id=value(d,'request_id',80)
    if d.get('approved') is not True or d.get('consent') is not True:raise Failure('Confirm consent and approval for this exact callback',403)
    if not IDENT.fullmatch(request_id) or not _number_allowed(to,'VOICE_CALLBACK_PREFIXES'):
        raise Failure('Invalid request ID or destination prefix')
    with store.tx(True) as c:
        a=_scoped_phone(c,t,aid)
        if a['phone']==to:raise Failure('Cannot call the outbound line itself')
        old=c.execute('SELECT * FROM audio_callbacks WHERE tenant=? AND request_id=?',(t,request_id)).fetchone()
        if old:
            if old['agent']!=aid or old['recipient']!=to:raise Failure('Request ID already used for a different callback',409)
            return {'state':old['state'],'carrier_id':old['carrier_id'],'duplicate':True}
        count=c.execute('SELECT COUNT(*) FROM audio_callbacks WHERE tenant=? AND created>?',(t,utc()-3600)).fetchone()[0]
        if count>=10:raise Failure('Maximum callback attempts reached',429)
        c.execute('INSERT INTO audio_callbacks VALUES(?,?,?,?,?,?,?)',(t,request_id,aid,to,'submitting',None,utc()))
        token=_create_route(c,t,aid,'callback')
        store.log(c,t,'voice.callback_requested',request_id)
    account=settings('VOICE_TWILIO_ACCOUNT_SID'); pwd=settings('VOICE_TWILIO_AUTH_TOKEN')
    basic=base64.b64encode((account+':'+pwd).encode()).decode()
    try:
        receipt=_api('https://api.twilio.com/2010-04-01/Accounts/'+account+'/Calls.json',
                     {'To':to,'From':a['phone'],'Twiml':_twiml(token),'Timeout':25,'TimeLimit':900},'Basic '+basic,True)
        carrier=receipt.get('sid') if isinstance(receipt,dict) else None
        if not isinstance(carrier,str) or not re.fullmatch(r'CA[0-9a-fA-F]{32}',carrier):raise Failure('Unconfirmed callback',502)
        state='submitted'
    except Failure:
        carrier=None;state='needs_review'
    with store.tx(True) as c:
        c.execute('UPDATE audio_callbacks SET state=?,carrier_id=? WHERE tenant=? AND request_id=?',(state,carrier,t,request_id))
        store.log(c,t,'voice.callback_'+state,request_id)
    return {'state':state,'carrier_id':carrier}


def transfer(store,t,d):
    if not active():raise Failure('Realtime voice is not configured',503)
    call_id=value(d,'call_id',128)
    if d.get('approved') is not True:raise Failure('Transfer must be explicitly approved',403)
    with store.tx(True) as c:
        row=c.execute("""SELECT v.state,v.created,s.transfer_to FROM audio_calls v LEFT JOIN audio_settings s
                       ON s.tenant=v.tenant AND s.agent=v.agent WHERE v.tenant=? AND v.id=?
                       AND NOT EXISTS(SELECT 1 FROM locked_tenants x WHERE x.tenant=v.tenant)""",(t,call_id)).fetchone()
        if not row:raise Failure('Call not found',404)
        if row['state']!='accepted' or utc()-row['created']>=900:raise Failure('Call is not eligible for transfer',409)
        target=row['transfer_to']
        if 'expected_target' in d and not hmac.compare_digest(value(d,'expected_target',20).encode(),(target or '').encode()):
            raise Failure('Transfer destination changed; reload and approve the current number',409)
        if not target or not _number_allowed(target,'VOICE_TRANSFER_PREFIXES'):
            raise Failure('No approved transfer destination is configured',409)
        c.execute('UPDATE audio_calls SET state=? WHERE tenant=? AND id=?',('transfer_submitting',t,call_id))
    try:_openai(call_id,'refer',{'target_uri':'tel:'+target});state='transfer_submitted'
    except Failure:state='transfer_needs_review'
    with store.tx(True) as c:
        c.execute('UPDATE audio_calls SET state=? WHERE tenant=? AND id=?',(state,t,call_id))
        store.log(c,t,'voice.'+state,call_id)
    return {'state':state}


def route(handler,store,method,path):
    if path not in {PSTN,OPENAI,API,API+'/settings',API+'/callback',API+'/transfer'}:return False
    if path in {PSTN,OPENAI} and method!='POST':raise Failure('Method not allowed',405)
    if path==PSTN:
        handler.reply(200,inbound_carrier(store,handler.body(),handler.headers,handler.path),'text/xml');return True
    if path==OPENAI:
        raw=handler.body()
        if not sign_openai(settings('VOICE_OPENAI_WEBHOOK_SECRET'),handler.headers,raw,utc()):
            raise Failure('Invalid OpenAI voice webhook signature',403)
        handler.reply(200,inbound_openai(store,handler.json_body(raw)));return True
    t=handler.auth(True)['tenant']
    if path==API and method=='GET':
        with store.tx() as c:
            calls=[dict(r) for r in c.execute('SELECT id,agent,direction,state,created FROM audio_calls WHERE tenant=? ORDER BY created DESC LIMIT 30',(t,))]
            callbacks=[dict(r) for r in c.execute('SELECT request_id,agent,state,carrier_id,created FROM audio_callbacks WHERE tenant=? ORDER BY created DESC LIMIT 30',(t,))]
            transfers=[dict(r) for r in c.execute('SELECT agent,transfer_to FROM audio_settings WHERE tenant=?',(t,))]
        handler.reply(200,{'enabled':active(),'callbacks_enabled':active() and settings('VOICE_CALLBACKS_ENABLED')=='1','calls':calls,'callbacks':callbacks,'transfers':transfers});return True
    if method!='POST':raise Failure('Method not allowed',405)
    d=handler.json_body(handler.body())
    if path==API+'/settings':
        aid=value(d,'agent',40); target=value(d,'transfer_to',20)
        if target and not _number_allowed(target,'VOICE_TRANSFER_PREFIXES'):raise Failure('Transfer destination is outside approved prefixes')
        with store.tx(True) as c:
            a=_scoped_phone(c,t,aid)
            if target==a['phone']:raise Failure('Cannot transfer onto the inbound line')
            c.execute('INSERT INTO audio_settings VALUES(?,?,?) ON CONFLICT(tenant,agent) DO UPDATE SET transfer_to=excluded.transfer_to',(t,aid,target or None))
            store.log(c,t,'voice.transfer_destination_updated',aid)
        handler.reply(200,{'saved':True});return True
    if path==API+'/callback':
        handler.reply(200,callback(store,t,d));return True
    if path==API+'/transfer':
        handler.reply(200,transfer(store,t,d));return True
    raise Failure('Method not allowed',405)
