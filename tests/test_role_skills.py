import json,os,tempfile,threading,unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request,urlopen
from unittest.mock import patch
from core import Failure
from features import role_skills,skills_center,router
from release import ReleaseSaaS
import app

def outcome(skill,d):return role_skills.run(skill,{'input':json.dumps(d)})

class SpecialistCalculations(unittest.TestCase):
    def test_all_creative_and_specialist_examples_by_role(self):
        counts={}
        for k,x in role_skills.SKILLS.items():
            self.assertEqual(outcome(k,x['example'])['mode'],'review_only',k)
            counts[x['role']]=counts.get(x['role'],0)+1
        self.assertEqual(len(counts),9);self.assertEqual(counts['creative'],6);self.assertEqual(counts['marketing'],4);self.assertEqual(len(role_skills.SKILLS),31)
    def test_finance_values_are_exact_and_unpaid_cases_are_supported(self):
        r=outcome('finance_reconcile',{'currency':'AED','invoices':[{'id':'A','minor':100},{'id':'B','minor':300}],'payments':[{'id':'B','minor':250}]})
        self.assertEqual(r['net_difference_minor'],150);self.assertEqual(r['records'][0]['state'],'unpaid');self.assertFalse(r['payments_made'])
        r=outcome('finance_reconcile',{'currency':'AED','invoices':[{'id':'A','minor':100}],'payments':[]})
        self.assertEqual(r['net_difference_minor'],100)
        with self.assertRaises(Failure):
            outcome('finance_reconcile',{'currency':'AED','invoices':[{'id':'A','minor':100},{'id':'A','minor':300}],'payments':[]})
    def test_margin_sla_and_no_implicit_approval(self):
        loss=outcome('sales_margin',{'price':1000,'direct_cost':1500,'floor_bps':2000})
        self.assertEqual(loss['margin_bps'],-5000);self.assertFalse(loss['approved']);self.assertFalse(loss['meets_supplied_floor'])
        self.assertEqual(outcome('support_sla',{'target_minutes':100,'elapsed_minutes':110,'warning_minutes':15})['state'],'breached')
        self.assertTrue(outcome('support_triage',{'affected_users':1,'suspected_data_exposure':True})['escalate_to_human'])
    def test_refuses_invalid_recursive_duplicate_nonfinite_and_bools(self):
        for raw in ('{"price":10,"price":20}','{"price": NaN}','[]','['*8000+']'*8000,'{"price":true,"direct_cost":1,"floor_bps":0}'):
            with self.assertRaises(Failure):role_skills.run('sales_margin',{'input':raw})

class StaffSpecialistHTTP(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'BRANDX_RELEASE_MODE':'0','BRANDX_ENFORCE_PLAN_LIMITS':'0'})
        self.env.start()
        self.s=app.STORE=ReleaseSaaS(Path(self.tmp.name)/'staff.db');router.init(self.s)
        self.key='x'*32;self.s.bootstrap('brandx','Brandx',self.key)
        self.s.bootstrap('other','Other','y'*32)
        self.a={x['role']:x['id'] for x in self.s.snapshot('brandx')['agents']}
        self.h=ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
        self.th=threading.Thread(target=self.h.serve_forever,daemon=True);self.th.start();self.base='http://127.0.0.1:'+str(self.h.server_port)
    def tearDown(self):
        self.h.shutdown();self.h.server_close();self.th.join();self.env.stop();self.tmp.cleanup()
    def api(self,path,d=None,key=None):
        q=Request(self.base+path,json.dumps(d).encode() if d is not None else None,
                  {'Content-Type':'application/json','Authorization':'Bearer '+(key or self.key)})
        try:
            with urlopen(q,timeout=4) as x:
                raw=x.read();return x.status,json.loads(raw) if x.headers.get_content_type()=='application/json' else raw
        except HTTPError as e:return e.code,json.loads(e.read())
    def run_skill(self,role,name,key=None,**extra):
        data={'agent':self.a[role],'skill':name,'input':json.dumps(role_skills.SKILLS[name]['example']),**extra}
        return self.api('/api/full/skills/run',data,key)
    def test_role_defaults_admin_and_tenant_permissions(self):
        code,r=self.api('/api/full/skills')
        self.assertEqual(code,200);self.assertEqual(len(r['skills']),50)
        self.assertIn('finance_aging',r['defaults']['finance']);self.assertNotIn('finance_aging',r['defaults']['sales'])
        self.assertEqual(self.run_skill('sales','finance_aging')[0],403)
        self.assertEqual(self.run_skill('finance','finance_aging','y'*32)[0],404)
        self.assertEqual(self.run_skill('finance','finance_aging',refine=True,allow_provider=True)[0],403)
        self.assertEqual(self.run_skill('finance','finance_aging')[0],200)
        self.assertEqual(self.api('/api/full/skills/assign',{'agent':self.a['sales'],'skills':['finance_aging']})[0],403)
        self.assertEqual(self.api('/api/full/skills/assign',{'agent':self.a['sales'],'skills':['sales_margin','software_testing']})[0],200)
    def test_run_scheduled_report_and_notify(self):
        d={'agent':self.a['finance'],'skill':'finance_cashflow','input':json.dumps(role_skills.SKILLS['finance_cashflow']['example'])}
        self.assertEqual(self.api('/api/full/skills/schedule',d)[0],201)
        self.assertTrue(self.s.run_one());router.tick(self.s)
        job=self.api('/api/tasks')[1]['tasks'][0]
        self.assertEqual(job['state'],'completed');self.assertEqual(json.loads(job['runs'][0]['result'])['report']['closing_minor'],800000)
        self.assertEqual(self.api('/api/full/notifications')[1]['unread'],1)
    def test_scheduled_capability_revoked_before_execution(self):
        d={'agent':self.a['finance'],'skill':'finance_cashflow','input':json.dumps(role_skills.SKILLS['finance_cashflow']['example'])}
        self.assertEqual(self.api('/api/full/skills/schedule',d)[0],201)
        self.assertEqual(self.api('/api/full/skills/assign',{'agent':self.a['finance'],'skills':[]})[0],200)
        self.assertTrue(self.s.run_one())
        job=self.api('/api/tasks')[1]['tasks'][0]
        self.assertEqual(job['state'],'failed')
        self.assertIn('not assigned',job['runs'][0]['result'])
