import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from core import Failure
from features import notifications
from tasks import CompanySaaS


class Handler:
    def __init__(self, tenant='company-a', payload=None, owner=True):
        self.tenant=tenant
        self.payload=payload
        self.owner=owner
        self.response=None

    def auth(self, owner=False):
        if owner and not self.owner:
            raise Failure('Owner access required',403)
        return {'tenant':self.tenant}

    def body(self):
        return json.dumps(self.payload).encode()

    def json_body(self, raw):
        return json.loads(raw)

    def reply(self, status=200, data=None):
        self.response=(status,data)


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store=CompanySaaS(Path(self.tmp.name)/'notify.db')
        self.store.bootstrap('company-a','Company A','a'*32)
        self.store.bootstrap('company-b','Company B','b'*32)
        self.a=[x['id'] for x in self.store.snapshot('company-a')['agents']]
        self.b=self.store.snapshot('company-b')['agents'][0]['id']

    def job(self, tenant, agent, kind='reminder', title='Check inbox', result='confidential result'):
        self.store.create_job(tenant,{'agent':agent,'kind':kind,'title':title,'input':result})
        self.assertTrue(self.store.run_one())

    def test_durable_concurrent_dedup_and_tenant_privacy(self):
        notifications.init(self.store)
        self.job('company-a',self.a[0])
        self.job('company-b',self.b,title='Company B task')
        with ThreadPoolExecutor(2) as pool:
            counts=list(pool.map(lambda _:notifications.tick(self.store),range(2)))
        self.assertEqual(sum(counts),2)
        notifications.init(self.store)  # server restarts do not reset the cursor
        self.assertEqual(notifications.tick(self.store),0)
        for tenant, aid in [('company-a',self.a[0]),('company-b',self.b)]:
            data=notifications.inbox(self.store,tenant)
            self.assertEqual(data['unread'],1)
            self.assertEqual(len(data['notifications']),1)
            row=data['notifications'][0]
            self.assertEqual(row['agent'],aid)
            self.assertEqual(row['title'],'Reminder due')
            self.assertNotIn('confidential result',row['message'])
        a=notifications.inbox(self.store,'company-a')['notifications'][0]['id']
        with self.assertRaises(Failure) as denied:
            notifications.acknowledge(self.store,'company-b',a)
        self.assertEqual(denied.exception.status,404)
        notifications.acknowledge(self.store,'company-a',a)
        notifications.acknowledge(self.store,'company-a',a)
        self.assertEqual(notifications.inbox(self.store,'company-a')['unread'],0)

    def test_preference_overrides_failure_notification_and_catchup(self):
        notifications.init(self.store)
        notifications.write_settings(self.store,'company-a',{'agent':self.a[0],'job_success':False})
        self.job('company-a',self.a[0])
        self.job('company-a',self.a[0],kind='classify')
        self.job('company-a',self.a[1])
        self.assertEqual(notifications.tick(self.store,batch_size=1),0)
        self.assertEqual(notifications.tick(self.store,batch_size=1),1)
        self.assertEqual(notifications.tick(self.store,batch_size=1),1)
        notifications.write_settings(self.store,'company-a',{'enabled':False})
        self.job('company-a',self.a[1])
        self.assertEqual(notifications.tick(self.store),0)
        notifications.write_settings(self.store,'company-a',{'enabled':True})
        self.assertEqual(notifications.tick(self.store),0)
        data=notifications.inbox(self.store,'company-a')['notifications']
        self.assertEqual({row['kind'] for row in data},{'job_success','job_failure'})

    def test_route_owner_scope_validation_and_no_historic_backfill(self):
        self.job('company-a',self.a[0])
        notifications.init(self.store)
        self.assertEqual(notifications.tick(self.store),0)
        h=Handler()
        self.assertFalse(notifications.route(h,self.store,'GET','/api/full/other'))
        self.assertTrue(notifications.route(h,self.store,'GET',notifications.BASE))
        self.assertEqual(h.response[1]['notifications'],[])
        with self.assertRaises(Failure):
            notifications.route(Handler(owner=False),self.store,'GET',notifications.BASE)
        with self.assertRaises(Failure):
            notifications.route(Handler(payload={'agent':self.b,'enabled':False}),self.store,'POST',notifications.BASE+'/settings')
        with self.assertRaises(Failure):
            notifications.route(Handler(payload={'enabled':0}),self.store,'POST',notifications.BASE+'/settings')
        h=Handler(payload={'enabled':False})
        self.assertTrue(notifications.route(h,self.store,'POST',notifications.BASE+'/settings'))
        self.assertFalse(h.response[1]['settings']['enabled'])


if __name__=='__main__':
    unittest.main()
