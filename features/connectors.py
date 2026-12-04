"""Tenant-scoped Google read integrations and approved/signed ERP lead export."""
import base64, hashlib, hmac, json, secrets
from urllib.error import URLError
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener

from core import Failure, same, utc, value
from release import settings
try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except ImportError:
    AESGCM = None

PREFIX='/api/full/connectors'
SCOPES={
    'gmail':'https://www.googleapis.com/auth/gmail.readonly',
    'calendar':'https://www.googleapis.com/auth/calendar.events.readonly',
    'drive':'https://www.googleapis.com/auth/drive.metadata.readonly',
}
AUTH='https://accounts.google.com/o/oauth2/v2/auth'
TOKEN='https://oauth2.googleapis.com/token'
ERP_READ={'customers','invoices','products'}
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*a,**k):return None

def request(url,method='GET',headers=None,body=None):
    q=Request(url,data=body,headers={'Accept':'application/json',**(headers or {})},method=method)
    try:
        with build_opener(NoRedirect()).open(q,timeout=10) as r:
            raw=r.read(1_048_577)
            if len(raw)>1048576:raise Failure('Provider response too large',502)
            result=json.loads(raw)
            if not isinstance(result,dict):raise Failure('Unexpected provider response',502)
            return result
    except (URLError, OSError, ValueError) as e:
        raise Failure('Provider request failed; verify provider access and configuration',502) from None

