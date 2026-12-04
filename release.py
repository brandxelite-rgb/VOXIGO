import argparse, os, re, sqlite3, tempfile, secrets
from pathlib import Path
from urllib.parse import urlsplit
from core import Failure, value, utc
from tasks import CompanySaaS

STATES={'submitted':10,'sent':20,'failed':25,'delivered':30,'read':40}
EMAIL=re.compile(r'[^@\s]+@[^@\s]+\.[^@\s]+')
def addr(s):return s.strip().casefold()
def settings(k):
    file=os.environ.get(k+'_FILE')
    return Path(file).read_text(encoding='utf8').strip() if file else os.environ.get(k,'')
def production():return settings('BRANDX_RELEASE_MODE')=='1'
def origin():
    return settings('PUBLIC_BASE_URL').rstrip('/')
def preflight():
    bad=[]
    raw=origin()
    try:
        u=urlsplit(raw)
        if u.scheme!='https' or not u.hostname or u.hostname in {'localhost','127.0.0.1'} or u.username or u.password or u.path or u.query or u.fragment:
            bad.append('PUBLIC_BASE_URL must be an exact non-local HTTPS origin')
    except ValueError:
        bad.append('PUBLIC_BASE_URL invalid')
    if len(settings('BRANDX_PROXY_SECRET'))<40:bad.append('BRANDX_PROXY_SECRET must be at least 40 characters')
    if not EMAIL.fullmatch(addr(settings('BRANDX_PLATFORM_EMAIL'))):bad.append('BRANDX_PLATFORM_EMAIL must be a verified IdP email')
    if settings('BRANDX_BOOTSTRAP_TOKEN'):bad.append('Do not configure BRANDX_BOOTSTRAP_TOKEN on a release server')
    if settings('BRANDX_SUPER_ADMIN_TOKEN'):bad.append('Do not configure a platform bearer token on a release server')
    if settings('BRANDX_DISABLE_REFERRALS')!='1':bad.append('Disable public referrals until verified-email onboarding is connected')
    if any(settings(name)=='1' for name in ('BRANDX_ENABLE_LIVE_SEND','STRIPE_LIVE_ENABLED','RAZORPAY_LIVE_ENABLED')):
        if not re.fullmatch(r'[A-Za-z0-9_.-]{6,100}',settings('BRANDX_RELEASE_ID')):
            bad.append('A unique BRANDX_RELEASE_ID is required for live sales features')
    if settings('BRANDX_ENABLE_LIVE_SEND')=='1':
        from sales_gate import evidence_errors
        if not settings('META_GRAPH_TOKEN'):bad.append('Meta Graph token is required for live sends')
        bad.extend(evidence_errors(settings('BRANDX_SALES_EVIDENCE_FILE')))
    if settings('META_GRAPH_TOKEN') and (not settings('META_APP_SECRET') or not settings('META_VERIFY_TOKEN') or not re.fullmatch(r'v[1-9][0-9]{0,2}\.[0-9]{1,2}',settings('META_GRAPH_VERSION'))):
        bad.append('Configure Meta App Secret, verification token and Graph version before enabling sends')
    return bad

