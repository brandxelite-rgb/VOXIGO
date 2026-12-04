import base64, json, io, os, tempfile, threading, unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch
from http.server import ThreadingHTTPServer
import app
from v2 import SaaS

class Studio(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.path=Path(self.tmp.name)/'studio.db'
        self.s=app.STORE=SaaS(self.path)
        self.owner='a'*32;self.other='b'*32;self.super='c'*32
        self.s.bootstrap('brandx','Brandx',self.owner);self.s.bootstrap('second','Second',self.other)
        self.a=next(a['id'] for a in self.s.snapshot('brandx')['agents'] if a['role']=='sales')
        self.b=next(a['id'] for a in self.s.snapshot('brandx')['agents'] if a['role']=='reception')
        self.settings=patch.dict(os.environ,{'BRANDX_SUPER_ADMIN_TOKEN':self.super,'OPENAI_API_KEY':'','OPENAI_MODEL':'','ENABLE_WEB_SEARCH':'0'})
        self.settings.start()
        self.h=ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
        self.thread=threading.Thread(target=self.h.serve_forever,daemon=True);self.thread.start()
        self.origin='http://127.0.0.1:'+str(self.h.server_port)
    def tearDown(self):
        self.h.shutdown();self.h.server_close();self.thread.join();self.settings.stop();self.tmp.cleanup()
    def call(self,path,d=None,who=None):
        r=Request(self.origin+path,json.dumps(d).encode() if d is not None else None,{'Authorization':'Bearer '+(who or self.owner)})
        try:
            with urlopen(r,timeout=4) as x:
                raw=x.read()
                return x.status,json.loads(raw) if x.headers.get_content_type()=='application/json' else raw
        except HTTPError as e:return e.code,json.loads(e.read())
    def agent(self,path,aid=None,d=None,who=None):return self.call('/api/v2/agents/'+(aid or self.a)+'/'+path,d,who)
    def test_static_panels(self):
        self.assertIn(b'Platform super admin',self.call('/')[1]);self.assertIn(b'Prompt studio',self.call('/studio')[1])
        self.assertIn(b'Simulate incoming message',self.call('/operations')[1]);self.assertIn(b'async function learning',self.call('/studio.js')[1])
    def test_company_user_permissions_revoke(self):
        self.assertEqual(self.call('/api/v2/platform')[0],403)
        _,member=self.call('/api/v2/staff',{'name':'Neha','agent':self.a})
        k=member['token'];self.assertEqual(self.call('/api/v2/me',who=k)[1]['role'],'staff')
        foreign=self.s.demo('brandx',self.b,{'message':'Site offline too long'})['lead']
        mine=self.s.demo('brandx',self.a,{'message':'Need a brochure quote'})['lead']
        self.assertEqual(self.call('/api/v2/desk',who=k)[1]['leads'][0]['id'],mine)
        self.assertEqual(self.call('/api/v2/desk/update',{'lead':foreign,'status':'resolved'},k)[0],404)
        self.assertEqual(self.call('/api/v2/desk/update',{'lead':mine,'status':'resolved'},k)[0],200)
        self.assertEqual(self.agent('memory',who=k)[0],403)
        self.assertEqual(self.call('/api/v2/staff/revoke',{'id':member['id']},self.other)[0],404)
        self.assertEqual(self.call('/api/v2/staff/revoke',{'id':member['id']})[0],200)
        self.assertEqual(self.call('/api/v2/me',who=k)[0],401)
    def test_platform_provisions_and_disables(self):
        _,o=self.call('/api/v2/platform/workspaces',{'slug':'new-one','name':'New Company'},self.super)
        n=o['owner_token']
        self.assertEqual(self.call('/api/v2/me',who=n)[1]['workspace'],'new-one')
        self.assertEqual(self.call('/api/v2/platform/channels',{'slug':'new-one','channel':'whatsapp','address':'123456789'},self.super)[0],200)
        self.assertEqual(self.call('/api/agents',{'name':'Nila','role':'sales','whatsapp_id':'123456789'},n)[0],201)
        self.assertIsNotNone(self.s.agent('whatsapp','123456789'))
        self.assertEqual(self.call('/api/v2/platform/state',{'slug':'new-one','locked':True},self.super)[0],200)
        self.assertEqual(self.call('/api/v2/me',who=n)[0],401)
        self.assertIsNone(self.s.agent('whatsapp','123456789'))
        self.assertEqual(self.call('/api/v2/platform/state',{'slug':'new-one','locked':False},self.super)[0],200)
        self.assertEqual(self.call('/api/v2/me',who=n)[0],200)
    def test_per_agent_memory_and_draft_preview(self):
        _,n=self.agent('memory',d={'title':'Brand naming','body':'Use Blue Harbor in replies','days':2})
        self.assertEqual(self.agent('memory',self.b)[1]['notes'],[])
        self.assertEqual(self.agent('memory',who=self.other)[0],404)
        _,version=self.call('/api/agents/'+self.a+'/skills',{'title':'Greeting','instruction':'Say hello with approved wording'})
        self.s.publish_skill('brandx',self.a,version['id'],True)
        _,draft=self.call('/api/agents/'+self.a+'/skills',{'title':'Greeting','instruction':'Say welcome using the revised script'})
        seen=[]
        def mock(req,timeout):
            seen.append(json.loads(req.data))
            return io.BytesIO(json.dumps({'output':[{'content':[{'type':'output_text','text':'Welcome'}]}]}).encode())
        with patch.dict(os.environ,{'OPENAI_MODEL':'mock-model','OPENAI_API_KEY':'synthetic'}), patch.object(app,'urlopen',mock):
            r=self.call('/api/agents/'+self.a+'/test',{'message':'What is the Brand naming?','memory':True,'draft':draft['id']})[1]
        self.assertEqual(r['memory_hits'],['Brand naming']);self.assertIn('Blue Harbor',seen[0]['instructions'])
        self.assertIn('revised script',seen[0]['instructions']);self.assertNotIn('approved wording',seen[0]['instructions'])
        self.assertEqual(self.agent('forget',d={'id':n['id']})[0],200);self.assertEqual(self.agent('memory')[1]['notes'],[])
    def test_learned_classifier_persists_and_uses_heldout_samples(self):
        rows=[('sales','train','quote estimate pricing design'),('sales','train','design pricing proposal quote'),
              ('support','train','outage broken login password'),('support','train','password broken error login'),
              ('sales','eval','design quote today'),('support','eval','broken login again')]
        for label,split,body in rows:self.assertEqual(self.agent('examples',d={'label':label,'split':split,'body':body})[0],201)
        self.assertEqual(self.agent('examples',d={'label':'sales','split':'eval','body':rows[0][2]})[0],409)
        self.assertEqual(self.agent('predict',d={'text':'any query'})[0],409)
        st,m=self.agent('train',d={})
        self.assertEqual((st,m['training_examples'],m['evaluation_examples'],m['accuracy']),(201,4,2,1.0))
        self.assertEqual(self.agent('activate',self.b,{'id':m['id']})[0],404)
        self.assertEqual(self.agent('activate',d={'id':m['id']})[0],200)
        self.assertEqual(self.agent('predict',d={'text':'please quote a design'})[1]['label'],'sales')
        self.assertEqual(self.agent('predict',d={'text':'mountain boating sunlight'})[1]['label'],'uncertain')
        self.assertEqual(SaaS(self.path).predict('brandx',self.a,'broken login and password')['label'],'support')