def init(store):
    with store.tx(True) as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS connector_states(hash TEXT PRIMARY KEY, tenant TEXT NOT NULL REFERENCES tenants(id), actor TEXT NOT NULL, verifier TEXT NOT NULL, expires INT NOT NULL, services TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS connector_installs(tenant TEXT PRIMARY KEY REFERENCES tenants(id), state_hash TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS connector_google(tenant TEXT PRIMARY KEY REFERENCES tenants(id), sealed TEXT NOT NULL, scopes TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS connector_erp_actions(id TEXT PRIMARY KEY, tenant TEXT NOT NULL REFERENCES tenants(id), payload TEXT NOT NULL, digest TEXT NOT NULL, state TEXT NOT NULL, provider_id TEXT);
        """)

def _sha(s):return hashlib.sha256(s.encode()).hexdigest()
def _b64(b):return base64.urlsafe_b64encode(b).decode().rstrip('=')
def vault():
    raw=settings('BRANDX_CONNECTOR_VAULT_KEY')
    if AESGCM is None or not raw:raise Failure('Connector vault not configured',503)
    try:
        key=base64.b64decode(raw+'='*(-len(raw)%4),altchars=b'-_',validate=True)
        if len(key)!=32:raise ValueError('key length')
        return AESGCM(key)
    except ValueError:raise Failure('Connector vault key must contain 32 random bytes',503) from None

def seal(t,token):
    nonce=secrets.token_bytes(12)
    return _b64(nonce+vault().encrypt(nonce,token.encode(),('brandx-google-v1:'+t).encode()))

def unseal(t,blob):
    v=vault()
    try:
        data=base64.urlsafe_b64decode(blob+'='*(-len(blob)%4))
        return v.decrypt(data[:12],data[12:],('brandx-google-v1:'+t).encode()).decode()
    except Exception:raise Failure('Unable to read connector vault; check the configured key',503) from None

def _google_config():
    i=settings('BRANDX_GOOGLE_CLIENT_ID')
    s=settings('BRANDX_GOOGLE_CLIENT_SECRET')
    raw=settings('PUBLIC_BASE_URL').rstrip('/')
    u=urlsplit(raw)
    if not i or not s or u.scheme!='https' or not u.hostname or u.username or u.password or u.path or u.query or u.fragment:
        raise Failure('Google requires a client ID, secret and HTTPS public origin',503)
    vault()
    return i,s,raw+PREFIX+'/callback'

def google_start(store,t,actor,services):
    i,_,uri=_google_config()
    if not isinstance(services,list) or not services or len(services)>3 or any(not isinstance(x,str) or x not in SCOPES for x in services):
        raise Failure('Choose Gmail, Calendar or Drive')
    state=secrets.token_urlsafe(32); verifier=secrets.token_urlsafe(48)
    challenge=_b64(hashlib.sha256(verifier.encode()).digest())
    with store.tx(True) as c:
        c.execute('DELETE FROM connector_states WHERE expires<? OR tenant=?',(utc(),t))
        c.execute('DELETE FROM connector_installs WHERE tenant=?',(t,))
        c.execute('INSERT INTO connector_states VALUES(?,?,?,?,?,?)',(_sha(state),t,actor,verifier,utc()+600,json.dumps(sorted(set(services)))))
    scopes=' '.join(SCOPES[x] for x in sorted(set(services)))
    args={'client_id':i,'redirect_uri':uri,'response_type':'code','scope':scopes,'state':state,'access_type':'offline',
          'prompt':'consent','include_granted_scopes':'false','code_challenge':challenge,'code_challenge_method':'S256'}
    return {'authorization_url':AUTH+'?'+urlencode(args)}

def _token(fields):
    return request(TOKEN,'POST',{'Content-Type':'application/x-www-form-urlencoded'},urlencode(fields).encode())

def google_callback(store,t,actor,state,code):
    i,s,uri=_google_config()
    if not state or not code or len(state)>256 or len(code)>2048:raise Failure('Incomplete Google OAuth callback')
    with store.tx(True) as c:
        row=c.execute('SELECT verifier,services FROM connector_states WHERE hash=? AND tenant=? AND actor=? AND expires>=?',(_sha(state),t,actor,utc())).fetchone()
        if not row:raise Failure('Google OAuth state expired, mismatched or already used',403)
        c.execute('DELETE FROM connector_states WHERE hash=?',(_sha(state),))
        c.execute('INSERT INTO connector_installs VALUES (?,?) ON CONFLICT(tenant) DO UPDATE SET state_hash=excluded.state_hash',(t,_sha(state)))
    d=_token({'client_id':i,'client_secret':s,'redirect_uri':uri,'code':code,'code_verifier':row['verifier'],'grant_type':'authorization_code'})
    if not isinstance(d,dict):raise Failure('Unexpected Google token response',502)
    refresh=d.get('refresh_token')
    if not isinstance(refresh,str) or not refresh or len(refresh)>16384:
        raise Failure('Google returned no refresh credential; reconnect with offline consent',409)
    scope=d.get('scope','')
    granted=sorted(f for f in json.loads(row['services']) if isinstance(scope,str) and SCOPES[f] in scope.split())
    if not granted:raise Failure('No supported read-only Google scopes were granted',409)
    with store.tx(True) as c:
        pending=c.execute('DELETE FROM connector_installs WHERE tenant=? AND state_hash=? AND NOT EXISTS(SELECT 1 FROM locked_tenants WHERE tenant=?)',(t,_sha(state),t)).rowcount
        if not pending:raise Failure('Google connection was cancelled or replaced. Reconnect from the owner portal.',409)
        c.execute('INSERT INTO connector_google VALUES(?,?,?) ON CONFLICT(tenant) DO UPDATE SET sealed=excluded.sealed,scopes=excluded.scopes',(t,seal(t,refresh),json.dumps(granted)))
        store.log(c,t,'connector.google.connected','google')
    return {'connected':True,'services':granted}

def google_disconnect(store,t):
    with store.tx(True) as c:
        c.execute('DELETE FROM connector_google WHERE tenant=?',(t,))
        c.execute('DELETE FROM connector_states WHERE tenant=?',(t,))
        c.execute('DELETE FROM connector_installs WHERE tenant=?',(t,))
        store.log(c,t,'connector.google.disconnected','google')
    return {'connected':False}

def google_read(store,t,service,message_id=''):
    i,s,_=_google_config()
    with store.tx() as c:
        row=c.execute('SELECT sealed,scopes FROM connector_google WHERE tenant=?',(t,)).fetchone()
    if not row or service not in json.loads(row['scopes']):raise Failure('Connect Google and authorize this service first',409)
    d=_token({'client_id':i,'client_secret':s,'refresh_token':unseal(t,row['sealed']),'grant_type':'refresh_token'})
    if not isinstance(d,dict):raise Failure('Unexpected Google token response',502)
    a=d.get('access_token')
    if not isinstance(a,str) or not a or len(a)>16384:raise Failure('Google returned no usable access token',502)
    h={'Authorization':'Bearer '+a}
    if service=='gmail':
        base='https://gmail.googleapis.com/gmail/v1/users/me/messages'
        if message_id:
            if not message_id.isascii() or not all(x.isalnum() or x in '-_' for x in message_id) or len(message_id)>120:raise Failure('Invalid message ID')
            return request(base+'/'+quote(message_id,safe='')+'?'+urlencode([('format','metadata'),('metadataHeaders','Subject'),('metadataHeaders','From'),('metadataHeaders','Date'),('fields','id,threadId,payload(headers),snippet')]),headers=h)
        return request(base+'?maxResults=20&fields=messages(id,threadId),nextPageToken',headers=h)
    if service=='calendar':
        from datetime import datetime, timezone
        start=datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00','Z')
        q={'maxResults':20,'singleEvents':'true','timeMin':start,'orderBy':'startTime','fields':'items(id,summary,start,end,status),nextPageToken'}
        return request('https://www.googleapis.com/calendar/v3/calendars/primary/events?'+urlencode(q),headers=h)
    q={'pageSize':20,'q':'trashed = false','fields':'nextPageToken,files(id,name,mimeType,modifiedTime)'}
    return request('https://www.googleapis.com/drive/v3/files?'+urlencode(q),headers=h)

def _erp_config():
    raw=settings('BRANDX_ERP_BASE_URL').rstrip('/')
    secret=settings('BRANDX_ERP_SIGNING_KEY')
    u=urlsplit(raw)
    if u.scheme!='https' or not u.hostname or u.username or u.password or u.query or u.fragment or len(secret)<32:
        raise Failure('Set a trusted HTTPS ERP endpoint and signing key',503)
    return raw,secret

def erp_request(t,path,method='GET',payload=None,idem=''):
    base,key=_erp_config()
    body=json.dumps(payload,separators=(',',':'),ensure_ascii=False).encode() if payload is not None else b''
    when=str(utc()); nonce=secrets.token_hex(16)
    endpoint=base+path
    normalized=urlsplit(endpoint).path
    text='\n'.join((t,when,nonce,method,normalized,hashlib.sha256(body).hexdigest(),idem))
    sig=hmac.new(key.encode(),text.encode(),hashlib.sha256).hexdigest()
    h={'X-Brandx-Tenant':t,'X-Brandx-Time':when,'X-Brandx-Nonce':nonce,'X-Brandx-Signature':sig}
    if idem:h['Idempotency-Key']=idem
    if payload is not None:h['Content-Type']='application/json'
    return request(endpoint,method,h,body if payload is not None else None)

def erp_draft(store,t,lead_id):
    with store.tx(True) as c:
        lead=c.execute('SELECT id,summary,status FROM leads WHERE tenant=? AND id=?',(t,lead_id)).fetchone()
        if not lead:raise Failure('Lead not found',404)
        payload={'lead_id':lead['id'],'summary':lead['summary'],'status':lead['status']}
        raw=json.dumps(payload,sort_keys=True,separators=(',',':'),ensure_ascii=False)
        fp=_sha(raw); i=secrets.token_hex(16)
        c.execute('INSERT INTO connector_erp_actions VALUES(?,?,?,?,?,NULL)',(i,t,raw,fp,'draft'))
        store.log(c,t,'connector.erp.drafted',i)
    return {'id':i,'digest':fp,'payload':payload,'state':'draft'}

def erp_change(store,t,i,fp,action):
    _erp_config()
    with store.tx(True) as c:
        row=c.execute('SELECT * FROM connector_erp_actions WHERE tenant=? AND id=?',(t,i)).fetchone()
        need,target=('draft','approved') if action=='approve' else ('approved','submitting')
        if not row or not same(row['digest'],fp) or row['state']!=need:
            raise Failure('ERP action does not match the approved payload or is not in the required state',409)
        raw=row['payload']
        c.execute('UPDATE connector_erp_actions SET state=? WHERE tenant=? AND id=?',(target,t,i))
        store.log(c,t,'connector.erp.'+target,i)
    if action=='approve':return {'id':i,'state':target}
    try:
        result=erp_request(t,'/brandx/v1/leads','POST',json.loads(raw),i)
        provider_id=result.get('id')
        if not isinstance(provider_id,str) or not provider_id or len(provider_id)>256:raise Failure('ERP did not confirm a submission ID',502)
        target='submitted'
    except Exception:
        target='needs_review'; provider_id=None
    with store.tx(True) as c:
        c.execute('UPDATE connector_erp_actions SET state=?,provider_id=? WHERE tenant=? AND id=? AND state=?',(target,provider_id,t,i,'submitting'))
        store.log(c,t,'connector.erp.'+target,i)
    return {'id':i,'state':target,'provider_id':provider_id}

def _actor(handler):
    try:return _sha(handler.proxy_email())
    except Failure:return _sha(handler.headers.get('Authorization',''))

def route(handler,store,method,path):
    if path!=PREFIX and not path.startswith(PREFIX+'/'):return False
    # Owner authorization binds all private work to one tenant. The app enforces POST origin.
    t=handler.auth(True)['tenant']; actor=_actor(handler)
    q=parse_qs(urlsplit(handler.path).query,max_num_fields=20)
    tail=path[len(PREFIX):]
    if method=='GET' and tail in ('','/erp') and not q.get('resource'):
        with store.tx() as c:
            row=c.execute('SELECT scopes FROM connector_google WHERE tenant=?',(t,)).fetchone()
            ops=[dict(x) for x in c.execute('SELECT id,digest,state,provider_id FROM connector_erp_actions WHERE tenant=? ORDER BY rowid DESC LIMIT 25',(t,))]
        handler.reply(data={'google':{'connected':bool(row),'services':json.loads(row['scopes']) if row else []},
                            'erp':{'configured':bool(settings('BRANDX_ERP_BASE_URL') and settings('BRANDX_ERP_SIGNING_KEY')),'actions':ops}})
    elif method=='POST' and tail=='/google/start':
        d=handler.json_body(handler.body()); handler.reply(data=google_start(store,t,actor,d.get('services',list(SCOPES))))
    elif method=='GET' and tail=='/callback':
        if q.get('error') or len(q.get('state',[]))!=1 or len(q.get('code',[]))!=1:
            raise Failure('Google authorization was not completed. Return to the portal to reconnect.')
        d=google_callback(store,t,actor,q['state'][0],q['code'][0])
        handler.reply(data=d)
    elif method=='POST' and tail=='/google/disconnect':
        handler.reply(data=google_disconnect(store,t))
    elif method=='GET' and tail[1:] in SCOPES:
        handler.reply(data=google_read(store,t,tail[1:],q.get('id',[''])[0]))
    elif method=='GET' and tail=='/erp':
        resource=q.get('resource',[''])[0]
        if resource not in ERP_READ:raise Failure('Unknown ERP resource')
        handler.reply(data=erp_request(t,'/brandx/v1/'+resource))
    elif method=='GET' and tail.startswith('/erp/actions/'):
        i=tail.removeprefix('/erp/actions/')
        with store.tx() as c:
            obj=c.execute('SELECT id,digest,state,payload,provider_id FROM connector_erp_actions WHERE tenant=? AND id=?',(t,i)).fetchone()
        if not obj:raise Failure('ERP action not found',404)
        handler.reply(data={**dict(obj),'payload':json.loads(obj['payload'])})
    elif method=='POST' and tail=='/erp/draft':
        d=handler.json_body(handler.body())
        handler.reply(201,erp_draft(store,t,value(d,'lead_id',80)))
    elif method=='POST' and tail in ('/erp/approve','/erp/execute'):
        d=handler.json_body(handler.body())
        if d.get('confirmed') is not True:raise Failure('Explicit owner confirmation is required',409)
        handler.reply(data=erp_change(store,t,value(d,'id',80),value(d,'digest',64),tail.rsplit('/',1)[1]))
    else:raise Failure('Unknown connector endpoint',404)
    return True
