import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from core import Failure
from features import models
from release import ReleaseSaaS

def sample(text='Approved draft'):
    return {'status':'completed','output':[{'type':'reasoning'},
      {'type':'message','role':'assistant','content':[{'type':'output_text','text':text}]}],
      'usage':{'input_tokens':17,'output_tokens':6}}

class ModelTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.store=ReleaseSaaS(Path(self.temp.name)/'db.sqlite3')
        for tenant,token in [('alpha','a'*32),('bravo','b'*32)]:
            self.store.bootstrap(tenant,tenant,token)
        self.agent_a=self.store.snapshot('alpha')['agents'][0]['id']
        self.agent_b=self.store.snapshot('bravo')['agents'][0]['id']
        self.settings={'OPENAI_API_KEY':'not-a-live-key','BRANDX_OPENAI_MODELS':'test-chat,test-code',
                       'BRANDX_OPENAI_AGENT_DAILY_REQUESTS':'5','BRANDX_OPENAI_TENANT_DAILY_REQUESTS':'5'}
        self.patch=patch.object(models,'settings',lambda key:self.settings.get(key,''))
        self.patch.start()
        models.init(self.store)
    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()
    def test_code_selection_budget_and_no_tools(self):
        models.set_profile(self.store,'alpha',self.agent_a,'test-chat','test-code',1)
        with patch.object(models,'_provider',return_value=sample()) as net:
            r=models.complete(self.store,'alpha',self.agent_a,'Create a harmless Python example',task='code')
            self.assertEqual(r['model'],'test-code')
            self.assertEqual(r['usage'],{'input_tokens':17,'output_tokens':6})
            payload=net.call_args.args[1]
            self.assertFalse(payload['store'])
            self.assertNotIn('tools',payload)
            self.assertEqual(payload['max_output_tokens'],2400)
            with self.assertRaises(Failure) as e:
                models.complete(self.store,'alpha',self.agent_a,'Second')
            self.assertEqual(e.exception.status,429)
            self.assertEqual(net.call_count,1)
        self.assertEqual(models.summary(self.store,'alpha')['usage']['requests'],1)
        self.assertEqual(models.summary(self.store,'bravo')['usage']['requests'],0)
    def test_profiles_cannot_cross_tenants_or_override_allowlist(self):
        with self.assertRaises(Failure) as e:
            models.set_profile(self.store,'alpha',self.agent_b,'test-chat','test-code',1)
        self.assertEqual(e.exception.status,404)
        with self.assertRaises(Failure):
            models.set_profile(self.store,'alpha',self.agent_a,'https://example.org/','test-code',1)
        models.set_profile(self.store,'alpha',self.agent_a,'test-chat','test-code',1)
        self.settings['BRANDX_OPENAI_MODELS']='test-chat'
        with patch.object(models,'_provider') as provider:
            with self.assertRaises(Failure) as e:
                models.complete(self.store,'alpha',self.agent_a,'Hey',task='code')
            self.assertEqual(e.exception.status,409)
            provider.assert_not_called()
    def test_unknown_failure_reserves_attempt_without_logging_prompt(self):
        self.settings['BRANDX_OPENAI_TENANT_DAILY_REQUESTS']='1'
        with patch.object(models,'_provider',side_effect=Failure('Unavailable',502)) as net:
            with self.assertRaises(Failure):
                models.complete(self.store,'alpha',self.agent_a,'Private text never persisted')
            other=self.store.snapshot('alpha')['agents'][1]['id']
            with self.assertRaises(Failure) as e:
                models.complete(self.store,'alpha',other,'Try again')
            self.assertEqual(e.exception.status,429)
            self.assertEqual(net.call_count,1)
        with self.store.tx() as db:
            row=dict(db.execute('SELECT * FROM model_usage WHERE tenant=?',('alpha',)).fetchone())
            self.assertEqual(row['status'],'failed')
            self.assertNotIn('Private text',str(row))
    def test_memory_is_optional_and_disabled_without_key(self):
        self.store.save_note('alpha',self.agent_a,{'title':'Examples','body':'Private catalog example','days':0})
        with patch.object(models,'_provider',return_value=sample()) as net:
            models.complete(self.store,'alpha',self.agent_a,'Where is my catalog?',memory=False)
            self.assertNotIn('Private catalog example',str(net.call_args.args[1]))
            models.complete(self.store,'alpha',self.agent_a,'Where is my catalog?',memory=True)
            self.assertIn('Private catalog example',str(net.call_args.args[1]))
            self.settings['OPENAI_API_KEY']=''
            with self.assertRaises(Failure) as e:
                models.complete(self.store,'alpha',self.agent_a,'Hello')
            self.assertEqual(e.exception.status,503)
            self.assertEqual(net.call_count,2)
