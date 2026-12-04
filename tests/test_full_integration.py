import json,os,tempfile,threading,unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request,urlopen
from unittest.mock import patch

import app
from features import router
from release import ReleaseSaaS

class FullStack(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.db=Path(self.tmp.name)/'full.db'
        self.settings=patch.dict(os.environ,{'BRANDX_RELEASE_MODE':'0','VOICE_ENABLED':'0','BRANDX_ENABLE_AGENT_WORKSPACE':'0','STRIPE_SECRET_KEY':'','VOICE_OPENAI_WEBHOOK_SECRET':''})
        self.settings.start()
        app.STORE=self.store=ReleaseSaaS(self.db);router.init(self.store)
        self.owner='a'*32;self.store.bootstrap('brandx','Brandx',self.owner)
        self.agent=self.store.snapshot('brandx')['agents'][0]['id']
        self.server=ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.url='http://127.0.0.1:'+str(self.server.server_port)
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.settings.stop();self.tmp.cleanup()
    def call(self,path,data=None,token=None):
        headers={'Content-Type':'application/json'}
        if token:headers['Authorization']='Bearer '+token
        req=Request(self.url+path,json.dumps(data).encode() if data is not None else None,headers)
        try:
            with urlopen(req,timeout=3) as r:
                raw=r.read()
                return r.status,json.loads(raw) if r.headers.get_content_type()=='application/json' else raw
        except HTTPError as e:return e.code,json.loads(e.read())
    def test_live_tools_owner_only_and_assets_are_served(self):
        self.assertIn(b'Live tools',self.call('/studio')[1]);self.assertIn(b'async function fullView',self.call('/full.js')[1])
        staff=self.store.issue('brandx',{'name':'Restricted','agent':self.agent})['token']
        for k in ('voice','workspace','connectors','notifications','billing'):
            self.assertEqual(self.call('/api/full/'+k)[0],401,k)
            self.assertEqual(self.call('/api/full/'+k,token=staff)[0],403,k)
            self.assertEqual(self.call('/api/full/'+k,token=self.owner)[0],200,k)
    def test_worker_results_are_surfaced_without_sending(self):
        self.store.create_job('brandx',{'agent':self.agent,'kind':'reminder','title':'Verify staging','input':'Run the test plan.'})
        self.assertTrue(self.store.run_one());router.tick(self.store);router.tick(self.store)
        status,d=self.call('/api/full/notifications',token=self.owner)
        self.assertEqual(status,200);self.assertEqual(d['unread'],1)
        self.assertEqual(self.call('/api/full/notifications/ack',{'id':d['notifications'][0]['id']},self.owner)[0],200)
        self.assertEqual(self.call('/api/full/notifications',token=self.owner)[1]['unread'],0)
    def test_callbacks_do_not_bypass_provider_auth_and_paid_paths_default_off(self):
        self.assertIn(self.call('/hooks/full/voice/openai',{})[0],(403,503))
        self.assertIn(self.call('/hooks/full/billing/stripe',{})[0],(403,503))
        self.assertEqual(self.call('/api/full/workspace',{'agent':self.agent,'kind':'research','url':'https://example.com'},self.owner)[0],503)
        self.assertEqual(self.call('/hooks/full/not-a-provider',{})[0],404)
