import json
from core import Failure, uid, utc, value
from referrals import ReferralSaaS

KINDS={'reminder','briefing','classify','skill'}
class CompanySaaS(ReferralSaaS):
    def __init__(self,path):
        super().__init__(path)
        with self.tx() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, tenant TEXT REFERENCES tenants(id), agent TEXT REFERENCES agents(id),
                kind TEXT, title TEXT, input TEXT, state TEXT, due INT, interval_sec INT, lease TEXT, lease_end INT, created INT);
            CREATE INDEX IF NOT EXISTS jobs_due ON jobs(state,due);
            CREATE TABLE IF NOT EXISTS job_runs(id TEXT PRIMARY KEY, job TEXT REFERENCES jobs(id), tenant TEXT REFERENCES tenants(id), 
                status TEXT, result TEXT, ended INT);
            """)
    def _workspace_suspended(self,c,t):
        c.execute("UPDATE jobs SET state='scheduled',lease=NULL,lease_end=NULL WHERE tenant=? AND state='running'",(t,))
    def _agent_saved(self,c,t,aid,enabled):
        if not enabled:
            c.execute("UPDATE jobs SET state='scheduled',lease=NULL,lease_end=NULL WHERE tenant=? AND agent=? AND state='running'",(t,aid))
    def create_job(self,t,d):
        aid=value(d,'agent',40); kind=value(d,'kind',15); title=value(d,'title',90); text=value(d,'input',1500)
        now=utc(); due=d.get('due',now); every=d.get('repeat_minutes',0)
        if kind not in KINDS or not title or (kind in {'reminder','classify','skill'} and not text):raise Failure('Choose a task type and supply the required title and text')
        if type(due) is not int or not now-120<=due<=now+366*86400 or type(every) is not int or (every and not 5<=every<=259200):
            raise Failure('Choose a start within a year and repeat interval of at least five minutes')
        if kind=='skill':
            from features.skills_center import validate_saved_job
            validate_saved_job(self,t,aid,text)
        i=uid()
        with self.tx(True) as c:
            if not c.execute('SELECT 1 FROM agents WHERE tenant=? AND id=? AND enabled=1',(t,aid)).fetchone():raise Failure('Enabled agent not found',404)
            if c.execute('SELECT COUNT(*) FROM jobs WHERE tenant=? AND state NOT IN (\'completed\',\'cancelled\')',(t,)).fetchone()[0]>=200:raise Failure('Workspace task limit reached',409)
            c.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(i,t,aid,kind,title,text,'scheduled',max(due,now),every*60,None,None,now))
            self.log(c,t,'task.scheduled',i)
        return {'id':i}
    def list_jobs(self,t):
        with self.tx() as c:
            out=[dict(j) for j in c.execute("""SELECT j.id,j.agent,j.kind,j.title,j.state,j.due,j.interval_sec,a.name AS agent_name
                FROM jobs j JOIN agents a ON j.agent=a.id AND j.tenant=a.tenant WHERE j.tenant=? ORDER BY j.created DESC LIMIT 200""",(t,))]
            for j in out:
                j['runs']=[dict(r) for r in c.execute('SELECT status,result,ended FROM job_runs WHERE tenant=? AND job=? ORDER BY rowid DESC LIMIT 6',(t,j['id']))]
            return out
    def job_control(self,t,i,op):
        allowed={'pause':('scheduled','running'),'resume':('paused','failed'),'cancel':('scheduled','running','paused','failed')}
        if op not in allowed:raise Failure('Invalid action')
        with self.tx(True) as c:
            r=c.execute('SELECT state FROM jobs WHERE tenant=? AND id=?',(t,i)).fetchone()
            if not r:raise Failure('Task not found',404)
            if r['state'] not in allowed[op]:raise Failure('Cannot change a task in this state',409)
            target={'pause':'paused','resume':'scheduled','cancel':'cancelled'}[op]
            c.execute('UPDATE jobs SET state=?,lease=NULL,lease_end=NULL,due=CASE WHEN ?=\'resume\' THEN ? ELSE due END WHERE tenant=? AND id=?',(target,op,utc(),t,i))
            self.log(c,t,'task.'+target,i)
    def claim_job(self):
        now=utc()
        with self.tx(True) as c:
            j=c.execute("""SELECT j.* FROM jobs j JOIN agents a ON j.agent=a.id AND j.tenant=a.tenant
                WHERE ((j.state='scheduled' AND j.due<=?) OR (j.state='running' AND j.lease_end<=?))
                  AND a.enabled=1 AND NOT EXISTS(SELECT 1 FROM locked_tenants s WHERE s.tenant=j.tenant)
                ORDER BY j.due,j.rowid LIMIT 1""",(now,now)).fetchone()
            if not j:return None
            k=uid();c.execute("UPDATE jobs SET state='running',lease=?,lease_end=? WHERE id=?",(k,now+120,j['id']))
            return {**dict(j),'lease':k}
    def finish_job(self,j,success,result):
        now=utc()
        with self.tx(True) as c:
            r=c.execute('''SELECT j.interval_sec,j.kind FROM jobs j
                JOIN agents a ON a.id=j.agent AND a.tenant=j.tenant AND a.enabled=1
                WHERE j.id=? AND j.tenant=? AND j.lease=? AND j.state='running' AND j.lease_end>?
                  AND NOT EXISTS(SELECT 1 FROM locked_tenants s WHERE s.tenant=j.tenant)''',
                (j['id'],j['tenant'],j['lease'],now)).fetchone()
            if not r:return False
            recurring=r['interval_sec'] and success
            state='scheduled' if recurring else 'completed' if success else 'failed'
            c.execute('UPDATE jobs SET state=?,due=?,lease=NULL,lease_end=NULL WHERE tenant=? AND id=?',(state,now+r['interval_sec'] if recurring else j['due'],j['tenant'],j['id']))
            result=str(result)
            if len(result)>3000:
                if success and r['kind'] in {'classify','skill'}:
                    # Preserve structured output shape even when the result exceeds
                    # the current history budget. JSON re-escaping can expand text.
                    preview=result[:2500]
                    result=json.dumps({'truncated':True,'preview':preview},ensure_ascii=False)
                    while len(result)>3000:
                        preview=preview[:len(preview)//2]
                        result=json.dumps({'truncated':True,'preview':preview},ensure_ascii=False)
                else:
                    result=result[:2982]+'… [truncated]'
            c.execute('INSERT INTO job_runs VALUES(?,?,?,?,?,?)',(uid(),j['id'],j['tenant'],'ok' if success else 'failed',result,now))
            self.log(c,j['tenant'],'task.'+state,j['id'])
            return True
    def run_one(self):
        j=self.claim_job()
        if not j:return False
        try:
            if j['kind']=='reminder':
                result=j['input']
            elif j['kind']=='briefing':
                with self.tx() as c:
                    rows=c.execute('SELECT status,COUNT(*) n FROM leads WHERE tenant=? AND agent=? GROUP BY status',(j['tenant'],j['agent'])).fetchall()
                result='Assigned lead totals: '+(', '.join(r['status']+' '+str(r['n']) for r in rows) or 'no assigned leads')
            elif j['kind']=='classify':
                r=self.predict(j['tenant'],j['agent'],j['input'])
                result=json.dumps(r,ensure_ascii=False)
            else:
                from features.skills_center import validate_saved_job, run
                safe=validate_saved_job(self,j['tenant'],j['agent'],j['input'])
                result=json.dumps(run(self,j['tenant'],{**safe,'agent':j['agent']}),ensure_ascii=False)
            self.finish_job(j,True,result)
        except Failure as e:
            self.finish_job(j,False,str(e))
        except Exception:
            self.finish_job(j,False,'Internal task error. Review and retry from the portal.')
        return True
