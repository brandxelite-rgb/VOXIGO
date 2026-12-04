import hashlib
import hmac
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import Failure, Store, utc
from features import billing, entitlements, razorpay

class BillingQA(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.store=Store(Path(temp.name)/'billing-qa.sqlite3')
        self.base=utc()
        env=patch.dict(os.environ,{
            'BRANDX_RELEASE_MODE':'0','BRANDX_ENFORCE_PLAN_LIMITS':'1',
            'BRANDX_REQUIRE_PAID_RECEIPT':'1','BRANDX_PLAN_LIMITS_JSON':'{"starter":{"agents":1,"number_slots":1}}',
            'PUBLIC_BASE_URL':'https://staging.invalid','STRIPE_SECRET_KEY':'sk_test_Example123',
            'STRIPE_WEBHOOK_SECRET':'whsec_qa_private','STRIPE_PRICES_JSON':'{"starter":"price_QA123"}',
            'RAZORPAY_KEY_ID':'rzp_test_Example123','RAZORPAY_KEY_SECRET':'testsecret_private',
            'RAZORPAY_WEBHOOK_SECRET':'webhook_qa_private','RAZORPAY_ACCOUNT_ID':'acc_QA123',
            'RAZORPAY_PLANS_JSON':'{"starter":{"plan_id":"plan_QA123","total_count":12}}'})
        env.start();self.addCleanup(env.stop)
        # Any unmocked HTTP provider call fails this suite before reaching the network.
        blocked=patch('urllib.request.OpenerDirector.open',side_effect=AssertionError('external network forbidden in QA'))
        blocked.start();self.addCleanup(blocked.stop)
        billing.init(self.store);razorpay.init(self.store);entitlements.init(self.store)
        self.store.bootstrap('brandx','Brandx','x'*40)
        self.store.bootstrap('second','Second','y'*40)
        self.d={'plan':'starter','approved':True,'request_id':'qa-payment-checkout'}
        self.seq=0

    def checkout(self,stripe=True):
        if stripe:
            with patch.object(billing,'stripe_post',return_value={'url':'https://checkout.stripe.com/c/pay/cs_test_QA'}) as post:
                billing.checkout(self.store,'brandx',self.d)
                self.assertEqual(post.call_count,1)
                return post.call_args.args[2]['client_reference_id']
        with patch.object(razorpay,'provider_create',side_effect=lambda cfg,body: {
            'id':'sub_RPqa','plan_id':'plan_QA123','short_url':'https://rzp.io/rzp/paymentQA','notes':body['notes']}) as post:
            razorpay.checkout(self.store,'brandx',self.d)
            self.assertEqual(post.call_count,1)
            return post.call_args.args[1]['notes']['brandx_intent']

    def stripe_event(self,kind,obj,ts=10,is_live=False):
        self.seq+=1;cfg=dict(billing.config(),live=is_live)
        body=json.dumps({'type':kind,'data':{'object':obj},'id':f'evt_qa{self.seq}',
                         'created':self.base+ts,'livemode':is_live}).encode()
        time=str(utc())
        signature=hmac.new(cfg['hook'].encode(),time.encode()+b'.'+body,hashlib.sha256).hexdigest()
        billing.event(self.store,cfg,body,f't={time},v1={signature}')

    def stripe_sub(self,ref,status='active',price='price_QA123',qty=1):
        return {'id':'sub_QA123','customer':'cus_QA123','status':status,'metadata':{'brandx_intent':ref},
                'items':{'data':[{'price':{'id':price},'quantity':qty,'current_period_end':self.base+3600}]}}

    def stripe_invoice(self,ref,amount=1200,end=None,metadata=True):
        details={'subscription':'sub_QA123','metadata':{'brandx_intent':ref} if metadata else {}}
        return {'id':'in_QA456','customer':'cus_QA123','status':'paid','amount_paid':amount,
                'parent':{'subscription_details':details},
                'lines':{'data':[{'pricing':{'price_details':{'price':'price_QA123'}},'quantity':1,
                                  'period':{'end':end or self.base+3600}}]}}

    def rp_event(self,ref,kind='subscription.activated',active=True,price='plan_QA123',ts=10,charge=False):
        self.seq+=1;cfg=razorpay.config()
        payload={'subscription':{'entity':{'id':'sub_RPqa','status':'active' if active else 'cancelled',
          'notes':{'brandx_intent':ref},'plan_id':price,'quantity':1,'total_count':12,'current_end':self.base+3600}}}
        if charge:payload['payment']={'entity':{'status':'captured','id':'pay_QA456','invoice_id':'inv_QA456','amount':1200}}
        body=json.dumps({'account_id':cfg['account'],'event':kind,'created_at':self.base+ts,'payload':payload}).encode()
        signature=hmac.new(cfg['hook'].encode(),body,hashlib.sha256).hexdigest()
        razorpay.event(self.store,cfg,body,signature,f'evt_razorpay_qa{self.seq}')

    def grant(self,tenant='brandx'):
        with self.store.tx() as c:return entitlements.project(c,tenant)

    def test_stripe_test_intent_cannot_be_bound_by_live_event(self):
        ref=self.checkout()
        self.stripe_event('customer.subscription.updated',self.stripe_sub(ref),is_live=True)
        self.assertIsNone(billing.summary(self.store,'brandx')['subscription'])
        self.assertIsNone(self.grant())

    def test_stripe_paid_period_before_activation_cancels_conservatively(self):
        ref=self.checkout()
        self.stripe_event('invoice.paid',self.stripe_invoice(ref),ts=9)
        self.assertIsNone(self.grant())
        self.stripe_event('customer.subscription.updated',self.stripe_sub(ref))
        self.assertEqual(self.grant()['provider'],'stripe')
        self.assertIsNone(self.grant('second'))
        # Same timestamp active delivery cannot override a restrictive state.
        self.stripe_event('customer.subscription.updated',self.stripe_sub(ref,'past_due'),ts=12)
        self.stripe_event('customer.subscription.updated',self.stripe_sub(ref),ts=12)
        self.assertIsNone(self.grant())
        self.stripe_event('customer.subscription.deleted',self.stripe_sub(ref,'canceled','price_Mutated'),ts=14)
        self.assertEqual(billing.summary(self.store,'brandx')['subscription']['status'],'canceled')
        self.stripe_event('customer.subscription.updated',self.stripe_sub(ref),ts=15)
        self.assertIsNone(self.grant())

    def test_requires_matching_current_paid_period_and_price_changes_revoke_access(self):
        ref=self.checkout()
        self.stripe_event('customer.subscription.updated',self.stripe_sub(ref))
        self.assertIsNone(self.grant())
        self.stripe_event('invoice.paid',self.stripe_invoice(ref,amount=0))
        self.assertIsNone(self.grant())
        self.stripe_event('invoice.paid',self.stripe_invoice(ref,end=self.base+1800))
        self.assertIsNone(self.grant())
        self.stripe_event('invoice.paid',self.stripe_invoice(ref,metadata=False))
        self.assertEqual(self.grant()['provider'],'stripe')
        self.stripe_event('customer.subscription.updated',self.stripe_sub(ref,qty=2),ts=12)
        self.assertEqual(billing.summary(self.store,'brandx')['subscription']['status'],'review')
        self.assertIsNone(self.grant())

    def test_razorpay_charge_needed_when_gate_enabled(self):
        ref=self.checkout(stripe=False)
        self.rp_event(ref)
        self.assertIsNone(self.grant())
        self.rp_event(ref,kind='subscription.charged',charge=True,ts=11)
        self.assertEqual(self.grant()['provider'],'razorpay')
        self.rp_event(ref,kind='subscription.updated',price='plan_Changed',ts=12)
        self.assertIsNone(self.grant())
        self.assertEqual(razorpay.summary(self.store,'brandx')['subscription']['status'],'review')
        self.rp_event(ref,kind='subscription.cancelled',price='plan_Changed',ts=12,active=False)
        self.assertEqual(razorpay.summary(self.store,'brandx')['subscription']['status'],'canceled')

    def test_no_unpaid_swap_and_explicit_no_charge_on_summary(self):
        values=('Agent','operations','staff','neutral','robot','wa_replaced',None,0)
        with self.store.tx(True) as c:
            aid=c.execute("SELECT id FROM agents WHERE tenant='brandx' LIMIT 1").fetchone()['id']
            with self.assertRaises(Failure) as e:entitlements.limit_agent_change(c,'brandx',aid,values)
            self.assertEqual(e.exception.status,402)
        self.assertIsNone(billing.summary(self.store,'brandx')['subscription'])
        self.assertIsNone(razorpay.summary(self.store,'brandx')['subscription'])

if __name__=='__main__':unittest.main()
