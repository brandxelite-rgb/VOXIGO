import hashlib,hmac,json,os,sqlite3,tempfile,threading,unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request,urlopen
from unittest.mock import patch
import app
from core import utc
from release import ReleaseSaaS, backup_sqlite,preflight

class Release(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.db=Path(self.t.name)/'data.sqlite3';self.s=app.STORE=ReleaseSaaS(self.db)
        self.s.bootstrap('brandx','Brandx','a'*32);self.s.bootstrap('second','Second','b'*32)
        self.s.bind_principal('brandx',{'email':'owner@brandx.example','name':'Owner','level':'owner'})
        self.secret='test-proxy-secret-'+('x'*42)
        self.env=patch.dict(os.environ,{'BRANDX_RELEASE_MODE':'1','BRANDX_PROXY_SECRET':self.secret,'PUBLIC_BASE_URL':'https://sales.example.test','BRANDX_PLATFORM_EMAIL':'ops@brandx.example','BRANDX_DISABLE_REFERRALS':'1','BRANDX_ENABLE_LIVE_SEND':'0','META_GRAPH_TOKEN':'','META_APP_SECRET':'test-meta','BRANDX_BOOTSTRAP_TOKEN':'','BRANDX_SUPER_ADMIN_TOKEN':''})
        self.env.start()
        self.h=ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
        self.thread=threading.Thread(target=self.h.serve_forever,daemon=True);self.thread.start()
        self.origin='http://127.0.0.1:'+str(self.h.server_port)
    def tearDown(self):
        self.h.shutdown();self.h.server_close();self.thread.join();self.env.stop();self.t.cleanup()
    def call(self,path,d=None,h=None):
        b=d if isinstance(d,bytes) else json.dumps(d).encode() if d is not None else None
        req=Request(self.origin+path,b,h or {})
        try:
            with urlopen(req,timeout=5) as r:return r.status,json.loads(r.read())
        except HTTPError as e:return e.code,json.loads(e.read())
    def auth(self,email='owner@brandx.example',correct=True,include_origin=True):
        h={'X-Brandx-Proxy-Secret':self.secret if correct else 'forged','X-Brandx-Verified-Email':email}
        if include_origin:h['Origin']='https://sales.example.test'
        return h
    def test_rejects_spoofed_identity_and_cross_origin_mutations(self):
        self.assertEqual(self.call('/api/workspace',h={'Authorization':'Bearer '+('a'*32)})[0],401)
        self.assertEqual(self.call('/api/workspace',h=self.auth(correct=False))[0],401)
        self.assertEqual(self.call('/api/workspace',h=self.auth(email='nobody@example.test'))[0],403)
        self.assertEqual(self.call('/api/workspace',h=self.auth())[1]['name'],'Brandx')
        payload={'name':'New Agent','role':'sales'}
        self.assertEqual(self.call('/api/agents',payload,self.auth(include_origin=False))[0],403)
        self.assertEqual(self.call('/api/agents',payload,self.auth())[0],201)
    def test_platform_and_company_identities_stay_separate(self):
        self.assertEqual(self.call('/api/v2/platform',h=self.auth())[0],403)
        root=self.auth(email='ops@brandx.example')
        st,new=self.call('/api/v2/platform/workspaces',{'slug':'clients','name':'Clients','owner_email':'owner@clients.example'},root)
        self.assertEqual(st,201);self.assertNotIn('owner_token',new)
        self.assertEqual(self.call('/api/workspace',h=self.auth(email='owner@clients.example'))[1]['name'],'Clients')
        a=self.s.snapshot('brandx')['agents'][0]['id']
        self.assertEqual(self.call('/api/v2/staff',{'name':'Attempt','agent':a,'email':'owner@brandx.example'},self.auth())[0],409)
        self.assertEqual(self.call('/api/v2/staff',{'name':'Staff','agent':a,'email':'staff@brandx.example'},self.auth())[0],201)
        self.assertEqual(self.call('/api/v2/desk',h=self.auth(email='staff@brandx.example'))[0],200)
        self.assertEqual(self.call('/api/v2/staff/revoke',{'id':'staff@brandx.example'},self.auth())[0],200)
        self.assertEqual(self.call('/api/v2/desk',h=self.auth(email='staff@brandx.example'))[0],403)
    def test_delivery_status_events_accept_before_send_ack_and_do_not_regress(self):
        num='123456789'; contact='15555550100'
        self.s.allow_channel('brandx','whatsapp',num)
        self.s.save_agent('brandx',{'name':'Sales US','role':'sales','whatsapp_id':num})
        a=self.s.agent('whatsapp',num)
        lead=self.s.inbound(a,'whatsapp','prospect1',contact,'Please send your quote')['lead']
        q=self.s.quote('brandx',{'lead':lead,'amount':12000,'body':'Site design'})
        self.s.approve('brandx',q['id'],q['hash'])
        from core import Failure
        with self.assertRaises(Failure):self.s.queue_quote('brandx',q['id'],q['hash'])
        self.s.intake_consent(a,contact,'I agree to WhatsApp quotes',utc()-20)
        self.s.queue_quote('brandx',q['id'],q['hash']); j=self.s.claim()
        def receipt(state,event_id):
            b=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{'metadata':{'phone_number_id':num},'statuses':[{'id':event_id,'status':state}]}}]}]}).encode()
            sig='sha256='+hmac.new(b'test-meta',b,hashlib.sha256).hexdigest()
            return self.call('/hooks/whatsapp',b,{'X-Hub-Signature-256':sig})
        self.assertEqual(receipt('delivered','wam1')[0],200)
        self.s.finish(j,'submitted','wam1')
        self.assertEqual(receipt('sent','wam1')[0],200)
        self.assertEqual(self.s.snapshot('brandx')['quotes'][0]['delivery'],'delivered')
        self.assertEqual(receipt('read','wam1')[0],200)
        self.assertEqual(receipt('failed','wam1')[0],200)
        self.assertEqual(self.s.snapshot('brandx')['quotes'][0]['delivery'],'read')
        self.s.intake_consent(a,contact,'STOP',utc())
        self.s.intake_consent(a,contact,'I agree to WhatsApp quotes',utc()-30)
        q2=self.s.quote('brandx',{'lead':lead,'amount':12000,'body':'New offer'})
        self.s.approve('brandx',q2['id'],q2['hash'])
        with self.assertRaises(Failure):self.s.queue_quote('brandx',q2['id'],q2['hash'])
    def test_preflight_and_database_restore_check(self):
        self.assertEqual(preflight(),[])
        with patch.dict(os.environ,{'BRANDX_ENABLE_LIVE_SEND':'1','PUBLIC_BASE_URL':'http://wrong.test'}):
            self.assertGreaterEqual(len(preflight()),2)
        dest=Path(self.t.name)/'backup.sqlite3'
        backup_sqlite(self.db,dest)
        migrated=ReleaseSaaS(dest)
        self.assertEqual(migrated.snapshot('brandx')['name'],'Brandx')
        with sqlite3.connect(dest) as conn:self.assertEqual(conn.execute('PRAGMA quick_check').fetchone()[0],'ok')
        with self.assertRaises(ValueError):backup_sqlite(self.db,dest)
