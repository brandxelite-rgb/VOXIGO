import tempfile, unittest
from pathlib import Path
from core import Store, Failure
from machine import command

class Extended(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.s=Store(Path(self.temp.name)/'x.db')
        self.s.bootstrap('brandx','Brandx','a'*32)
        self.s.bootstrap('other','Other','b'*32)
        self.a,self.b=[x['id'] for x in self.s.snapshot('brandx')['agents'][:2]]
    def tearDown(self): self.temp.cleanup()
    def test_agent_files_are_separate(self):
        self.s.save_file('brandx',self.a,{'filename':'brief.md','content':'hello'})
        self.assertEqual(self.s.workspace('brandx',self.a)['files'][0]['content'],'hello')
        self.assertEqual(self.s.workspace('brandx',self.b)['files'],[])
        with self.assertRaises(Failure):self.s.workspace('other',self.a)
        with self.assertRaises(Failure):self.s.save_file('brandx',self.a,{'filename':'../secret.txt','content':'no'})
    def test_training_drafts_and_version_publication(self):
        original=self.s.add_skill('brandx',self.a,{'title':'Greeting','instruction':'Say hello','example':'Hello!'})
        replacement=self.s.add_skill('brandx',self.a,{'title':'Greeting','instruction':'Say welcome'})
        self.assertTrue(all(x['status']=='draft' for x in self.s.workspace('brandx',self.a)['skills']))
        with self.assertRaises(Failure):self.s.publish_skill('brandx',self.b,original,True)
        self.s.publish_skill('brandx',self.a,original,True)
        self.s.publish_skill('brandx',self.a,replacement,True)
        states={x['id']:x['status'] for x in self.s.workspace('brandx',self.a)['skills']}
        self.assertEqual(states,{original:'archived',replacement:'published'})
    def test_machine_isolation_arguments_and_identity(self):
        a=command('brandx',self.a,'start'); b=command('brandx',self.b,'start')
        self.assertIn('--read-only',a); self.assertIn('--cap-drop',a)
        self.assertEqual(a[a.index('--network')+1],'none')
        self.assertNotEqual(a[a.index('--mount')+1],b[b.index('--mount')+1])
        with self.assertRaises(ValueError):command('brandx','--privileged','start')
