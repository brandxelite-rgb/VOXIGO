import hashlib
import hmac
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import Failure, Store, utc
from features import billing


ENV = {'STRIPE_SECRET_KEY':'sk_test_Random','STRIPE_WEBHOOK_SECRET':'whsec_example_webhook',
       'STRIPE_PRICES_JSON':'{"starter":"price_demo"}','PUBLIC_BASE_URL':'https://brandx.example',
       'STRIPE_LIVE_ENABLED':'0','BRANDX_RELEASE_MODE':'0'}
REQUEST = {'approved':True,'plan':'starter','request_id':'9222166a5c6b001b'}


class BillingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.temp.name)/'test.sqlite3')
        self.store.bootstrap('brandx','Brandx','x'*40)
        self.store.bootstrap('second','Second','y'*40)
        billing.init(self.store)
        self.env=patch.dict(os.environ,ENV)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.temp.cleanup)

    def checkout(self):
        url='https://checkout.stripe.com/c/pay/cs_test_example'
        with patch.object(billing,'stripe_post',return_value={'url':url}) as request:
            self.assertEqual(billing.checkout(self.store,'brandx',REQUEST),{'url':url})
            self.assertEqual(billing.checkout(self.store,'brandx',REQUEST),{'url':url})
            self.assertEqual(request.call_count,1)
            fields=request.call_args.args[2]
            self.assertEqual(fields['line_items[0][price]'],'price_demo')
            self.assertEqual(fields['mode'],'subscription')
            self.assertEqual(fields['success_url'],'https://brandx.example/studio?billing=returned')
            self.assertEqual(fields['metadata[brandx_intent]'],fields['subscription_data[metadata][brandx_intent]'])
            return fields['client_reference_id']

    def signed(self,kind,obj,event_id='evt_first',when=None,livemode=False):
        now=utc()
        doc={'type':kind,'data':{'object':obj},'id':event_id,'created':now if when is None else when,'livemode':livemode}
        raw=json.dumps(doc).encode()
        sig=hmac.new(ENV['STRIPE_WEBHOOK_SECRET'].encode(),str(now).encode()+b'.'+raw,hashlib.sha256).hexdigest()
        return raw,'t='+str(now)+',v1='+sig

    def sub(self,ref,price='price_demo'):
        return {'id':'sub_example','customer':'cus_example','metadata':{'brandx_intent':ref},
                'status':'active','items':{'data':[{'price':{'id':price},'current_period_end':utc()+86400}]}}

    def test_allowlist_approval_and_no_open_duplicate(self):
        ref=self.checkout()
        self.assertTrue(ref)
        self.assertIsNone(billing.summary(self.store,'brandx')['subscription'])
        for d in ({**REQUEST,'approved':False},{**REQUEST,'plan':'price_attacker'},{**REQUEST,'request_id':'otherrequestid99'}):
            with self.assertRaises(Failure):
                billing.checkout(self.store,'brandx',d)

    def test_signed_lifecycle_dedupe_and_tenant_scope(self):
        ref=self.checkout()
        cfg=billing.config()
        obj={'mode':'subscription','customer':'cus_example','subscription':'sub_example','client_reference_id':ref,'metadata':{'brandx_intent':ref}}
        raw,sig=self.signed('checkout.session.completed',obj)
        for _ in range(2):
            self.assertEqual(billing.event(self.store,cfg,raw,sig),{'received':True})
        self.assertEqual(billing.summary(self.store,'brandx')['subscription']['status'],'pending')
        self.assertIsNone(billing.summary(self.store,'second')['subscription'])
        raw,sig=self.signed('customer.subscription.updated',self.sub(ref),'evt_updated')
        billing.event(self.store,cfg,raw,sig)
        self.assertEqual(billing.summary(self.store,'brandx')['subscription']['status'],'active')
        with patch.object(billing,'stripe_post',return_value={'url':'https://billing.stripe.com/p/session/example'}) as request:
            billing.portal(self.store,'brandx',REQUEST)
            self.assertEqual(request.call_args.args[2]['customer'],'cus_example')
            with self.assertRaises(Failure):
                billing.portal(self.store,'second',REQUEST)
        raw,sig=self.signed('customer.subscription.deleted',self.sub(ref),'evt_deleted')
        billing.event(self.store,{**cfg,'plans':{'later':'price_new'}},raw,sig)
        self.assertEqual(billing.summary(self.store,'brandx')['subscription']['status'],'canceled')
        raw,sig=self.signed('customer.subscription.updated',self.sub(ref),'evt_late')
        billing.event(self.store,cfg,raw,sig)
        self.assertEqual(billing.summary(self.store,'brandx')['subscription']['status'],'canceled')

    def test_rejects_invalid_event_mode_price_signature_and_url(self):
        cfg=billing.config()
        ref=self.checkout()
        raw,sig=self.signed('customer.subscription.created',self.sub(ref,'price_wrong'))
        with self.assertRaises(Failure):billing.event(self.store,cfg,raw,sig)
        raw,sig=self.signed('customer.subscription.created',self.sub(ref),livemode=True)
        with self.assertRaises(Failure):billing.event(self.store,cfg,raw,sig)
        with self.assertRaises(Failure):billing.event(self.store,cfg,raw,sig+'deadbeef')
        with self.assertRaises(Failure):billing.redirect_url({'url':'https://checkout.stripe.com.evil.net/pay'},'checkout.stripe.com')
        self.assertFalse(billing.verified(raw,sig,cfg['hook'],now=utc()+1000))
        self.assertIsNone(billing.summary(self.store,'brandx')['subscription'])

    def test_live_is_disabled_by_default(self):
        with patch.dict(os.environ,{'STRIPE_SECRET_KEY':'sk_live_Random'}):
            self.assertIsNone(billing.config())
            with patch.dict(os.environ,{'STRIPE_LIVE_ENABLED':'1','BRANDX_RELEASE_MODE':'1','BRANDX_SALES_EVIDENCE_FILE':''}):
                self.assertIsNone(billing.config())
                self.assertTrue(billing.config(continuity=True)['live'])
                with patch.object(billing,'evidence_errors',return_value=[]):
                    self.assertTrue(billing.config()['live'])


if __name__=='__main__':unittest.main()
