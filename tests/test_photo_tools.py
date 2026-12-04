import base64
import io
import random
import tempfile
import unittest
from pathlib import Path

from core import Failure
from features import photo_tools as p
from release import ReleaseSaaS
try:
    from PIL import Image,PngImagePlugin
except ImportError:
    Image=None

@unittest.skipIf(Image is None,'Pillow not installed')
class PhotoToolsTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory()
        self.store=ReleaseSaaS(Path(self.t.name)/'photos.sqlite3')
        self.store.bootstrap('brandx','Brandx','a'*32)
        self.store.bootstrap('clover','Clover','b'*32)
        p.init(self.store)
        self.a,self.alt=[x['id'] for x in self.store.snapshot('brandx')['agents'][:2]]
        self.b=self.store.snapshot('clover')['agents'][0]['id']
    def tearDown(self):
        self.t.cleanup()
    def image(self,size=(9,6),alpha=255,noise=False):
        stream=io.BytesIO()
        if noise:
            im=Image.frombytes('RGB',size,random.Random(2026).randbytes(size[0]*size[1]*3))
        else:
            im=Image.new('RGBA',size,(40,60,80,alpha))
        with im:
            details=PngImagePlugin.PngInfo()
            details.add_text('PrivateNote','should not survive export')
            im.save(stream,format='PNG',pnginfo=details)
        return stream.getvalue()
    def upload(self,blob,agent=None):
        a=agent or self.a
        d=p.begin(self.store,'brandx',{'agent':a,'mime':'image/png','bytes':len(blob)})
        self.assertEqual(d['chunk_bytes'],p.MAX_CHUNK)
        for off in range(0,len(blob),p.MAX_CHUNK):
            p.add_chunk(self.store,'brandx',{'agent':a,'id':d['id'],'offset':off,
                        'data':base64.b64encode(blob[off:off+p.MAX_CHUNK]).decode()})
        self.assertEqual(p.seal(self.store,'brandx',{'agent':a,'id':d['id']})['state'],'ready')
        return d['id']
    def job(self,source,ops,fmt='png'):
        job=p.queue(self.store,'brandx',{'agent':self.a,'asset':source,'operations':ops,'format':fmt})
        self.assertTrue(p.run_one(self.store))
        return next(x for x in p.dashboard(self.store,'brandx',self.a)['jobs'] if x['id']==job['id'])
    def test_actual_multi_chunk_crop_rotate_resize_and_strip_metadata(self):
        original=self.image((400,350),noise=True)
        self.assertGreater(len(original),p.MAX_CHUNK)
        source=self.upload(original)
        job=self.job(source,[{'type':'crop','x':10,'y':20,'width':30,'height':20},
                             {'type':'rotate','degrees':90},{'type':'resize','width':16,'height':24},
                             {'type':'brightness','factor':1.2},{'type':'contrast','factor':0.7}])
        self.assertEqual(job['state'],'ready',job.get('error'))
        mime,output=p.download(self.store,'brandx',self.a,job['output'])
        self.assertEqual(mime,'image/png')
        with Image.open(io.BytesIO(output)) as photo:
            self.assertEqual(photo.size,(16,24));self.assertNotIn('PrivateNote',photo.info)
    def test_jpeg_transparency_is_white_and_no_metadata(self):
        j=self.job(self.upload(self.image(alpha=0)),[{'type':'convert'}],'jpeg')
        mime,output=p.download(self.store,'brandx',self.a,j['output'])
        self.assertEqual(mime,'image/jpeg')
        with Image.open(io.BytesIO(output)) as photo:
            self.assertEqual(photo.getpixel((0,0)),(255,255,255))
            self.assertNotIn('exif',photo.info)
            self.assertNotIn('PrivateNote',photo.info)
    def test_agent_tenant_and_offset_boundaries(self):
        blob=self.image()
        i=p.begin(self.store,'brandx',{'agent':self.a,'mime':'image/png','bytes':len(blob)})['id']
        data=base64.b64encode(blob).decode()
        for t,a,o in (('brandx',self.alt,0),('clover',self.b,0),('brandx',self.a,1)):
            with self.subTest(t=t,a=a,o=o),self.assertRaises(Failure):
                p.add_chunk(self.store,t,{'agent':a,'id':i,'offset':o,'data':data})
        with self.assertRaises(Failure):
            p.seal(self.store,'brandx',{'agent':self.a,'id':i})
        p.add_chunk(self.store,'brandx',{'agent':self.a,'id':i,'offset':0,'data':data})
        p.seal(self.store,'brandx',{'agent':self.a,'id':i})
        with self.assertRaises(Failure):
            p.download(self.store,'brandx',self.a,i)
        ready=self.job(i,[{'type':'convert'}])['output']
        with self.assertRaises(Failure):
            p.download(self.store,'clover',self.b,ready)
    def test_dimension_oversize_bad_crop_and_removal(self):
        bad=self.job(self.upload(self.image((p.MAX_DIM+1,1))),[{'type':'convert'}])
        self.assertEqual(bad['state'],'failed')
        self.assertIn('dimensions',bad['error'])
        source=self.upload(self.image())
        bad=self.job(source,[{'type':'crop','x':8,'y':2,'width':6,'height':4}])
        self.assertEqual(bad['state'],'failed')
        self.assertIn('outside',bad['error'])
        self.assertTrue(p.remove(self.store,'brandx',{'agent':self.a,'id':source})['deleted'])
        self.assertNotIn(source,[a['id'] for a in p.dashboard(self.store,'brandx',self.a)['assets']])
    def test_invalid_payloads_and_suspended_queue(self):
        with self.assertRaises(Failure):
            p.begin(self.store,'brandx',{'agent':self.a,'mime':'image/svg+xml','bytes':100})
        with self.assertRaises(Failure):
            p.begin(self.store,'brandx',{'agent':self.a,'mime':'image/png','bytes':p.MAX_BYTES+1})
        with self.assertRaises(Failure):
            p.validate_ops([{'type':'rotate','degrees':17}])
        with self.assertRaises(Failure):
            p.validate_ops([{'type':'brightness','factor':float('inf')}])
        i=self.upload(self.image())
        p.queue(self.store,'brandx',{'agent':self.a,'asset':i,'operations':[{'type':'convert'}],'format':'png'})
        self.store.lock('brandx',True)
        self.assertFalse(p.run_one(self.store))
        self.store.lock('brandx',False)
        self.assertTrue(p.run_one(self.store))
