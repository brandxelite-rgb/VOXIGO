import os,shutil,subprocess,tempfile,unittest
from html.parser import HTMLParser
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

class PortalStructure(HTMLParser):
    def __init__(self):
        super().__init__();self.ids=[];self.scripts=[];self.user_paths=[]
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if 'id' in a:self.ids.append(a['id'])
        if tag=='script' and a.get('src'):self.scripts.append(a['src'])
        if tag=='button' and a.get('data-view'):self.user_paths.append(a['data-view'])

class DeliveryChecks(unittest.TestCase):
    def test_studio_navigation_and_static_assets_consistent(self):
        p=PortalStructure();p.feed((ROOT/'web/studio.html').read_text())
        self.assertEqual(len(set(p.ids)),len(p.ids),'duplicate element IDs')
        self.assertGreaterEqual(len(p.user_paths),10)
        for x in p.user_paths:self.assertIn('view-'+x,p.ids)
        for source in p.scripts:self.assertTrue((ROOT/'web'/source.lstrip('/')).is_file(),source)
        for form in ('access','photo-studio','video-studio','full-checkout','builder-models','skill-run'):
            self.assertIn(form,p.ids)
    def test_server_script_rebuilds_before_preflight_without_spawning_live_profiles(self):
        with tempfile.TemporaryDirectory() as temp:
            d=Path(temp);(d/'deploy').mkdir();(d/'bin').mkdir()
            shutil.copy(ROOT/'deploy/start-private.sh',d/'deploy/start-private.sh')
            shutil.copy(ROOT/'deploy/evidence.example.json',d/'deploy/evidence.example.json')
            for n in ('.env.release','.env.identity'):(d/n).write_text('# synthetic fixture\n')
            shim=d/'bin/docker'
            shim.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$DOCKER_TEST_LOG"\n');shim.chmod(0o755)
            log=d/'calls.txt'
            subprocess.run(['sh',str(d/'deploy/start-private.sh')],check=True,
                env={**os.environ,'PATH':str(d/'bin')+os.pathsep+os.environ['PATH'],'DOCKER_TEST_LOG':str(log)},
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            stages=log.read_text().splitlines()
            self.assertEqual(len(stages),4)
            self.assertIn('config --quiet',stages[0]);self.assertIn('build portal tasks',stages[1])
            self.assertIn('release.py check',stages[2]);self.assertIn('up -d portal tasks identity edge',stages[3])
            self.assertFalse(any('live-send' in s or 'sender' in s for s in stages))
