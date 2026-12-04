import base64, hashlib, hmac, json, os, tempfile, threading, unittest
from pathlib import Path
from urllib.request import urlopen, Request
from urllib.error import HTTPError
from http.server import ThreadingHTTPServer
from unittest.mock import patch
import app
from core import Store, Failure, utc

class Portal(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        app.STORE=self.store=Store(Path(self.tmp.name)/'test.db')
        self.alpha='a'*28;self.beta='b'*28
        self.store.bootstrap('brandx','Brandx',self.alpha)
        self.store.bootstrap('second','Second company',self.beta)
        self.settings=patch.dict(os.environ,{'META_APP_SECRET':'test_secret','META_VERIFY_TOKEN':'check','TWILIO_AUTH_TOKEN':'voice_secret','PUBLIC_BASE_URL':'https://pilot.invalid','OPENAI_MODEL':'','OPENAI_API_KEY':'','META_GRAPH_TOKEN':'test_token'})
        self.settings.start()
        self.s=ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
        self.thread=threading.Thread(target=self.s.serve_forever,daemon=True);self.thread.start()
        self.url='http://127.0.0.1:'+str(self.s.server_port)
    def tearDown(self):
        self.s.shutdown(); self.s.server_close(); self.thread.join(); self.settings.stop(); self.tmp.cleanup()
    def call(self,path,d=None,token=None,headers=None):
        b=d if isinstance(d,bytes) else json.dumps(d).encode() if d is not None else None
        req=Request(self.url+path,b,headers or {})
        if token: req.add_header('Authorization','Bearer '+token)
        try:
            with urlopen(req,timeout=3) as r:
                raw=r.read()
                return r.status,json.loads(raw) if r.headers.get_content_type()=='application/json' else raw
        except HTTPError as e:
            return e.code,json.loads(e.read())
    def add(self,role='sales',**kw):
        return self.call('/api/agents',{'name':'Nila','role':role,'voice':'warm','avatar':'🎧',**kw},self.alpha)
    def message(self,number='123456789',sender='15555550000',mid='wa-id',text='Need a quote',ts=None):
        raw=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{'metadata':{'phone_number_id':number},'messages':[{'type':'text','id':mid,'from':sender,'timestamp':str(ts or utc()),'text':{'body':text}}]}}]}]}).encode()
        sig='sha256='+hmac.new(b'test_secret',raw,hashlib.sha256).hexdigest()
        return self.call('/hooks/whatsapp',raw,headers={'X-Hub-Signature-256':sig})
    def test_dashboard_and_default_roles(self):
        self.assertIn(b'AI Company Portal',self.call('/')[1])
        self.assertEqual(self.call('/api/workspace')[0],401)
        self.assertEqual(len(self.call('/api/workspace',token=self.alpha)[1]['agents']),9)
    def test_add_and_save_name_voice_avatar(self):
        status,r=self.add()
        self.assertEqual(status,201)
        self.assertEqual(self.call('/api/agents/'+r['id'],{'name':'New Nila','role':'sales','voice':'bright','avatar':'⭐'},self.alpha)[0],200)
        db=next(a for a in self.store.snapshot('brandx')['agents'] if a['id']==r['id'])
        self.assertEqual((db['name'],db['voice'],db['avatar']),('New Nila','bright','⭐'))
        self.assertEqual(self.call('/api/agents/'+r['id']+'/test',{'message':'hello'},self.alpha)[1]['mode'],'offline')
    def test_tenant_cannot_edit_agent_or_claim_number(self):
        self.store.allow_channel('brandx','whatsapp','123456789')
        _,r=self.add(whatsapp_id='123456789')
        self.assertEqual(self.call('/api/agents/'+r['id'],{'name':'Other','role':'sales'},self.beta)[0],404)
        self.assertEqual(self.call('/api/agents',{'name':'Other','role':'sales','whatsapp_id':'123456789'},self.beta)[0],403)
        self.assertEqual(self.add(whatsapp_id='123456789')[0],409)
    def test_meta_verification_and_dedupe(self):
        self.store.allow_channel('brandx','whatsapp','123456789')
        self.add(whatsapp_id='123456789')
        self.assertEqual(self.call('/hooks/whatsapp?hub.mode=subscribe&hub.verify_token=check&hub.challenge=42'),(200,b'42'))
        self.assertEqual(self.call('/hooks/whatsapp',{})[0],403)
        self.assertEqual(self.message()[0],200);self.assertEqual(self.message()[0],200)
        self.assertEqual(len(self.store.snapshot('brandx')['leads']),1)
        self.assertEqual(len(self.store.snapshot('second')['leads']),0)
    def test_private_agent_routing(self):
        self.store.allow_channel('brandx','whatsapp','123456789')
        self.add(role='sales',audience='staff',whatsapp_id='123456789')
        self.message()
        self.assertEqual(len(self.store.snapshot('brandx')['leads']),0)
        self.call('/api/contacts',{'contact':'+15555550000','level':'staff'},self.alpha)
        self.message()
        self.assertEqual(len(self.store.snapshot('brandx')['leads']),1)
        self.assertEqual(self.add(role='finance',audience='public')[0],400)
    def test_exact_quote_approval_handoff_and_demo_boundary(self):
        _,r=self.add(); aid=r['id'];_,inq=self.call('/api/agents/'+aid+'/inbound',{'message':'Need quote'},self.alpha)
        lead=inq['lead']; self.assertEqual(self.call('/api/leads/'+lead+'/assign',{'agent':aid},self.beta)[0],404)
        self.assertEqual(self.call('/api/leads/'+lead+'/assign',{'agent':aid},self.alpha)[0],200)
        d={'lead':lead,'amount':10000,'body':'Design work','currency':'AED'}
        _,q=self.call('/api/quotes',d,self.alpha)
        _,v=self.call('/api/quotes',dict(d,id=q['id'],amount=12000),self.alpha)
        route='/api/quotes/'+q['id']
        self.assertEqual(self.call(route+'/approve',{'hash':q['hash']},self.alpha)[0],409)
        self.assertEqual(self.call(route+'/approve',{'hash':v['hash']},self.beta)[0],404)
        self.assertEqual(self.call(route+'/approve',{'hash':v['hash']},self.alpha)[0],200)
        self.assertEqual(self.call(route+'/send',{'hash':v['hash']},self.alpha)[0],409)
    def test_outbox_latest_opt_out_and_exactly_one_claim(self):
        self.store.allow_channel('brandx','whatsapp','123456789')
        self.add(whatsapp_id='123456789');self.message()
        lead=self.store.snapshot('brandx')['leads'][0]['id']
        q=self.store.quote('brandx',{'lead':lead,'amount':1050,'body':'Project','currency':'USD'})
        with self.assertRaises(Failure):self.store.queue_quote('brandx',q['id'],q['hash'])
        self.store.approve('brandx',q['id'],q['hash'])
        self.store.queue_quote('brandx',q['id'],q['hash'])
        job=self.store.claim()
        self.assertEqual(job['message'],'Brandx quote v1: USD 10.50\nProject');self.assertIsNone(self.store.claim())
        self.store.finish(job,'submitted','fake-stop-no-network')
        self.assertEqual(self.store.snapshot('brandx')['quotes'][0]['status'],'submitted')
        self.message(mid='stop',text='STOP')
        second=self.store.quote('brandx',{'lead':lead,'amount':2000,'body':'Other','currency':'USD'})
        self.store.approve('brandx',second['id'],second['hash'])
        with self.assertRaises(Failure):self.store.queue_quote('brandx',second['id'],second['hash'])
    def test_voice_signature_and_call_intake(self):
        self.store.allow_channel('brandx','phone','+15555550001')
        self.add(role='reception',phone='+15555550001')
        self.assertEqual(self.call('/hooks/voice',b'')[0],403)
        path='/hooks/voice/capture'; pairs={'To':'+15555550001','From':'+15555550000','CallSid':'CAtest','SpeechResult':'I need a website'}
        from urllib.parse import urlencode
        signed='https://pilot.invalid'+path+''.join(k+v for k,v in sorted(pairs.items()))
        sig=base64.b64encode(hmac.new(b'voice_secret',signed.encode(),hashlib.sha1).digest()).decode()
        status,xml=self.call(path,urlencode(pairs).encode(),headers={'X-Twilio-Signature':sig})
        self.assertEqual(status,200);self.assertIn(b'<Hangup',xml)
        self.assertEqual(self.store.snapshot('brandx')['leads'][0]['channel'],'phone')

if __name__=='__main__': unittest.main()
