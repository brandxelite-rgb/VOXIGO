import json,os,tempfile,threading,unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request,urlopen
from unittest.mock import patch
from core import Failure, utc
from features import router,entitlements,billing
from release import ReleaseSaaS
import app

class BuilderIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.db=Path(self.tmp.name)/'builder.db'
        self.env=patch.dict(os.environ,{
            'BRANDX_RELEASE_MODE':'0','BRANDX_ENFORCE_PLAN_LIMITS':'1',
            'BRANDX_PLAN_LIMITS_JSON':'{"starter":{"agents":1,"number_slots":1}}',
            'STRIPE_SECRET_KEY':'','RAZORPAY_KEY_ID':'','BRANDX_OPENAI_MODELS':'','OPENAI_API_KEY':''})
        self.env.start();app.STORE=self.s=ReleaseSaaS(self.db);router.init(self.s)
        self.owner='u'*32
        self.s.bootstrap('brandx','Brandx',self.owner)
        self.h=ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
        self.th=threading.Thread(target=self.h.serve_forever,daemon=True);self.th.start()
        self.base='http://127.0.0.1:'+str(self.h.server_port)
    def tearDown(self):
        self.h.shutdown();self.h.server_close();self.th.join();self.env.stop();self.tmp.cleanup()
    def api(self,p,d=None):
        q=Request(self.base+p,json.dumps(d).encode() if d is not None else None,{'Content-Type':'application/json','Authorization':'Bearer '+self.owner})
        try:
            with urlopen(q,timeout=4) as r:
                raw=r.read();return r.status,json.loads(raw) if r.headers.get_content_type()=='application/json' else raw
        except HTTPError as e:return e.code,json.loads(e.read())
    def activate_fixture(self,live=0,status='active',mode_marker=True):
        with self.s.tx(True) as c:
            c.execute('INSERT OR REPLACE INTO stripe_state VALUES(?,?,?,?,?,?,?,?)',('brandx','ref_test','cusTest','subTest','starter',status,utc()+3600,utc()))
            if mode_marker:c.execute('INSERT OR REPLACE INTO stripe_subscription_modes VALUES(?,?,?)',('brandx','subTest',live))
    def test_plan_starts_disabled_without_evidence_and_limits_apply(self):
        self.assertEqual(sum(a['enabled'] for a in self.s.snapshot('brandx')['agents']),0)
        self.assertEqual(self.api('/api/agents',{'name':'Developer','role':'sales'})[0],402)
        self.activate_fixture(mode_marker=False)
        self.assertIsNone(self.api('/api/full/entitlements')[1]['grant'])
        self.activate_fixture()
        self.assertEqual(self.api('/api/full/entitlements')[1]['grant']['provider'],'stripe')
        self.assertEqual(self.api('/api/agents',{'name':'Developer','role':'sales'})[0],201)
        self.assertEqual(self.api('/api/agents',{'name':'Second','role':'sales'})[0],409)
        self.activate_fixture(status='canceled')
        self.assertEqual(self.api('/api/full/models/generate',{})[0],402)
        self.assertEqual(self.api('/api/full/coding')[0],200)
    def test_test_provider_records_do_not_unlock_live(self):
        self.activate_fixture()
        with patch.dict(os.environ,{'BRANDX_RELEASE_MODE':'1'}):
            with self.s.tx() as c:self.assertIsNone(entitlements.project(c,'brandx'))
            self.activate_fixture(live=1)
            with self.s.tx() as c:self.assertEqual(entitlements.project(c,'brandx')['state'],'active')
    def test_studio_and_missing_provider_fail_safely(self):
        self.assertIn(b'AI &amp; Coding',self.api('/studio')[1].replace(b'& Coding',b'&amp; Coding'))
        self.assertIn(b'async function builderView',self.api('/builder.js')[1])
        self.assertFalse(self.api('/api/full/razorpay')[1]['configured'])
        self.assertFalse(self.api('/api/full/models')[1]['enabled'])
        self.assertGreaterEqual(len(self.api('/api/full/skills')[1]['skills']),9)
    def test_skill_assignment_and_defensive_local_only(self):
        self.activate_fixture()
        _,a=self.api('/api/agents',{'name':'Testing team','role':'operations'})
        aid=a['id']
        self.assertEqual(self.api('/api/full/skills/assign',{'agent':aid,'skills':['software_testing']})[0],200)
        self.assertEqual(self.api('/api/full/skills/run',{'agent':aid,'skill':'software_testing','input':'x=1','format':'python'})[0],200)
        self.assertEqual(self.api('/api/full/skills/run',{'agent':aid,'skill':'software_testing','input':'x=1','refine':True,'allow_provider':True})[0],403)
        self.assertEqual(self.api('/api/full/skills/run',{'agent':aid,'skill':'sales_playbook','input':'new customer inquiry'})[0],403)

    def test_open_razorpay_intent_blocks_stripe_checkout(self):
        with self.s.tx(True) as c:
            c.execute("INSERT INTO razorpay_intents VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ('brandx','razor-test','ref-razor','starter','planTest',3,'test','accountTest',utc(),utc()+120,'creating',None,None))
        with patch.object(billing,'need_config',return_value={'plans':{'starter':'priceTest'}}),patch.object(billing,'stripe_post') as provider:
            with self.assertRaises(Failure) as e:
                billing.checkout(self.s,'brandx',{'plan':'starter','approved':True,'request_id':'stripe-test-fixture'})
            self.assertEqual(e.exception.status,409)
            provider.assert_not_called()
