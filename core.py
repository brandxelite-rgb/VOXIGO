import sqlite3, json, time, uuid, hashlib, hmac, re
from contextlib import contextmanager

ROLES = {
 'reception': ('Receptionist','public'),
 'sales': ('Sales','public'),
 'support': ('Support','public'),
 'operations': ('Operations','staff'),
 'finance': ('Finance','staff'),
 'marketing': ('Marketing','staff'),
 'creative': ('Creative','staff'),
 'people': ('People & Admin','staff'),
 'coordinator': ('Company Coordinator','owner'),
}
VOICES = {'neutral','warm','bright'}
AVATARS = {'🌐','🎧','💼','🛠️','🧾','🎨','📋','⭐','🤖'}
MODES = {'public':0,'staff':1,'owner':2}
def digest(x): return hashlib.sha256(x.encode()).hexdigest()
def same(a,b): return hmac.compare_digest(str(a).encode(),str(b).encode())
def uid(): return uuid.uuid4().hex
def value(d,k,n,default=''):
    v=d.get(k,default)
    if not isinstance(v,str) or len(v)>n: raise ValueError('Invalid '+k)
    return v.strip()
def utc(): return int(time.time())
class Failure(Exception):
    def __init__(self, message, status=400): super().__init__(message); self.status=status

