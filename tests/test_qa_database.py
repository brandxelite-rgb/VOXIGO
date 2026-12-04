import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from core import Failure, Store, uid, utc
from features import notifications
from release import ReleaseSaaS, backup_sqlite
from tasks import CompanySaaS

ALPHA='alpha-company'
BETA='beta-company'


class DatabaseQA(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db=Path(self.tmp.name)/'release.sqlite3'
        self.s=CompanySaaS(self.db)
        for tenant in (ALPHA,BETA):
            self.s.bootstrap(tenant,tenant,tenant*3)

    def _agent(self,tenant):
        return next(a for a in self.s.snapshot(tenant)['agents'] if a['role']=='sales')

    def _schedule(self, aid, tenant=ALPHA, kind='reminder'):
        return self.s.create_job(tenant,{'agent':aid,'kind':kind,'title':'Check database','input':'hello'})['id']

    def test_rebound_disabled_and_suspended_ingress_rejected_with_stale_lookup(self):
        old_number='100001'
        new_number='100002'
        self.s.allow_channel(ALPHA,'whatsapp',old_number)
        self.s.allow_channel(ALPHA,'whatsapp',new_number)
        a=self._agent(ALPHA)
        self.s.save_agent(ALPHA,{'name':'sales','role':'sales','whatsapp_id':old_number},a['id'])
        stale=self.s.agent('whatsapp',old_number)
        self.s.save_agent(ALPHA,{'name':'sales','role':'sales','whatsapp_id':new_number},a['id'])
        self.assertFalse(self.s.inbound(stale,'whatsapp','old-number','12345','old binding')['accepted'])
        stale=self.s.agent('whatsapp',new_number)
        self.s.save_agent(ALPHA,{'name':'sales','role':'sales','whatsapp_id':new_number,'audience':'staff'},a['id'])
        self.assertFalse(self.s.inbound(stale,'whatsapp','old-audience','12345','not allowed')['accepted'])
        self.s.contact(ALPHA,{'contact':'+11234567890','level':'staff'})
        self.assertTrue(self.s.inbound(stale,'whatsapp','staff','11234567890','allowed')['accepted'])
        self.s.lock(ALPHA,True)
        self.assertFalse(self.s.inbound(stale,'whatsapp','locked','11234567890','locked')['accepted'])
        self.s.lock(ALPHA,False)
        self.s.save_agent(ALPHA,{'name':'sales','role':'sales','whatsapp_id':new_number,'enabled':False},a['id'])
        self.assertFalse(self.s.inbound(stale,'whatsapp','disabled','11234567890','disabled')['accepted'])
        self.assertEqual(len(self.s.snapshot(ALPHA)['leads']),1)
        self.assertFalse(self.s.snapshot(BETA)['leads'])

    def test_expired_notes_cannot_be_reactivated_and_do_not_block_new_notes(self):
        a=self._agent(ALPHA)['id']
        start=utc()
        with patch('v2.utc',return_value=start):
            for i in range(100):
                saved=self.s.save_note(ALPHA,a,{'title':f'Old {i}','body':'expiring role note','days':1})
            with self.assertRaises(Failure): self.s.save_note(ALPHA,a,{'title':'Too many','body':'blocked','days':0})
        with patch('v2.utc',return_value=start+86400):
            self.assertEqual(self.s.notes(ALPHA,a),[])
            with self.assertRaises(Failure) as expired:
                self.s.save_note(ALPHA,a,{'id':saved['id'],'title':'Revive','body':'not allowed','days':1})
            self.assertEqual(expired.exception.status,404)
            self.s.save_note(ALPHA,a,{'title':'Current','body':'fresh','days':0})
            self.assertEqual([n['title'] for n in self.s.notes(ALPHA,a)],['Current'])
            with self.s.tx() as c:
                self.assertEqual(c.execute('SELECT COUNT(*) FROM notes WHERE tenant=? AND agent=?',(ALPHA,a)).fetchone()[0],1)

    def test_expired_leases_and_suspend_resume_do_not_commit_stale_results(self):
        a=self._agent(ALPHA)['id']
        i=self._schedule(a)
        with ThreadPoolExecutor(2) as executor:
            claims=list(executor.map(lambda _:self.s.claim_job(),[0,1]))
        first,= [x for x in claims if x]
        with self.s.tx(True) as c:c.execute('UPDATE jobs SET lease_end=? WHERE id=?',(utc(),i))
        self.assertFalse(self.s.finish_job(first,True,'expired before another worker claimed'))
        second=self.s.claim_job()
        self.assertIsNotNone(second)
        self.assertNotEqual(first['lease'],second['lease'])
        self.s.lock(ALPHA,True)
        self.assertIsNone(self.s.claim_job())
        self.s.lock(ALPHA,False)
        third=self.s.claim_job()
        self.assertFalse(self.s.finish_job(second,True,'stale after suspension'))
        self.s.save_agent(ALPHA,{'name':'paused','role':'sales','enabled':False},a)
        self.assertFalse(self.s.finish_job(third,True,'disabled during run'))
        self.assertIsNone(self.s.claim_job())
        self.s.save_agent(ALPHA,{'name':'active','role':'sales','enabled':True},a)
        final=self.s.claim_job()
        self.assertTrue(self.s.finish_job(final,True,'correct result'))
        self.assertFalse(self.s.finish_job(final,True,'duplicate result'))
        self.assertEqual([r['result'] for r in self.s.list_jobs(ALPHA)[0]['runs']],['correct result'])

    def test_large_structured_job_output_retains_parseable_truncation_metadata(self):
        a=self._agent(ALPHA)['id']
        i=self._schedule(a,kind='classify')
        claimed=self.s.claim_job()
        raw=json.dumps({'message':'quoted \\'*2000})
        self.assertTrue(self.s.finish_job(claimed,True,raw))
        saved=self.s.list_jobs(ALPHA)[0]['runs'][0]['result']
        self.assertTrue(json.loads(saved)['truncated'])
        self.assertLessEqual(len(saved),3000)

    def test_upgrade_from_base_schema_is_idempotent_and_backup_restores(self):
        path=Path(self.tmp.name)/'old.sqlite3'
        old=Store(path)
        old.bootstrap(ALPHA,'Legacy company','legacy key with enough characters')
        a=next(x for x in old.snapshot(ALPHA)['agents'] if x['role']=='sales')['id']
        prior=old.demo(ALPHA,a,{'message':'Existing record'})['lead']
        upgraded=ReleaseSaaS(path)
        notifications.init(upgraded)
        self.assertEqual(upgraded.snapshot(ALPHA)['leads'][0]['id'],prior)
        i=upgraded.create_job(ALPHA,{'agent':a,'kind':'reminder','title':'new work','input':'headings'})['id']
        self.assertTrue(upgraded.run_one())
        self.assertEqual(notifications.tick(upgraded),1)
        notifications.init(ReleaseSaaS(path))
        self.assertEqual(notifications.tick(upgraded),0)
        restored=Path(self.tmp.name)/'restore.sqlite3'
        backup_sqlite(path,restored)
        recovered=ReleaseSaaS(restored)
        notifications.init(recovered)
        self.assertEqual(recovered.list_jobs(ALPHA)[0]['id'],i)
        self.assertEqual(notifications.inbox(recovered,ALPHA)['unread'],1)
        with sqlite3.connect(restored) as c:
            self.assertEqual(c.execute('PRAGMA integrity_check').fetchone(),('ok',))
            self.assertEqual(c.execute('PRAGMA foreign_key_check').fetchall(),[])


if __name__=='__main__':
    unittest.main()
