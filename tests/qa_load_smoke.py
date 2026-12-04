"""Small local concurrency smoke for a disposable database; no provider traffic."""
import sys, json, os, tempfile, math, threading, time
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request,urlopen
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app
from release import ReleaseSaaS
from features import router

def main():
    with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'BRANDX_RELEASE_MODE':'0','BRANDX_ENFORCE_PLAN_LIMITS':'0'}):
        store=app.STORE=ReleaseSaaS(Path(tmp)/'concurrency.db');router.init(store)
        key='disposable-load-fixture-'+('a'*22);store.bootstrap('qa-load','QA load',key)
        agent=next(a['id'] for a in store.snapshot('qa-load')['agents'] if a['role']=='operations')
        h=ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
        t=threading.Thread(target=h.serve_forever,daemon=True);t.start()
        base='http://127.0.0.1:'+str(h.server_port)
        def one(i):
            body=i%4==0
            p='/api/tasks' if body else '/api/workspace'
            d=json.dumps({'agent':agent,'kind':'reminder','title':'Concurrency test '+str(i),'input':'Synthetic task input'}).encode() if body else None
            req=Request(base+p,d,{'Authorization':'Bearer '+key,'Content-Type':'application/json'})
            start=time.perf_counter()
            with urlopen(req,timeout=6) as resp:
                resp.read();assert resp.status==(201 if body else 200)
            return (time.perf_counter()-start)*1000
        try:
            with ThreadPoolExecutor(max_workers=8) as pool:durations=sorted(pool.map(one,range(80)))
            with store.tx() as c:
                assert c.execute("SELECT COUNT(*) FROM jobs WHERE tenant='qa-load'").fetchone()[0]==20
                assert c.execute('PRAGMA quick_check').fetchone()[0]=='ok'
            print(json.dumps({'requests':len(durations),'workers':8,'writes_verified':20,
                             'p95_ms':round(durations[math.ceil(.95*len(durations))-1],1),
                             'environment':'isolated loopback smoke; not capacity testing'}))
        finally:h.shutdown();h.server_close();t.join()
if __name__=='__main__':main()