class Store:
    def __init__(self, path):
        self.path=path
        with self.tx() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS tenants(id TEXT PRIMARY KEY, name TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS members(tenant TEXT REFERENCES tenants(id), token TEXT PRIMARY KEY, level TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS verified_channels(channel TEXT, address TEXT, tenant TEXT REFERENCES tenants(id), PRIMARY KEY(channel,address));
            CREATE TABLE IF NOT EXISTS agents(id TEXT PRIMARY KEY, tenant TEXT REFERENCES tenants(id), name TEXT NOT NULL, role TEXT NOT NULL,
              audience TEXT NOT NULL, voice TEXT NOT NULL, avatar TEXT NOT NULL, whatsapp_id TEXT UNIQUE, phone TEXT UNIQUE, enabled INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS events(tenant TEXT REFERENCES tenants(id), agent TEXT REFERENCES agents(id), source TEXT, external_id TEXT,
              sender TEXT, body TEXT, created INTEGER, PRIMARY KEY(source,agent,external_id));
            CREATE TABLE IF NOT EXISTS contacts(tenant TEXT REFERENCES tenants(id), contact TEXT, level TEXT, PRIMARY KEY(tenant,contact));
            CREATE TABLE IF NOT EXISTS leads(id TEXT PRIMARY KEY, tenant TEXT REFERENCES tenants(id), agent TEXT REFERENCES agents(id), channel TEXT,
              contact TEXT, summary TEXT, status TEXT, created INTEGER);
            CREATE TABLE IF NOT EXISTS quotes(id TEXT PRIMARY KEY, tenant TEXT REFERENCES tenants(id), lead TEXT REFERENCES leads(id), amount INTEGER,
              currency TEXT, body TEXT, version INTEGER, hash TEXT, status TEXT);
            CREATE TABLE IF NOT EXISTS skills(id TEXT PRIMARY KEY, tenant TEXT REFERENCES tenants(id), agent TEXT REFERENCES agents(id),
              title TEXT, instruction TEXT, example TEXT, status TEXT, created INTEGER);
            CREATE TABLE IF NOT EXISTS workspace_files(tenant TEXT REFERENCES tenants(id), agent TEXT REFERENCES agents(id),
              filename TEXT, content TEXT, updated INTEGER, PRIMARY KEY(tenant,agent,filename));
            CREATE TABLE IF NOT EXISTS outbox(id TEXT PRIMARY KEY, tenant TEXT REFERENCES tenants(id), quote TEXT UNIQUE REFERENCES quotes(id), 
              number_id TEXT, recipient TEXT, message TEXT, state TEXT, external_id TEXT, created INTEGER);
            CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY AUTOINCREMENT, tenant TEXT REFERENCES tenants(id), action TEXT, ref TEXT, created INTEGER);
            """)
        with self.tx() as c: c.execute('PRAGMA journal_mode=WAL')
    @contextmanager
    def tx(self, write=False):
        c=sqlite3.connect(self.path,timeout=8)
        c.row_factory=sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON')
        try:
            if write: c.execute('BEGIN IMMEDIATE')
            yield c
            c.commit()
        except:
            c.rollback()
            raise
        finally: c.close()
    def log(self,c,t,action,ref):
        c.execute('INSERT INTO audit(tenant,action,ref,created) VALUES(?,?,?,?)',(t,action,ref,utc()))
    def bootstrap(self, tenant, name, token):
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,49}',tenant) or len(token)<24: raise ValueError('Invalid tenant ID or token (minimum 24 chars)')
        with self.tx(True) as c:
            c.execute('INSERT INTO tenants VALUES(?,?)',(tenant,name))
            c.execute('INSERT INTO members VALUES(?,?,?)',(tenant,digest(token),'owner'))
            from features.entitlements import enabled as plan_limits_enabled
            default_active=int(not plan_limits_enabled())
            for role,(label,audience) in ROLES.items():
                c.execute('INSERT INTO agents VALUES(?,?,?,?,?,?,?,?,?,?)',(uid(),tenant,label,role,audience,'neutral','🤖',None,None,default_active))
            self.log(c,tenant,'workspace.created',tenant)
    def identity(self, token):
        with self.tx() as c: return c.execute('SELECT tenant,level FROM members WHERE token=?',(digest(token),)).fetchone()
    def invite(self,t,token,level):
        if level not in {'staff','owner'} or len(token)<24: raise Failure('Invalid access token or role')
        with self.tx(True) as c:
            c.execute('INSERT INTO members VALUES(?,?,?)',(t,digest(token),level))
            self.log(c,t,'member.added',level)
    def contact(self,t,d):
        number=value(d,'contact',20); level=value(d,'level',10)
        if not re.fullmatch(r'\+?[1-9]\d{6,14}',number) or level not in ('owner','staff'): raise Failure('Invalid contact or level')
        with self.tx(True) as c:
            c.execute('INSERT INTO contacts VALUES(?,?,?) ON CONFLICT(tenant,contact) DO UPDATE SET level=excluded.level',(t,number.lstrip('+'),level))
            self.log(c,t,'contact.authorized',level)
    def allow_channel(self,t,channel,address):
        patterns={'whatsapp':r'\d{5,25}','phone':r'\+[1-9]\d{6,14}'}
        if channel not in patterns or not re.fullmatch(patterns[channel],address): raise Failure('Invalid channel or address')
        with self.tx(True) as c:
            c.execute('INSERT INTO verified_channels VALUES(?,?,?)',(channel,address,t))
            self.log(c,t,'channel.allowed',channel)
    def save_agent(self,t,d,aid=None):
        name=value(d,'name',70); role=value(d,'role',30); voice=value(d,'voice',20,'neutral')
        avatar=value(d,'avatar',16,'🤖'); wa=value(d,'whatsapp_id',32) or None; phone=value(d,'phone',20) or None
        if not name or role not in ROLES or voice not in VOICES or avatar not in AVATARS: raise Failure('Choose a valid name, role, voice and avatar')
        audience=value(d,'audience',10,ROLES[role][1])
        if audience not in MODES or MODES[audience]<MODES[ROLES[role][1]]: raise Failure('This role requires stricter access')
        if wa and not re.fullmatch(r'\d{5,25}',wa): raise Failure('Invalid WhatsApp phone-number ID')
        if phone and not re.fullmatch(r'\+[1-9]\d{6,14}',phone): raise Failure('Use an international phone number such as +1…')
        enabled=d.get('enabled',True)
        if not isinstance(enabled,bool): raise Failure('enabled must be boolean')
        fields=(name,role,audience,voice,avatar,wa,phone,int(enabled))
        with self.tx(True) as c:
            from features.entitlements import limit_agent_change
            limit_agent_change(c,t,aid,fields)
            for channel,address in [('whatsapp',wa),('phone',phone)]:
                if address and not c.execute('SELECT 1 FROM verified_channels WHERE channel=? AND address=? AND tenant=?',(channel,address,t)).fetchone():
                    raise Failure('The platform operator must verify and authorize this channel for this workspace',403)
            if aid:
                n=c.execute('UPDATE agents SET name=?,role=?,audience=?,voice=?,avatar=?,whatsapp_id=?,phone=?,enabled=? WHERE id=? AND tenant=?',fields+(aid,t)).rowcount
                if not n: raise Failure('Agent not found',404)
            else:
                aid=uid()
                c.execute('INSERT INTO agents VALUES(?,?,?,?,?,?,?,?,?,?)',(aid,t)+fields)
            self._agent_saved(c,t,aid,enabled)
            self.log(c,t,'agent.saved',aid)
            return aid
    def _agent_saved(self,c,t,aid,enabled):
        pass
    def _inbound_workspace_active(self,c,t):
        return True
    def agent(self,channel,address):
        column={'whatsapp':'whatsapp_id','phone':'phone'}[channel]
        with self.tx() as c:
            row=c.execute(f'SELECT * FROM agents WHERE {column}=? AND enabled=1',(address,)).fetchone()
            return dict(row) if row else None
    def inbound(self,a,channel,eid,sender,body,event_time=None):
        if not eid or not sender or channel not in ('phone','whatsapp','demo'): return {'accepted':False}
        with self.tx(True) as c:
            t=a['tenant']
            if not self._inbound_workspace_active(c,t):return {'accepted':False}
            # A route found before this write can have been unbound, disabled, or
            # assigned stricter audience rules by a concurrent owner operation.
            current=c.execute('SELECT * FROM agents WHERE tenant=? AND id=? AND enabled=1',(t,a['id'])).fetchone()
            if current is None:return {'accepted':False}
            if channel!='demo':
                binding={'whatsapp':'whatsapp_id','phone':'phone'}[channel]
                if not current[binding] or a.get(binding)!=current[binding]:return {'accepted':False}
            a=dict(current)
            audience='public' if channel=='demo' else a['audience']
            contact=c.execute('SELECT level FROM contacts WHERE tenant=? AND contact=?',(t,sender.lstrip('+'))).fetchone()
            if MODES[audience]>MODES[contact['level'] if contact else 'public']:
                return {'accepted':False}
            if not c.execute('INSERT OR IGNORE INTO events VALUES(?,?,?,?,?,?,?)',(t,a['id'],channel,eid,sender,body,event_time if event_time is not None else utc())).rowcount:
                return {'accepted':True,'duplicate':True}
            lead=None
            if a['role'] in ('reception','sales','support') and body.strip() and body.strip().lower() not in {'stop','unsubscribe','cancel','opt out','i agree to whatsapp quotes'}:
                lead=uid()
                c.execute('INSERT INTO leads VALUES(?,?,?,?,?,?,?,?)',(lead,t,a['id'],channel,sender,body,'new',utc()))
                self.log(c,t,'lead.created',lead)
            self.log(c,t,'inbound.received',a['id'])
            return {'accepted':True,'lead':lead,'agent':a['name']}
    def snapshot(self,t):
        with self.tx() as c:
            name=c.execute('SELECT name FROM tenants WHERE id=?',(t,)).fetchone()['name']
            return {'name':name, **{table:[dict(row) for row in c.execute(f'SELECT * FROM {table} WHERE tenant=? ORDER BY {order} LIMIT 250',(t,))] for table,order in [('agents','name'),('leads','created DESC'),('quotes','rowid DESC'),('audit','seq DESC')]}}
    def demo(self,t,aid,d):
        with self.tx() as c:
            row=c.execute('SELECT * FROM agents WHERE id=? AND tenant=? AND enabled=1',(aid,t)).fetchone()
        if not row: raise Failure('Agent not found',404)
        a=dict(row)
        # Demo identities are synthetic and cannot be used to contact real numbers.
        return self.inbound(a,'demo',uid(),'demo-customer',value(d,'message',1500))
    def handoff(self,t,lead,aid):
        with self.tx(True) as c:
            if not c.execute('SELECT 1 FROM agents WHERE tenant=? AND id=? AND enabled=1',(t,aid)).fetchone(): raise Failure('Agent not found',404)
            if not c.execute('UPDATE leads SET agent=?,status=? WHERE tenant=? AND id=?',(aid,'assigned',t,lead)).rowcount: raise Failure('Lead not found',404)
            self.log(c,t,'lead.assigned',lead)
    def quote(self,t,d):
        lead=value(d,'lead',40); body=value(d,'body',2000); currency=value(d,'currency',3,'AED'); qid=value(d,'id',40) or uid()
        amount=d.get('amount')
        if type(amount) is not int or not 0<=amount<=10**11 or not body or currency not in {'AED','USD','INR'}: raise Failure('Invalid currency, amount, or quote text')
        with self.tx(True) as c:
            if not c.execute('SELECT 1 FROM leads WHERE id=? AND tenant=?',(lead,t)).fetchone(): raise Failure('Lead not found',404)
            old=c.execute('SELECT version,status FROM quotes WHERE id=? AND tenant=?',(qid,t)).fetchone()
            if d.get('id') and not old: raise Failure('Quote not found',404)
            if old and old['status'] in {'queued','submitted','needs_review'}: raise Failure('Cannot revise while delivery is pending or already submitted',409)
            v=(old['version'] if old else 0)+1
            sig=digest(json.dumps([qid,lead,amount,currency,body,v],ensure_ascii=False))
            c.execute('INSERT INTO quotes VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET lead=excluded.lead,amount=excluded.amount,currency=excluded.currency,body=excluded.body,version=excluded.version,hash=excluded.hash,status=excluded.status',(qid,t,lead,amount,currency,body,v,sig,'pending'))
            self.log(c,t,'quote.drafted',qid)
            return {'id':qid,'hash':sig,'version':v}
    def approve(self,t,qid,proof):
        with self.tx(True) as c:
            q=c.execute('SELECT * FROM quotes WHERE tenant=? AND id=?',(t,qid)).fetchone()
            if not q: raise Failure('Quote not found',404)
            if not same(q['hash'],proof): raise Failure('Quote changed; review the current version',409)
            if q['status']=='pending':
                c.execute("UPDATE quotes SET status='approved' WHERE id=? AND tenant=?",(qid,t))
                self.log(c,t,'quote.approved',qid)
            return {'status':q['status'] if q['status']!='pending' else 'approved'}

    def queue_quote(self,t,qid,proof):
        with self.tx(True) as c:
            q=c.execute('SELECT q.*,l.contact,a.whatsapp_id,a.id AS agent,a.role,a.enabled FROM quotes q JOIN leads l ON q.lead=l.id AND l.tenant=q.tenant JOIN agents a ON l.agent=a.id AND a.tenant=q.tenant WHERE q.tenant=? AND q.id=?',(t,qid)).fetchone()
            if not q: raise Failure('Quote not found',404)
            if not same(q['hash'],proof) or q['status']!='approved': raise Failure('Review and approve the current quote first',409)
            if q['role']!='sales' or not q['enabled'] or not q['whatsapp_id'] or not re.fullmatch(r'[1-9]\d{6,14}',q['contact']): raise Failure('Assign this lead to an enabled Sales agent with a registered sender',409)
            last=c.execute("SELECT body FROM events WHERE tenant=? AND agent=? AND source='whatsapp' AND sender=? AND created>? ORDER BY created DESC,rowid DESC LIMIT 1",(t,q['agent'],q['contact'],utc()-23*3600)).fetchone()
            if not last or last['body'].strip().lower() in {'stop','unsubscribe','cancel','opt out'}: raise Failure('The customer must opt in and message this Sales number within the service window',409)
            message=f"Brandx quote v{q['version']}: {q['currency']} {q['amount']//100}.{q['amount']%100:02d}\n{q['body']}"
            oid=uid()
            c.execute('INSERT INTO outbox VALUES(?,?,?,?,?,?,?,?,?)',(oid,t,qid,q['whatsapp_id'],q['contact'],message,'pending',None,utc()))
            c.execute("UPDATE quotes SET status='queued' WHERE tenant=? AND id=?",(t,qid))
            self.log(c,t,'quote.queued',qid)
            return {'status':'queued','id':oid}
    def claim(self):
        with self.tx(True) as c:
            j=c.execute("SELECT o.*,a.id AS agent FROM outbox o LEFT JOIN agents a ON a.whatsapp_id=o.number_id AND a.tenant=o.tenant AND a.enabled=1 AND a.role='sales' WHERE o.state='pending' ORDER BY o.created LIMIT 1").fetchone()
            if not j: return None
            last=c.execute("SELECT body FROM events WHERE tenant=? AND agent=? AND source='whatsapp' AND sender=? AND created>? ORDER BY created DESC,rowid DESC LIMIT 1",(j['tenant'],j['agent'],j['recipient'],utc()-23*3600)).fetchone()
            if not last or last['body'].strip().lower() in {'stop','unsubscribe','cancel','opt out'}:
                self._state(c,j,'needs_review',None)
                return None
            self._state(c,j,'submitting',None)
            return dict(j)
    def finish(self,j,state,external=None):
        with self.tx(True) as c: self._state(c,j,state,external)
    def _state(self,c,j,state,external):
        c.execute('UPDATE outbox SET state=?,external_id=? WHERE tenant=? AND id=?',(state,external,j['tenant'],j['id']))
        if state!='submitting':
            c.execute('UPDATE quotes SET status=? WHERE tenant=? AND id=?',(state,j['tenant'],j['quote']))
        self.log(c,j['tenant'],'outbox.'+state,j['id'])

    def _scope(self,c,t,aid):
        if not c.execute('SELECT 1 FROM agents WHERE tenant=? AND id=?',(t,aid)).fetchone(): raise Failure('Agent not found',404)
    def workspace(self,t,aid):
        with self.tx() as c:
            self._scope(c,t,aid)
            return {
              'files':[dict(x) for x in c.execute('SELECT filename,content FROM workspace_files WHERE tenant=? AND agent=? ORDER BY filename LIMIT 50',(t,aid))],
              'skills':[dict(x) for x in c.execute('SELECT id,title,instruction,example,status FROM skills WHERE tenant=? AND agent=? ORDER BY created DESC LIMIT 50',(t,aid))]
            }
    def save_file(self,t,aid,d):
        filename=value(d,'filename',70); content=value(d,'content',15000)
        if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,65}\.(txt|md)',filename): raise Failure('Use a simple .txt or .md filename')
        with self.tx(True) as c:
            self._scope(c,t,aid)
            n=c.execute('SELECT COUNT(*) FROM workspace_files WHERE tenant=? AND agent=?',(t,aid)).fetchone()[0]
            if n>=50 and not c.execute('SELECT 1 FROM workspace_files WHERE tenant=? AND agent=? AND filename=?',(t,aid,filename)).fetchone(): raise Failure('Workspace file limit reached',409)
            c.execute('INSERT INTO workspace_files VALUES(?,?,?,?,?) ON CONFLICT(tenant,agent,filename) DO UPDATE SET content=excluded.content,updated=excluded.updated',(t,aid,filename,content,utc()))
            self.log(c,t,'workspace.file_saved',aid)
    def add_skill(self,t,aid,d):
        title=value(d,'title',70); instruction=value(d,'instruction',2000); example=value(d,'example',3000)
        if not title or not instruction: raise Failure('Title and skill instructions are required')
        with self.tx(True) as c:
            self._scope(c,t,aid)
            if c.execute('SELECT COUNT(*) FROM skills WHERE tenant=? AND agent=?',(t,aid)).fetchone()[0]>=50: raise Failure('Skill version limit reached',409)
            sid=uid()
            c.execute('INSERT INTO skills VALUES(?,?,?,?,?,?,?,?)',(sid,t,aid,title,instruction,example,'draft',utc()))
            self.log(c,t,'skill.drafted',sid)
            return sid
    def publish_skill(self,t,aid,sid,enabled):
        with self.tx(True) as c:
            self._scope(c,t,aid)
            row=c.execute('SELECT title FROM skills WHERE tenant=? AND agent=? AND id=?',(t,aid,sid)).fetchone()
            if not row: raise Failure('Skill not found',404)
            if enabled:
                c.execute("UPDATE skills SET status='archived' WHERE tenant=? AND agent=? AND title=? AND status='published'",(t,aid,row['title']))
                if c.execute("SELECT COUNT(*) FROM skills WHERE tenant=? AND agent=? AND status='published'",(t,aid)).fetchone()[0]>=8:
                    raise Failure('Archive a published skill before activating another',409)
            c.execute('UPDATE skills SET status=? WHERE tenant=? AND agent=? AND id=?',('published' if enabled else 'archived',t,aid,sid))
            self.log(c,t,'skill.published' if enabled else 'skill.archived',sid)
