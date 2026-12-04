import hashlib
import hmac
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from core import Failure, Store, utc
from features import razorpay

ENV={'RAZORPAY_KEY_ID':'rzp_test_X123','RAZORPAY_KEY_SECRET':'testsecret00',
     'RAZORPAY_WEBHOOK_SECRET':'test-hook-secret-0','RAZORPAY_ACCOUNT_ID':'acc_Test0',
     'RAZORPAY_PLANS_JSON':'{"standard":{"plan_id":"plan_A123","total_count":12}}'}
D={'plan':'standard','approved':True,'request_id':'client-request-123'}
URL='https://rzp.io/rzp/payment123'

class RazorpayTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.store=Store(Path(self.temp.name)/'test.sqlite3')
        self.store.bootstrap('brandx','Brandx','a'*40)
        self.store.bootstrap('second','Second','b'*40)
        razorpay.init(self.store)
        self.env=patch.dict(os.environ,ENV);self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.temp.cleanup)

    def checkout(self):
        with patch.object(razorpay,'provider_create',side_effect=lambda cfg,payload:{'id':'sub_Test1','plan_id':'plan_A123','short_url':URL,'notes':payload['notes']}) as post:
            self.assertEqual(razorpay.checkout(self.store,'brandx',D),{'url':URL})
            self.assertEqual(razorpay.checkout(self.store,'brandx',D),{'url':URL})
            self.assertEqual(post.call_count,1)
            p=post.call_args.args[1]
            self.assertEqual(p['plan_id'],'plan_A123')
            self.assertEqual(p['total_count'],12)
            self.assertFalse(p['customer_notify'])
            self.assertNotIn('email',p)
            return p['notes']['brandx_intent']

    def event(self,ref,kind='subscription.activated',status='active',**overrides):
        entity={'id':'sub_Test1','status':status,'plan_id':'plan_A123','total_count':12,'quantity':1,
                'notes':{'brandx_intent':ref},'current_end':utc()+86400}
        d={'account_id':'acc_Test0','event':kind,'created_at':utc()+10,'payload':{'subscription':{'entity':entity}}}
        d.update(overrides)
        return self.sign(d)

    def sign(self,d):
        raw=json.dumps(d).encode()
        sig=hmac.new(ENV['RAZORPAY_WEBHOOK_SECRET'].encode(),raw,hashlib.sha256).hexdigest()
        return raw,sig

    def test_signed_verified_and_replay(self):
        ref=self.checkout()
        cfg=razorpay.config()
        self.assertIsNone(razorpay.summary(self.store,'brandx')['subscription'])
        raw,sig=self.event(ref)
        self.assertEqual(razorpay.event(self.store,cfg,raw,sig,'evt_one001'),{'received':True})
        self.assertEqual(razorpay.event(self.store,cfg,raw,sig,'forged_replay2'),{'received':True})
        self.assertEqual(razorpay.summary(self.store,'brandx')['subscription']['status'],'active')
        self.assertIsNone(razorpay.summary(self.store,'second')['subscription'])
        with self.store.tx() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM razorpay_events').fetchone()[0],1)
            self.assertEqual(razorpay.entitlement_record(c,'brandx')['live'],0)
            self.assertEqual(razorpay.entitlement_record(c,'brandx')['plan'],'standard')

    def test_malformed_or_wrong_account_or_plan_never_updates(self):
        ref=self.checkout();cfg=razorpay.config()
        raw,sig=self.event(ref)
        with self.assertRaises(Failure):razorpay.event(self.store,cfg,raw,sig[:-1],'evt_wrong01')
        raw,sig=self.event(ref,account_id='acc_Attacker1')
        with self.assertRaises(Failure):razorpay.event(self.store,cfg,raw,sig,'evt_wrong02')
        raw,sig=self.event(ref,created_at=utc()-9*86400)
        with self.assertRaises(Failure):razorpay.event(self.store,cfg,raw,sig,'evt_wrong03')
        raw,_=self.event(ref)
        d=json.loads(raw);d['payload']['subscription']['entity']['plan_id']='plan_Attacker1'
        raw,sig=self.sign(d)
        with self.assertRaises(Failure):razorpay.event(self.store,cfg,raw,sig,'evt_wrong04')
        self.assertIsNone(razorpay.summary(self.store,'brandx')['subscription'])

    def test_cancel_is_terminal_and_out_of_order_events_cannot_reopen(self):
        ref=self.checkout();cfg=razorpay.config()
        raw,sig=self.event(ref,'subscription.cancelled','cancelled',created_at=utc()+30)
        razorpay.event(self.store,cfg,raw,sig,'evt_cancel01')
        raw,sig=self.event(ref,created_at=utc()+15)
        razorpay.event(self.store,cfg,raw,sig,'evt_stale001')
        raw,sig=self.event(ref,created_at=utc()+35)
        razorpay.event(self.store,cfg,raw,sig,'evt_late0001')
        self.assertEqual(razorpay.summary(self.store,'brandx')['subscription']['status'],'canceled')

    def test_ambiguous_requests_send_only_once(self):
        with patch.object(razorpay,'provider_create',side_effect=OSError('timeout')) as post:
            with self.assertRaises(Failure):razorpay.checkout(self.store,'brandx',D)
            with self.assertRaises(Failure):razorpay.checkout(self.store,'brandx',D)
            with self.assertRaises(Failure):razorpay.checkout(self.store,'brandx',{**D,'request_id':'a-new-request-now'})
            self.assertEqual(post.call_count,1)
        self.assertTrue(razorpay.summary(self.store,'brandx')['requires_review'])

    def test_approval_allowlist_and_launch_gate(self):
        with self.assertRaises(Failure):razorpay.checkout(self.store,'brandx',{**D,'approved':False})
        with self.assertRaises(Failure):razorpay.checkout(self.store,'brandx',{**D,'plan':'plan_injected'})
        with patch.dict(os.environ,{'RAZORPAY_KEY_ID':'rzp_live_X123','RAZORPAY_LIVE_ENABLED':'1','BRANDX_RELEASE_MODE':'1'}):
            with patch.object(razorpay,'evidence_errors',return_value=['missing']):
                self.assertIsNone(razorpay.config())
                self.assertEqual(razorpay.config(continuity=True)['mode'],'live')
            with patch.object(razorpay,'evidence_errors',return_value=[]):self.assertEqual(razorpay.config()['mode'],'live')
        self.assertFalse(razorpay.hosted_url('https://rzp.io.attacker.example/x'))
        self.assertFalse(razorpay.hosted_url('https://rzp.io@attacker.example/x'))

if __name__=='__main__':unittest.main()
