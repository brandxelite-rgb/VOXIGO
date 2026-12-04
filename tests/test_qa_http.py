import io,json,tempfile,sqlite3,threading,unittest
from datetime import date
from email.message import Message
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request,urlopen
from unittest.mock import patch

import app
from core import Failure
from features import router
from release import ReleaseSaaS
from sales_gate import REQUIRED,evidence_errors

class RequestBoundary(unittest.TestCase):
    def test_invalid_request_framing_rejected_without_socket_side_effects(self):
        h=app.Handler.__new__(app.Handler);h.headers=Message();h.rfile=io.BytesIO(b'{}')
        h.headers['Content-Length']='2';h.headers['Content-Length']='3'
        with self.assertRaises(Failure) as e:h.body()
        self.assertEqual(e.exception.status,400);self.assertEqual(h.rfile.tell(),0)
        h.headers=Message();h.headers['Content-Length']='9'
        with self.assertRaises(Failure) as e:h.body()
        self.assertEqual(e.exception.status,400)
    def test_nonfinite_numbers_rejected(self):
        h=app.Handler.__new__(app.Handler)
        with self.assertRaises(ValueError):h.json_body(b'{"amount":NaN}')
    def test_gate_does_not_accept_a_different_release(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'approved.json'
            p.write_text(json.dumps({'environment':'production','release':'brandx-old','checks':{
                 k:{'result':'pass','reviewer':'synthetic', 'evidence':'synthetic', 'date':date.today().isoformat()}
                 for k in REQUIRED}}))
            with patch.dict('os.environ',{'BRANDX_RELEASE_ID':'brandx-new'}):
                self.assertIn('Launch evidence belongs to another release',evidence_errors(p))

class ServerErrorRecovery(unittest.TestCase):
    def test_storage_error_is_generic_and_next_health_check_works(self):
        with tempfile.TemporaryDirectory() as d,patch.dict('os.environ',{'BRANDX_RELEASE_MODE':'0','BRANDX_ENFORCE_PLAN_LIMITS':'0'}):
            store=app.STORE=ReleaseSaaS(Path(d)/'qa.db');router.init(store);token='test_'+('a'*30)
            store.bootstrap('qa-company','QA company',token)
            h=ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
            t=threading.Thread(target=h.serve_forever,daemon=True);t.start()
            base='http://127.0.0.1:'+str(h.server_port)
            try:
                q=Request(base+'/api/workspace',headers={'Authorization':'Bearer '+token})
                with patch.object(store,'snapshot',side_effect=sqlite3.OperationalError('private detail')):
                    with self.assertRaises(HTTPError) as e:urlopen(q,timeout=3)
                    self.assertEqual(e.exception.code,503)
                    self.assertNotIn(b'private detail',e.exception.read())
                with urlopen(base+'/ready',timeout=3) as r:self.assertTrue(json.load(r)['ready'])
            finally:
                h.shutdown();h.server_close();t.join()
