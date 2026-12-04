import base64
import hashlib
import hmac
import tempfile
import unittest
import os
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit
from xml.etree import ElementTree as ET

from core import Failure, utc
from release import ReleaseSaaS
from features import voice

TWILIO_SID='AC'+'a'*32
CALLBACK_SID='CA'+'b'*32
TWILIO_SECRET='synthetic-voice-key'
OPENAI_SECRET_BYTES=b'w'*32
OPENAI_SECRET='whsec_'+base64.b64encode(OPENAI_SECRET_BYTES).decode()
ORIGIN='https://voice.example.test'
SALES='+12025550110'
PERSON='+12025550111'
OPERATOR='+12025550112'


class Voice(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=ReleaseSaaS(Path(self.tmp.name)/'store.sqlite3')
        self.store.bootstrap('brandx','Brandx','x'*32)
        self.store.bootstrap('otherco','Other','y'*32)
        self.store.allow_channel('brandx','phone',SALES)
        self.agent=self.store.save_agent('brandx',{'name':'Brandx Sales','phone':SALES,'role':'sales'})
        voice.init(self.store)
        self.env=patch.dict(os.environ,{
            'VOICE_ENABLED':'1','VOICE_TWILIO_ACCOUNT_SID':TWILIO_SID,'VOICE_TWILIO_AUTH_TOKEN':TWILIO_SECRET,
            'VOICE_OPENAI_PROJECT':'proj_amp12345','VOICE_OPENAI_WEBHOOK_SECRET':OPENAI_SECRET,
            'VOICE_REALTIME_MODEL':'test-realtime','VOICE_CALLBACKS_ENABLED':'1','VOICE_CALLBACK_PREFIXES':'+1202',
            'VOICE_TRANSFER_PREFIXES':'+1202','OPENAI_API_KEY':'synthetic','PUBLIC_BASE_URL':ORIGIN,'VOICE_SIP_REGION':'global'})
        self.env.start()
    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()
    def carrier(self):
        fields={'To':SALES,'From':PERSON,'CallSid':'CA'+'d'*32,'AccountSid':TWILIO_SID}
        sig=base64.b64encode(hmac.new(TWILIO_SECRET.encode(),
            (ORIGIN+voice.PSTN+''.join(k+fields[k] for k in sorted(fields))).encode(),hashlib.sha1).digest()).decode()
        return urlencode(fields).encode(),{'X-Twilio-Signature':sig}
    def incoming(self,call='rtc_test_call'):
        raw,h=self.carrier()
        xml=voice.inbound_carrier(self.store,raw,h,voice.PSTN)
        sip=ET.fromstring(xml).find('.//Sip').text
        self.assertIn(';transport=tls?',sip)
        self.assertTrue(sip.startswith('sip:proj_amp12345@sip.api.openai.com'))
        token=parse_qs(urlsplit(sip).query)['x-brandx-route'][0]
        return {'type':'realtime.call.incoming','data':{'call_id':call,'sip_headers':[{'name':'X-Brandx-Route','value':token}]}}
    def test_signature_and_age(self):
        raw=b'{"mock":true}'
        ts=str(utc());ident='wh_synthetictest'
        expected=base64.b64encode(hmac.new(OPENAI_SECRET_BYTES,(ident+'.'+ts+'.').encode()+raw,hashlib.sha256).digest()).decode()
        h={'webhook-timestamp':ts,'webhook-id':ident,'webhook-signature':'v2,future v1,'+expected}
        self.assertTrue(voice.sign_openai(OPENAI_SECRET,h,raw,int(ts)))
        self.assertFalse(voice.sign_openai(OPENAI_SECRET,h,b'bad',int(ts)))
        self.assertFalse(voice.sign_openai(OPENAI_SECRET,h,raw,int(ts)+301))
        raw,_=self.carrier()
        with self.assertRaises(Failure):voice.inbound_carrier(self.store,raw,{},voice.PSTN)
    def test_verified_route_dedupe_and_cross_tenant_transfer(self):
        body=self.incoming()
        duplicate_carrier=self.incoming()
        self.assertEqual(body,duplicate_carrier)
        with patch.object(voice,'_openai',return_value={}) as provider:
            self.assertEqual(voice.inbound_openai(self.store,body),{'state':'accepted'})
            self.assertEqual(provider.call_args.args[1],'accept')
            self.assertTrue(provider.call_args.args[2]['audio']['input']['turn_detection']['interrupt_response'])
            self.assertTrue(voice.inbound_openai(self.store,body)['duplicate'])
            self.assertEqual(provider.call_count,1)
            replay={'type':'realtime.call.incoming','data':{**body['data'],'call_id':'rtc_wrong_replay'}}
            self.assertEqual(voice.inbound_openai(self.store,replay),{'state':'rejected'})
            with self.assertRaises(Failure):voice.transfer(self.store,'otherco',{'call_id':'rtc_test_call','approved':True})
            with self.store.tx(True) as c:
                c.execute('INSERT INTO audio_settings VALUES(?,?,?)',('brandx',self.agent,OPERATOR))
            with self.assertRaises(Failure):voice.transfer(self.store,'brandx',{'call_id':'rtc_test_call','approved':False})
            self.assertEqual(voice.transfer(self.store,'brandx',{'call_id':'rtc_test_call','approved':True})['state'],'transfer_submitted')
            self.assertEqual(provider.call_args.args[1:],('refer',{'target_uri':'tel:'+OPERATOR}))
    def test_callback_consent_date_and_exactly_once(self):
        d={'agent':self.agent,'to':PERSON,'request_id':'callback_test1','approved':True}
        with self.assertRaises(Failure):voice.callback(self.store,'brandx',d)
        d['consent']=True
        with patch.object(voice,'_api',return_value={'sid':CALLBACK_SID}) as provider:
            self.assertEqual(voice.callback(self.store,'brandx',d)['state'],'submitted')
            self.assertEqual(provider.call_args.args[1]['From'],SALES)
            self.assertEqual(provider.call_args.args[1]['To'],PERSON)
            self.assertIn('x-brandx-route',provider.call_args.args[1]['Twiml'])
            self.assertTrue(voice.callback(self.store,'brandx',d)['duplicate'])
            self.assertEqual(provider.call_count,1)
            with self.assertRaises(Failure):voice.callback(self.store,'brandx',{**d,'to':OPERATOR})
    def test_callback_ambiguous_provider_receipt_never_resends(self):
        d={'agent':self.agent,'to':PERSON,'request_id':'callback_test2','approved':True,'consent':True}
        with patch.object(voice,'_api',side_effect=Failure('timeout',502)) as provider:
            self.assertEqual(voice.callback(self.store,'brandx',d)['state'],'needs_review')
            self.assertEqual(voice.callback(self.store,'brandx',d)['state'],'needs_review')
            self.assertEqual(provider.call_count,1)


if __name__=='__main__':
    unittest.main()
