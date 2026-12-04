import json, os, tempfile, threading, unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch
from http.server import ThreadingHTTPServer
import app
from tasks import CompanySaaS
from core import utc

class Workflows(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.db=Path(self.tmp.name)/'workflows.db'
        app.STORE=self.s=CompanySaaS(self.db);self.owner='a'*32;self.second='b'*32;self.super='s'*32
        self.s.bootstrap('brandx','Brandx',self.owner);self.s.bootstrap('second','Second',self.second)
        self.settings=patch.dict(os.environ,{'BRANDX_SUPER_ADMIN_TOKEN':self.super,'BRANDX_DISABLE_REFERRALS':'0'})
        self.settings.start()
        self.h=ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
        self.thread=threading.Thread(target=self.h.serve_forever,daemon=True);self.thread.start()
        self.origin='http://127.0.0.1:'+str(self.h.server_port)
    def tearDown(self):
        self.h.shutdown();self.h.server_close();self.thread.join();self.settings.stop();self.tmp.cleanup()
    def call(self,path,data=None,token=None):
        headers={'Content-Type':'application/json'}
        if token:headers['Authorization']='Bearer '+token
        req=Request(self.origin+path,json.dumps(data).encode() if data is not None else None,headers)
        try:
            with urlopen(req,timeout=5) as r:
                raw=r.read()
                return r.status,json.loads(raw) if r.headers.get_content_type()=='application/json' else raw
        except HTTPError as e:return e.code,json.loads(e.read())
    def invite(self):
        return self.call('/api/referrals/link',{},self.owner)[1]['code']
    def request(self,slug='newco',code=None):
        return self.call('/api/referrals/signup',{'code':code or self.invite(),'slug':slug,'company':'New Co','email':slug+'@example.test'})
    def admin(self):
        return self.call('/api/referrals/admin',token=self.super)[1]['requests']
    def review(self,i,approve=True):
        return self.call('/api/referrals/review',{'id':i,'approve':approve},self.super)
    def test_referral_flow_count_once_and_private_fields(self):
        code=self.invite(); self.assertIn(b'Submit referral request',self.call('/join?ref='+code)[1])
        self.assertEqual(self.call('/api/referrals/admin',token=self.owner)[0],403)
        status,d=self.request(code=code);self.assertEqual(status,201)
        p={'claim_token':d['claim_token']};self.assertEqual(self.call('/api/referrals/claim',p),(200,{'state':'pending'}))
        entry=self.admin()[0];self.assertEqual(entry['email'],'newco@example.test');self.assertNotIn('proof',entry)
        self.assertEqual(self.review(entry['id']),(200,{'state':'approved'}))
        self.assertEqual(self.review(entry['id']),(200,{'state':'approved'}))
        self.assertEqual(self.s.referral_dashboard('brandx')['points'],0)
        with ThreadPoolExecutor(2) as pool: got=list(pool.map(lambda _:self.call('/api/referrals/claim',p)[1],range(2)))
        issued=[r['owner_token'] for r in got if 'owner_token' in r];self.assertEqual(len(issued),1)
        self.assertEqual(self.call('/api/v2/me',token=issued[0])[1]['workspace'],'newco')
        dash=self.call('/api/referrals/dashboard',token=self.owner)[1]
        self.assertEqual(dash['points'],100);self.assertNotIn('newco@example.test',str(dash))
        self.assertEqual(self.s.referral_dashboard('second')['points'],0)
    def test_rotation_rejection_and_duplicate(self):
        old=self.invite();self.assertEqual(self.request(code=old)[0],201)
        self.assertEqual(self.request(code=old)[0],409)
        new=self.call('/api/referrals/link',{'rotate':True},self.owner)[1]['code']
        self.assertNotEqual(old,new);self.assertEqual(self.request('third',old)[0],404)
        self.assertEqual(self.request('brandx',new)[0],409)
        self.assertEqual(self.review(self.admin()[0]['id'],False)[1]['state'],'rejected')
        self.assertEqual(self.s.referral_dashboard('brandx')['points'],0)
    def test_pending_request_pause_switch(self):
        code=self.invite()
        with patch.dict(os.environ,{'BRANDX_DISABLE_REFERRALS':'1'}):
            self.assertEqual(self.request(code=code)[0],403)
        self.s.lock('brandx',True)
        self.assertEqual(self.request(code=code)[0],404)
    def test_jobs_scope_schedules_history_and_repeat(self):
        aid=self.s.snapshot('brandx')['agents'][0]['id']
        _,job=self.call('/api/tasks',{'agent':aid,'kind':'reminder','title':'Project check','input':'Review the quote'},self.owner)
        self.assertEqual(self.call('/api/tasks/control',{'id':job['id'],'action':'cancel'},self.second)[0],404)
        self.assertEqual(self.call('/api/tasks',token=self.second)[1]['tasks'],[])
        self.assertTrue(CompanySaaS(self.db).run_one())
        row=self.call('/api/tasks',token=self.owner)[1]['tasks'][0]
        self.assertEqual((row['state'],row['runs'][0]['result']),('completed','Review the quote'))
        _,repeat=self.call('/api/tasks',{'agent':aid,'kind':'briefing','title':'Recurring totals','repeat_minutes':5},self.owner)
        self.assertTrue(self.s.run_one())
        row=next(j for j in self.s.list_jobs('brandx') if j['id']==repeat['id'])
        self.assertEqual(row['state'],'scheduled');self.assertGreater(row['due'],utc())
        self.assertIsNone(self.s.claim_job())
    def test_job_lease_cancellation_and_suspension(self):
        a=self.s.snapshot('brandx')['agents'][0]['id']
        id=self.s.create_job('brandx',{'agent':a,'kind':'reminder','title':'Check pause','input':'check'})['id']
        self.s.lock('brandx',True);self.assertIsNone(self.s.claim_job())
        self.s.lock('brandx',False);claimed=self.s.claim_job();self.assertIsNotNone(claimed);self.assertIsNone(self.s.claim_job())
        self.s.job_control('brandx',id,'pause')
        self.assertFalse(self.s.finish_job(claimed,True,'should not be committed'))
        self.s.job_control('brandx',id,'resume');self.assertTrue(self.s.run_one())