class ReleaseSaaS(CompanySaaS):
    def __init__(self,path):
        super().__init__(path)
        with self.tx() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS principals(email TEXT PRIMARY KEY, tenant TEXT REFERENCES tenants(id), level TEXT, agent TEXT REFERENCES agents(id), name TEXT, disabled INT DEFAULT 0);
            CREATE TABLE IF NOT EXISTS receipt_events(number_id TEXT, provider_id TEXT, state TEXT, received INT,
                PRIMARY KEY(number_id,provider_id,state));
            CREATE TABLE IF NOT EXISTS delivery_summary(tenant TEXT REFERENCES tenants(id), quote TEXT PRIMARY KEY REFERENCES quotes(id),
                state TEXT, received INT);
            CREATE TABLE IF NOT EXISTS messaging_consent(tenant TEXT REFERENCES tenants(id), agent TEXT REFERENCES agents(id), sender TEXT, allowed INT,
                at INT, PRIMARY KEY(tenant,agent,sender));
            """)
    def bootstrap_verified(self,t,name,email):
        from core import ROLES, uid, digest
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,49}',t):raise Failure('Invalid workspace slug')
        with self.tx(True) as c:
            c.execute('INSERT INTO tenants VALUES(?,?)',(t,name))
            c.execute('INSERT INTO members VALUES(?,?,?)',(t,digest(secrets.token_urlsafe(42)),'owner'))
            c.execute('INSERT INTO principals VALUES(?,?,?,NULL,?,0)',(email,t,'owner',name))
            from features.entitlements import enabled as plan_limits_enabled
            default_active=int(not plan_limits_enabled())
            for role,(label,audience) in ROLES.items():
                c.execute('INSERT INTO agents VALUES(?,?,?,?,?,?,?,?,?,?)',(uid(),t,label,role,audience,'neutral','🤖',None,None,default_active))
            self.log(c,t,'workspace.created',t)
    def bind_principal(self,t,d,staff_admin=False):
        email=addr(value(d,'email',254)); level=value(d,'level',12); name=value(d,'name',80); aid=value(d,'agent',40) or None
        if not EMAIL.fullmatch(email) or level not in {'owner','staff'} or not name:raise Failure('Enter a valid principal email, name, and role')
        if (level=='owner' and aid is not None) or (level=='staff' and not aid):raise Failure('Staff require an agent; owners do not')
        with self.tx(True) as c:
            if aid:self._scope(c,t,aid)
            if not c.execute('SELECT 1 FROM tenants WHERE id=?',(t,)).fetchone():raise Failure('Workspace not found',404)
            old=c.execute('SELECT tenant,level FROM principals WHERE email=?',(email,)).fetchone()
            if old and old['tenant']!=t:raise Failure('This email is already mapped to another workspace',409)
            if (staff_admin and old and old['level']=='owner') or (staff_admin and level!='staff'):
                raise Failure('Company owner identity cannot be changed here',409)
            c.execute('INSERT INTO principals VALUES(?,?,?,?,?,0) ON CONFLICT(email) DO UPDATE SET level=excluded.level,agent=excluded.agent,name=excluded.name,disabled=0',(email,t,level,aid,name))
            self.log(c,t,'identity.bound',level)
        return {'email':email,'level':level}
    def principal(self,email):
        with self.tx() as c:
            return c.execute("""SELECT p.tenant,p.level,p.agent,p.name FROM principals p WHERE email=? AND disabled=0
              AND NOT EXISTS(SELECT 1 FROM locked_tenants WHERE tenant=p.tenant)""",(addr(email),)).fetchone()
    def principal_list(self,t):
        with self.tx() as c:
            return [dict(r) for r in c.execute('SELECT email,name,agent,level,disabled FROM principals WHERE tenant=? ORDER BY name LIMIT 250',(t,))]
    def revoke_principal(self,t,email):
        with self.tx(True) as c:
            if not c.execute("UPDATE principals SET disabled=1 WHERE tenant=? AND email=? AND level='staff'",(t,addr(email))).rowcount:raise Failure('Staff principal not found',404)
            self.log(c,t,'identity.revoked','staff')
    def intake_consent(self,a,sender,body,timestamp):
        msg=body.strip().casefold()
        if msg in {'stop','unsubscribe','cancel','opt out'}:allowed=0
        elif msg=='i agree to whatsapp quotes':allowed=1
        else:return
        with self.tx(True) as c:
            c.execute("""INSERT INTO messaging_consent VALUES(?,?,?,?,?)
                ON CONFLICT(tenant,agent,sender) DO UPDATE SET allowed=excluded.allowed,at=excluded.at
                WHERE excluded.at>messaging_consent.at OR (excluded.at=messaging_consent.at AND excluded.allowed=0)""",
                (a['tenant'],a['id'],sender,allowed,timestamp))
            self.log(c,a['tenant'],'consent.confirmed' if allowed else 'consent.revoked',a['id'])
    def queue_quote(self,t,qid,proof):
        # Production consent is checked again immediately before the provider call.
        if production():
            with self.tx() as c:
                ok=c.execute("""SELECT 1 FROM quotes q JOIN leads l ON q.lead=l.id AND l.tenant=q.tenant
                    JOIN messaging_consent m ON m.tenant=q.tenant AND m.agent=l.agent AND m.sender=l.contact
                    WHERE q.tenant=? AND q.id=? AND m.allowed=1""",(t,qid)).fetchone()
            if not ok:raise Failure('The customer has not explicitly opted in to WhatsApp quotes for this agent',409)
        return super().queue_quote(t,qid,proof)
    def claim(self):
        j=super().claim()
        if j and production():
            with self.tx() as c:
                ok=c.execute('SELECT 1 FROM messaging_consent WHERE tenant=? AND agent=? AND sender=? AND allowed=1',(j['tenant'],j['agent'],j['recipient'])).fetchone()
            if not ok:self.finish(j,'needs_review');return None
        return j
    def receipt(self,number_id,provider_id,state):
        if state not in STATES or not provider_id or len(provider_id)>250:return
        with self.tx(True) as c:
            c.execute('INSERT OR IGNORE INTO receipt_events VALUES(?,?,?,?)',(number_id,provider_id,state,utc()))
            j=c.execute('SELECT * FROM outbox WHERE number_id=? AND external_id=?',(number_id,provider_id)).fetchone()
            if j:self._merge_receipts(c,j,provider_id)
    def finish(self,j,state,external=None):
        with self.tx(True) as c:
            self._state(c,j,state,external)
            if external:self._merge_receipts(c,j,external)
    def _merge_receipts(self,c,j,provider_id):
        state,received='submitted',utc()
        for r in c.execute('SELECT state,received FROM receipt_events WHERE number_id=? AND provider_id=?',(j['number_id'],provider_id)):
            if STATES[r['state']]>STATES[state]:state,received=r['state'],r['received']
        c.execute('INSERT INTO delivery_summary VALUES(?,?,?,?) ON CONFLICT(quote) DO UPDATE SET state=excluded.state,received=excluded.received',(j['tenant'],j['quote'],state,received))
    def snapshot(self,t):
        out=super().snapshot(t)
        with self.tx() as c:
            status={r['quote']:r['state'] for r in c.execute('SELECT quote,state FROM delivery_summary WHERE tenant=?',(t,))}
        for quote in out['quotes']:quote['delivery']=status.get(quote['id'])
        return out

def backup_sqlite(source,dest):
    source=Path(source).resolve(); dest=Path(dest).resolve()
    if not source.is_file() or source==dest or dest.exists():raise ValueError('Use an existing source database and a new backup filename')
    dest.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.brandx-backup-',dir=dest.parent)
    os.close(fd)
    src=out=None
    try:
        src=sqlite3.connect(source.as_uri()+'?mode=ro',uri=True);out=sqlite3.connect(tmp)
        src.backup(out,pages=128,sleep=.1)
        if out.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('Backup integrity check failed')
        out.close();out=None
        with open(tmp,'rb') as f:os.fsync(f.fileno())
        # Atomic placement without overwriting an existing backup.
        os.link(tmp,dest)
    finally:
        if src:src.close()
        if out:out.close()
        os.unlink(tmp)

def main():
    p=argparse.ArgumentParser()
    sub=p.add_subparsers(dest='cmd',required=True)
    b=sub.add_parser('backup');b.add_argument('database');b.add_argument('destination')
    l=sub.add_parser('bind');l.add_argument('database');l.add_argument('tenant');l.add_argument('email');l.add_argument('name');l.add_argument('--role',choices=('owner','staff'),default='owner');l.add_argument('--agent')
    sub.add_parser('check')
    a=p.parse_args()
    if a.cmd=='backup':
        backup_sqlite(a.database,a.destination);print('Backup created and integrity checked.')
    elif a.cmd=='bind':
        ReleaseSaaS(a.database).bind_principal(a.tenant,{'email':a.email,'name':a.name,'level':a.role,'agent':a.agent or ''})
        print('Verified identity mapped to workspace.')
    else:
        bad=preflight()
        if bad:
            for line in bad:print('BLOCKED:',line)
            raise SystemExit(1)
        print('Configuration checks passed. Live provider and release checks are still required.')
if __name__=='__main__':main()

