import re, secrets, sqlite3
from core import Failure, digest, uid, utc, value
from v2 import SaaS

POINTS=100
REFERRAL_ID=re.compile(r'[A-Za-z0-9_-]{24,64}')
SLUG=re.compile(r'[a-z0-9][a-z0-9-]{1,49}')
EMAIL=re.compile(r'[^@\s]+@[^@\s]+\.[^@\s]+')
class ReferralSaaS(SaaS):
    def __init__(self,path):
        super().__init__(path)
        with self.tx() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS referral_codes(id TEXT PRIMARY KEY, tenant TEXT REFERENCES tenants(id), code TEXT UNIQUE, active INT, created INT);
            CREATE UNIQUE INDEX IF NOT EXISTS referral_single_active ON referral_codes(tenant) WHERE active=1;
            CREATE TABLE IF NOT EXISTS referral_signups(id TEXT PRIMARY KEY, code_id TEXT REFERENCES referral_codes(id), referrer TEXT REFERENCES tenants(id),
              slug TEXT UNIQUE, company TEXT, email TEXT UNIQUE, proof TEXT UNIQUE, state TEXT, created INT, reviewed INT, claimed INT);
            CREATE TABLE IF NOT EXISTS referral_ledger(signup TEXT PRIMARY KEY REFERENCES referral_signups(id), tenant TEXT REFERENCES tenants(id), points INT, created INT);
            CREATE TABLE IF NOT EXISTS referral_limits(bucket TEXT, instant INT);
            CREATE INDEX IF NOT EXISTS referral_limit_lookup ON referral_limits(bucket,instant);
            """)
    def _request_limit(self,scope,identity,limit,window):
        now=utc(); bucket=digest(scope+':'+identity)
        with self.tx(True) as c:
            c.execute('DELETE FROM referral_limits WHERE instant<?',(now-86400,))
            num=c.execute('SELECT COUNT(*) FROM referral_limits WHERE bucket=? AND instant>?',(bucket,now-window)).fetchone()[0]
            if num>=limit:raise Failure('Too many requests. Try again later.',429)
            c.execute('INSERT INTO referral_limits VALUES(?,?)',(bucket,now))
    def generate_code(self,t,rotate=False):
        with self.tx(True) as c:
            if c.execute('SELECT 1 FROM locked_tenants WHERE tenant=?',(t,)).fetchone():raise Failure('Workspace suspended',403)
            current=c.execute('SELECT code FROM referral_codes WHERE tenant=? AND active=1',(t,)).fetchone()
            if current and not rotate:return {'code':current['code']}
            if current:c.execute('UPDATE referral_codes SET active=0 WHERE tenant=? AND active=1',(t,))
            code=secrets.token_urlsafe(24)
            c.execute('INSERT INTO referral_codes VALUES(?,?,?,?,?)',(uid(),t,code,1,utc()))
            self.log(c,t,'referral.rotated' if current else 'referral.enabled',t)
            return {'code':code}
    def referral_dashboard(self,t):
        with self.tx() as c:
            code=c.execute('SELECT code FROM referral_codes WHERE tenant=? AND active=1',(t,)).fetchone()
            groups=c.execute('SELECT state,COUNT(*) AS n FROM referral_signups WHERE referrer=? GROUP BY state',(t,)).fetchall()
            points=c.execute('SELECT COALESCE(SUM(points),0) FROM referral_ledger WHERE tenant=?',(t,)).fetchone()[0]
            return {'code':code['code'] if code else None,'points':points,'counts':{r['state']:r['n'] for r in groups}}
    def signup(self,d,source):
        self._request_limit('signup',source,8,3600)
        code=value(d,'code',64); slug=value(d,'slug',50).lower(); company=value(d,'company',80)
        email=value(d,'email',254).lower()
        if not REFERRAL_ID.fullmatch(code) or not SLUG.fullmatch(slug) or not company or not EMAIL.fullmatch(email):
            raise Failure('Enter a valid invite, workspace slug, company name, and email')
        proof=secrets.token_urlsafe(32); req=uid()
        try:
            with self.tx(True) as c:
                row=c.execute("""SELECT id, tenant FROM referral_codes r WHERE code=? AND active=1
                    AND NOT EXISTS(SELECT 1 FROM locked_tenants WHERE tenant=r.tenant)""",(code,)).fetchone()
                if not row:raise Failure('This invitation is not active',404)
                if c.execute('SELECT 1 FROM tenants WHERE id=?',(slug,)).fetchone():raise Failure('That workspace slug is already in use',409)
                c.execute("""INSERT INTO referral_signups(id,code_id,referrer,slug,company,email,proof,state,created)
                    VALUES(?,?,?,?,?,?,?,?,?)""",(req,row['id'],row['tenant'],slug,company,email,digest(proof),'pending',utc()))
                self.log(c,row['tenant'],'referral.requested',req)
        except sqlite3.IntegrityError:raise Failure('A signup with these details is already under review or registered',409)
        return {'claim_token':proof,'state':'pending'}
    def list_referrals(self):
        with self.tx() as c:
            return [dict(x) for x in c.execute("""SELECT s.id,s.referrer,s.slug,s.company,s.email,s.state,
                s.created,s.reviewed,(s.claimed IS NOT NULL) AS claimed
                FROM referral_signups s ORDER BY (state='pending') DESC,created DESC LIMIT 300""")]
    def review_referral(self,id,approve):
        with self.tx(True) as c:
            row=c.execute('SELECT * FROM referral_signups WHERE id=?',(id,)).fetchone()
            if not row:raise Failure('Referral request not found',404)
            wanted='approved' if approve else 'rejected'
            if row['state']==wanted:return {'state':wanted}
            if row['state']!='pending':raise Failure('This referral has already been reviewed',409)
            if approve:
                if c.execute('SELECT 1 FROM locked_tenants WHERE tenant=?',(row['referrer'],)).fetchone():raise Failure('Referrer workspace is suspended',409)
                if c.execute('SELECT 1 FROM tenants WHERE id=?',(row['slug'],)).fetchone():raise Failure('Workspace slug was taken. Reject this request.',409)
            c.execute('UPDATE referral_signups SET state=?,reviewed=? WHERE id=?',(wanted,utc(),id))
            self.log(c,row['referrer'],'referral.'+wanted,id)
            return {'state':wanted}
    def claim_referral(self,proof,source,claim=False):
        self._request_limit('claim',source,40,600)
        if not REFERRAL_ID.fullmatch(proof):raise Failure('Invalid claim token',404)
        with self.tx(claim) as c:
            r=c.execute('SELECT * FROM referral_signups WHERE proof=?',(digest(proof),)).fetchone()
            if not r:raise Failure('Invalid claim token',404)
            if r['claimed']:return {'state':'claimed'}
            if not claim or r['state']!='approved':return {'state':r['state']}
            if c.execute('SELECT 1 FROM locked_tenants WHERE tenant=?',(r['referrer'],)).fetchone():raise Failure('Referrer workspace is suspended',409)
            if c.execute('SELECT 1 FROM tenants WHERE id=?',(r['slug'],)).fetchone():raise Failure('Workspace slug is already in use. Contact platform support.',409)
            key=secrets.token_urlsafe(32)
            c.execute('INSERT INTO tenants VALUES(?,?)',(r['slug'],r['company']))
            c.execute('INSERT INTO members VALUES(?,?,?)',(r['slug'],digest(key),'owner'))
            from core import ROLES
            from features.entitlements import enabled as plan_limits_enabled
            default_active=int(not plan_limits_enabled())
            for role,(label,audience) in ROLES.items():
                c.execute('INSERT INTO agents VALUES(?,?,?,?,?,?,?,?,?,?)',(uid(),r['slug'],label,role,audience,'neutral','🤖',None,None,default_active))
            c.execute('UPDATE referral_signups SET claimed=? WHERE id=?',(utc(),r['id']))
            c.execute('INSERT INTO referral_ledger VALUES(?,?,?,?)',(r['id'],r['referrer'],POINTS,utc()))
            self.log(c,r['slug'],'workspace.created',r['slug'])
            self.log(c,r['referrer'],'referral.points_awarded',r['id'])
            return {'state':'claimed','workspace':r['slug'],'owner_token':key}


