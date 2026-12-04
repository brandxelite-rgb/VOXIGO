import collections, json, math, re, secrets, sqlite3, unicodedata
from core import Store, Failure, digest, uid, utc, value

LABELS={'sales','support','accounts','operations','other'}
def tokens(text):
    stream=''.join(ch if unicodedata.category(ch)[0] in 'LMN' else ' ' for ch in unicodedata.normalize('NFC',text).casefold())
    return stream.split()[:300]

class SaaS(Store):
    def __init__(self,path):
        super().__init__(path)
        with self.tx() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS locked_tenants(tenant TEXT PRIMARY KEY REFERENCES tenants(id));
            CREATE TABLE IF NOT EXISTS member_links(id TEXT PRIMARY KEY, tenant TEXT REFERENCES tenants(id), token TEXT UNIQUE REFERENCES members(token) ON DELETE CASCADE, name TEXT, agent TEXT REFERENCES agents(id));
            CREATE TABLE IF NOT EXISTS notes(id TEXT PRIMARY KEY, tenant TEXT REFERENCES tenants(id), agent TEXT REFERENCES agents(id), title TEXT, body TEXT, created INT, expires INT);
            CREATE TABLE IF NOT EXISTS training(id TEXT PRIMARY KEY, tenant TEXT REFERENCES tenants(id), agent TEXT REFERENCES agents(id), label TEXT, body TEXT, split TEXT, fingerprint TEXT, UNIQUE(tenant,agent,fingerprint));
            CREATE TABLE IF NOT EXISTS model_versions(id TEXT PRIMARY KEY, tenant TEXT REFERENCES tenants(id), agent TEXT REFERENCES agents(id), model TEXT, result TEXT, created INT);
            CREATE TABLE IF NOT EXISTS live_models(tenant TEXT, agent TEXT REFERENCES agents(id), version TEXT REFERENCES model_versions(id), PRIMARY KEY(tenant,agent));
            """)
    def identity(self,token):
        with self.tx() as c:
            row=c.execute("""SELECT m.tenant,m.level,l.agent,l.name FROM members m
                LEFT JOIN member_links l ON m.token=l.token WHERE m.token=?
                AND NOT EXISTS(SELECT 1 FROM locked_tenants s WHERE s.tenant=m.tenant)""",(digest(token),)).fetchone()
        return row
    def _inbound_workspace_active(self,c,t):
        return not c.execute('SELECT 1 FROM locked_tenants WHERE tenant=?',(t,)).fetchone()
    def _workspace_suspended(self,c,t):
        pass
    def is_locked(self,t):
        with self.tx() as c: return bool(c.execute('SELECT 1 FROM locked_tenants WHERE tenant=?',(t,)).fetchone())
    def agent(self,channel,address):
        a=super().agent(channel,address)
        return None if a and self.is_locked(a['tenant']) else a
    def claim(self):
        job=super().claim()
        if job and self.is_locked(job['tenant']):
            self.finish(job,'needs_review')
            return None
        return job
    def platform(self):
        with self.tx() as c:
            return [dict(r) for r in c.execute("""SELECT t.id,t.name,
                  EXISTS(SELECT 1 FROM locked_tenants s WHERE s.tenant=t.id) AS locked,
                  (SELECT COUNT(*) FROM agents a WHERE a.tenant=t.id) AS agents,
                  (SELECT COUNT(*) FROM members m WHERE m.tenant=t.id) AS members
                  FROM tenants t ORDER BY t.name LIMIT 300""")]
    def lock(self,t,locked):
        with self.tx(True) as c:
            if not c.execute('SELECT 1 FROM tenants WHERE id=?',(t,)).fetchone():raise Failure('Workspace not found',404)
            if locked:
                c.execute('INSERT OR IGNORE INTO locked_tenants VALUES(?)',(t,))
                self._workspace_suspended(c,t)
            else:c.execute('DELETE FROM locked_tenants WHERE tenant=?',(t,))
            self.log(c,t,'workspace.suspended' if locked else 'workspace.reactivated',t)
    def issue(self,t,d):
        name=value(d,'name',60); agent=value(d,'agent',40)
        if not name: raise Failure('Staff name is required')
        token=secrets.token_urlsafe(32); tid=uid()
        with self.tx(True) as c:
            self._scope(c,t,agent)
            c.execute('INSERT INTO members VALUES(?,?,?)',(t,digest(token),'staff'))
            c.execute('INSERT INTO member_links VALUES(?,?,?,?,?)',(tid,t,digest(token),name,agent))
            self.log(c,t,'staff.created',tid)
        return {'id':tid,'token':token,'name':name}
    def members(self,t):
        with self.tx() as c:
            return [dict(r) for r in c.execute('SELECT id,name,agent FROM member_links WHERE tenant=? ORDER BY name',(t,))]
    def revoke(self,t,i):
        with self.tx(True) as c:
            r=c.execute('SELECT token FROM member_links WHERE tenant=? AND id=?',(t,i)).fetchone()
            if not r:raise Failure('Staff member not found',404)
            c.execute('DELETE FROM members WHERE tenant=? AND token=?',(t,r['token']))
            self.log(c,t,'staff.revoked',i)
    def desk(self,t,aid):
        with self.tx() as c:
            a=c.execute('SELECT id,name,role,avatar,voice FROM agents WHERE tenant=? AND id=? AND enabled=1',(t,aid)).fetchone()
            if not a: raise Failure('No active agent assigned',403)
            leads=[dict(r) for r in c.execute('SELECT id,summary,status,channel FROM leads WHERE tenant=? AND agent=? ORDER BY created DESC LIMIT 100',(t,aid))]
            return {'agent':dict(a),'leads':leads}
    def save_note(self,t,aid,d):
        title=value(d,'title',90);body=value(d,'body',1000);nid=value(d,'id',40) or uid()
        days=d.get('days',0)
        if not title or not body or type(days) is not int or not 0<=days<=365:raise Failure('Enter a title, note, and expiry from 0 to 365 days')
        with self.tx(True) as c:
            self._scope(c,t,aid)
            now=utc()
            orig=c.execute('SELECT 1 FROM notes WHERE tenant=? AND agent=? AND id=? AND (expires IS NULL OR expires>?)',(t,aid,nid,now)).fetchone()
            if d.get('id') and not orig:raise Failure('Memory not found',404)
            c.execute('DELETE FROM notes WHERE tenant=? AND agent=? AND expires IS NOT NULL AND expires<=?',(t,aid,now))
            if not orig and c.execute('SELECT COUNT(*) FROM notes WHERE tenant=? AND agent=?',(t,aid)).fetchone()[0]>=100:raise Failure('Memory limit reached',409)
            c.execute('INSERT INTO notes VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title,body=excluded.body,expires=excluded.expires',(nid,t,aid,title,body,now,now+86400*days if days else None))
            self.log(c,t,'memory.saved',nid)
        return {'id':nid}
    def delete_note(self,t,aid,nid):
        with self.tx(True) as c:
            self._scope(c,t,aid)
            if not c.execute('DELETE FROM notes WHERE tenant=? AND agent=? AND id=?',(t,aid,nid)).rowcount: raise Failure('Memory not found',404)
            self.log(c,t,'memory.deleted',nid)
    def notes(self,t,aid):
        with self.tx() as c:
            self._scope(c,t,aid)
            return [dict(r) for r in c.execute('SELECT id,title,body,expires FROM notes WHERE tenant=? AND agent=? AND (expires IS NULL OR expires>?) ORDER BY created DESC',(t,aid,utc()))]
    def example(self,t,aid,d):
        label=value(d,'label',20); body=value(d,'body',500); split=value(d,'split',5,'train')
        words=tokens(body)
        if label not in LABELS or split not in {'train','eval'} or len(words)<2:raise Failure('Provide a label and at least two words')
        with self.tx(True) as c:
            self._scope(c,t,aid)
            if c.execute('SELECT COUNT(*) FROM training WHERE tenant=? AND agent=?',(t,aid)).fetchone()[0]>=500:raise Failure('Example limit reached',409)
            i=uid(); c.execute('INSERT INTO training VALUES(?,?,?,?,?,?,?)',(i,t,aid,label,body,split,digest(' '.join(words))))
            self.log(c,t,'ml.example_added',i)
        return {'id':i}
    def remove_example(self,t,aid,i):
        with self.tx(True) as c:
            self._scope(c,t,aid)
            if not c.execute('DELETE FROM training WHERE tenant=? AND agent=? AND id=?',(t,aid,i)).rowcount:raise Failure('Example not found',404)
            self.log(c,t,'ml.example_removed',i)
    def train(self,t,aid):
        with self.tx(True) as c:
            self._scope(c,t,aid)
            rows=c.execute("SELECT label,body,split FROM training WHERE tenant=? AND agent=?",(t,aid)).fetchall()
            counts=collections.Counter(r['label'] for r in rows if r['split']=='train')
            if len(counts)<2 or min(counts.values())<2:raise Failure('Add at least two training examples for each of two or more labels')
            words={l:collections.Counter() for l in counts}
            for r in rows:
                if r['split']=='train':words[r['label']].update(tokens(r['body']))
            vocab=set().union(*(set(v) for v in words.values()))
            model={'documents':dict(counts),'words':{k:dict(v) for k,v in words.items()},'totals':{k:sum(v.values()) for k,v in words.items()},'vocab':sorted(vocab)}
            ev=[r for r in rows if r['split']=='eval']; matrix={};correct=0
            for r in ev:
                pred=self.score(model,r['body'])['label']
                matrix.setdefault(r['label'],{});matrix[r['label']][pred]=matrix[r['label']].get(pred,0)+1
                correct+=pred==r['label']
            result={'training_examples':sum(counts.values()),'evaluation_examples':len(ev),'accuracy':(correct/len(ev)) if ev else None,'matrix':matrix}
            identifier=uid()
            c.execute('INSERT INTO model_versions VALUES(?,?,?,?,?,?)',(identifier,t,aid,json.dumps(model),json.dumps(result),utc()))
            self.log(c,t,'ml.trained',identifier)
            return {'id':identifier,**result}
    @staticmethod
    def score(model,text):
        t=tokens(text); v=set(model['vocab']); known=[w for w in t if w in v]
        if not known:return {'label':'uncertain','confidence':0,'known_words':0}
        n=sum(model['documents'].values())
        scores={l:math.log(cnt/n)+sum(math.log((model['words'][l].get(w,0)+1)/(model['totals'][l]+len(v))) for w in known) for l,cnt in model['documents'].items()}
        l=max(scores,key=scores.get); prob=1/sum(math.exp(s-scores[l]) for s in scores.values())
        return {'label':l if prob>=.65 else 'uncertain','confidence':round(prob,3),'known_words':len(known)}
    def models(self,t,aid):
        with self.tx() as c:
            self._scope(c,t,aid)
            r=c.execute('SELECT version FROM live_models WHERE tenant=? AND agent=?',(t,aid)).fetchone()
            return {'active':r['version'] if r else None,
                    'examples':[dict(x) for x in c.execute('SELECT id,label,body,split FROM training WHERE tenant=? AND agent=? ORDER BY rowid DESC',(t,aid))],
                    'versions':[{'id':x['id'],**json.loads(x['result'])} for x in c.execute('SELECT id,result FROM model_versions WHERE tenant=? AND agent=? ORDER BY rowid DESC LIMIT 30',(t,aid))]}
    def activate(self,t,aid,vi):
        with self.tx(True) as c:
            self._scope(c,t,aid)
            row=c.execute('SELECT result FROM model_versions WHERE tenant=? AND agent=? AND id=?',(t,aid,vi)).fetchone()
            if not row:raise Failure('Model not found',404)
            if json.loads(row['result'])['evaluation_examples']<2:raise Failure('Add at least two evaluation examples and retrain before activation',409)
            c.execute('INSERT INTO live_models VALUES(?,?,?) ON CONFLICT(tenant,agent) DO UPDATE SET version=excluded.version',(t,aid,vi))
            self.log(c,t,'ml.activated',vi)
    def predict(self,t,aid,text):
        with self.tx() as c:
            self._scope(c,t,aid)
            r=c.execute('SELECT m.model FROM live_models l JOIN model_versions m ON m.id=l.version WHERE l.tenant=? AND l.agent=?',(t,aid)).fetchone()
            if not r:raise Failure('No active model for this agent',409)
            return self.score(json.loads(r['model']),text)

    def desk_update(self,t,aid,lead,status):
        if status not in {'in_progress','resolved'}:raise Failure('Invalid status')
        with self.tx(True) as c:
            if not c.execute('SELECT 1 FROM agents WHERE tenant=? AND id=? AND enabled=1',(t,aid)).fetchone():raise Failure('No active agent assigned',403)
            if not c.execute('UPDATE leads SET status=? WHERE tenant=? AND agent=? AND id=?',(status,t,aid,lead)).rowcount:raise Failure('Lead not found',404)
            self.log(c,t,'staff.lead_updated',lead)
    def history(self,t,aid,text,limit=6):
        keys=set(tokens(text))
        candidates=self.notes(t,aid)
        ranked=[(len(keys & set(tokens(n['title']+' '+n['body']))),n) for n in candidates]
        ranked.sort(key=lambda i:i[0],reverse=True)
        return [n for score,n in ranked[:limit] if score]
