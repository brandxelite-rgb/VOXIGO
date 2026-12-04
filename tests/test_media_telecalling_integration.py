import json,os,tempfile,threading,unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request,urlopen
from unittest.mock import patch
from features import router,skill_telecalling
from release import ReleaseSaaS
import app

class MediaTelecallingIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'BRANDX_RELEASE_MODE':'0','BRANDX_ENFORCE_PLAN_LIMITS':'0',
                  'BRANDX_ENABLE_VIDEO_TOOLS':'0','VOICE_ENABLED':'0'})
        self.env.start();self.s=app.STORE=ReleaseSaaS(Path(self.tmp.name)/'release.db')
        router.init(self.s);self.key='x'*32;self.s.bootstrap('brandx','Brandx',self.key);self.s.bootstrap('other','Other','z'*32)
        self.roles={a['role']:a['id'] for a in self.s.snapshot('brandx')['agents']}
        self.h=ThreadingHTTPServer(('127.0.0.1',0),app.Handler);self.th=threading.Thread(target=self.h.serve_forever,daemon=True)
        self.th.start();self.base='http://127.0.0.1:'+str(self.h.server_port)
    def tearDown(self):
        self.h.shutdown();self.h.server_close();self.th.join();self.env.stop();self.tmp.cleanup()
    def call(self,path,d=None,key=None):
        q=Request(self.base+path,json.dumps(d).encode() if d is not None else None,
                  {'Content-Type':'application/json','Authorization':'Bearer '+(key or self.key)})
        try:
            with urlopen(q,timeout=4) as x:
                raw=x.read();return x.status,json.loads(raw) if x.headers.get_content_type()=='application/json' else raw
        except HTTPError as e:return e.code,json.loads(e.read())
    def test_media_routes_and_studio_assets_are_wired(self):
        self.assertIn(b'Media Studio',self.call('/studio')[1]);self.assertIn(b'function mediaStudioView',self.call('/media-studio.js')[1])
        arg='?agent='+self.roles['creative']
        self.assertEqual(self.call('/api/full/photo'+arg)[0],200)
        self.assertEqual(self.call('/api/full/photo'+arg,key='z'*32)[0],404)
        self.assertEqual(self.call('/api/full/video')[1]['jobs'],[])
        self.assertEqual(self.call('/api/full/video',{'agent':self.roles['creative']})[0],503)
    def test_telecalling_registry_enforces_role_and_does_not_dial(self):
        name='call_consent_check';example=skill_telecalling.SKILLS[name]['example']
        r=self.call('/api/full/skills')[1]
        self.assertEqual(len(r['skills']),50);self.assertIn(name,r['defaults']['reception']);self.assertNotIn(name,r['defaults']['finance'])
        d={'agent':self.roles['reception'],'skill':name,'input':json.dumps(example)}
        self.assertEqual(self.call('/api/full/skills/run',d)[0],200)
        self.assertEqual(self.call('/api/full/skills/run',{**d,'agent':self.roles['finance']})[0],403)
        with self.s.tx() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM audio_callbacks').fetchone()[0],0)
