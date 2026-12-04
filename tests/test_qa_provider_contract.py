import base64
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit
from urllib.error import HTTPError

from core import Failure
from release import ReleaseSaaS
from features import connectors,models,voice

class ProviderContracts(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.s=ReleaseSaaS(Path(self.tmp.name)/'store.db')
        for t,k in [('brandx','a'),('another','b')]:
            self.s.bootstrap(t,t,k*32)
        self.sales='+12025550110'
        self.s.allow_channel('brandx','phone',self.sales)
        self.aa=self.s.save_agent('brandx',{'name':'Sales','role':'sales','phone':self.sales})
        self.other=self.s.snapshot('another')['agents'][0]['id']
        self.env=patch.dict(os.environ,{
          'OPENAI_API_KEY':'synthetic','BRANDX_OPENAI_MODELS':'model-test','VOICE_ENABLED':'1',
          'VOICE_TWILIO_ACCOUNT_SID':'AC'+'a'*32,'VOICE_TWILIO_AUTH_TOKEN':'synthetic',
          'VOICE_OPENAI_PROJECT':'proj_synthetic1','VOICE_OPENAI_WEBHOOK_SECRET':'whsec_'+base64.b64encode(b's'*32).decode(),
          'VOICE_REALTIME_MODEL':'realtime-model','VOICE_CALLBACKS_ENABLED':'1','VOICE_CALLBACK_PREFIXES':'+1202',
          'VOICE_TRANSFER_PREFIXES':'+1202','VOICE_SIP_REGION':'global',
          'PUBLIC_BASE_URL':'https://test.example','BRANDX_GOOGLE_CLIENT_ID':'id','BRANDX_GOOGLE_CLIENT_SECRET':'not-real',
          'BRANDX_CONNECTOR_VAULT_KEY':base64.urlsafe_b64encode(b'x'*32).decode(),
        })
        self.env.start()
        connectors.init(self.s);models.init(self.s);voice.init(self.s)
    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()
    def status(self,status,fn,*args,**kw):
        with self.assertRaises(Failure) as e:fn(*args,**kw)
        self.assertEqual(e.exception.status,status)
    def test_provider_voice_payload_shape_and_no_redirect(self):
        with patch.object(voice,'build_opener') as factory:
            op=factory.return_value
            op.open.return_value=io.BytesIO(b'')
            self.assertEqual(voice._api('https://api.openai.com/v1/realtime/calls/rtc_example/accept',{},'Bearer mock'),{})
            self.assertIsInstance(factory.call_args.args[0],voice.NoRedirect)
            self.assertIsNone(factory.call_args.args[0].redirect_request())
            op.open.return_value=io.BytesIO(b'[]')
            self.status(502,voice._api,'https://api.twilio.com/mock',{},'Basic mock',True)
            op.open.side_effect=HTTPError('https://api.twilio.com/mock',307,'Redirect',{},None)
            self.status(502,voice._api,'https://api.twilio.com/mock',{},'Basic mock',True)
    def test_callback_requires_approval_and_invalid_receipt_is_reviewed_once(self):
        d={'agent':self.aa,'to':'+12025550112','request_id':'callback_qa_request','approved':True,'consent':False}
        with patch.object(voice,'_api',return_value={'sid':'invalid_sid'}) as mock:
            self.status(403,voice.callback,self.s,'brandx',d)
            mock.assert_not_called()
            d['consent']=True
            self.assertEqual(voice.callback(self.s,'brandx',d)['state'],'needs_review')
            self.assertTrue(voice.callback(self.s,'brandx',d)['duplicate'])
            self.status(404,voice.callback,self.s,'another',d)
            self.assertEqual(mock.call_count,1)
    def test_expected_transfer_destination_and_company_scope(self):
        with self.s.tx(True) as c:
            c.execute('INSERT INTO audio_settings VALUES (?,?,?)',('brandx',self.aa,'+12025550113'))
            c.execute('INSERT INTO audio_calls VALUES (?,?,?,?,?,?)',('rtc_qa_test','brandx',self.aa,'inbound','accepted',voice.utc()))
        d={'call_id':'rtc_qa_test','approved':True,'expected_target':'+12025550112'}
        with patch.object(voice,'_openai',return_value={}) as gateway:
            self.status(409,voice.transfer,self.s,'brandx',d)
            self.status(404,voice.transfer,self.s,'another',d)
            gateway.assert_not_called()
            self.assertEqual(voice.transfer(self.s,'brandx',{**d,'expected_target':'+12025550113'})['state'],'transfer_submitted')
            self.assertEqual(gateway.call_args.args[2]['target_uri'],'tel:+12025550113')
    @unittest.skipIf(connectors.AESGCM is None,'cryptography unavailable')
    def test_disconnect_prevents_oauth_resurrection_during_exchange(self):
        def state():
            result=connectors.google_start(self.s,'brandx','actor',['drive'])
            return parse_qs(urlsplit(result['authorization_url']).query)['state'][0]
        code=state()
        def exchange(_):
            connectors.google_disconnect(self.s,'brandx')
            return {'scope':connectors.SCOPES['drive'],'refresh_token':'mock-not-real'}
        with patch.object(connectors,'_token',side_effect=exchange):
            self.status(409,connectors.google_callback,self.s,'brandx','actor',code,'test-code')
        with self.s.tx() as c:
            self.assertFalse(c.execute("SELECT 1 FROM connector_google WHERE tenant='brandx'").fetchone())
        with patch.object(connectors,'_token',return_value=['bad']) as gateway:
            self.status(502,connectors.google_callback,self.s,'brandx','actor',state(),'test-code')
            self.assertEqual(gateway.call_count,1)
    def test_malformed_or_empty_responses_do_not_succeed_or_leak_scope(self):
        empty={'status':'completed','output':[{'type':'message','role':'assistant','content':[{'type':'output_text','text':' '}]}]}
        with patch.object(models,'_provider',side_effect=[['not-object'],empty]) as net:
            self.status(404,models.complete,self.s,'brandx',self.other,'No prompt should leave')
            self.status(502,models.complete,self.s,'brandx',self.aa,'First')
            self.status(502,models.complete,self.s,'brandx',self.aa,'Second')
            self.s.lock('brandx',True)
            self.status(404,models.complete,self.s,'brandx',self.aa,'Company now suspended')
            self.assertEqual(net.call_count,2)
        with self.s.tx() as c:
            self.assertEqual([r[0] for r in c.execute("SELECT status FROM model_usage ORDER BY rowid")],['failed','failed'])
