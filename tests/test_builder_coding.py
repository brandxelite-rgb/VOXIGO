import io
import json
import subprocess
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from urllib.request import Request, urlopen
from unittest.mock import patch

from core import Failure
from features import coding
from release import ReleaseSaaS


class CodingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)
        self.store=ReleaseSaaS(self.path/"testing.db")
        self.store.bootstrap("brandx","Brandx","A"*32)
        self.store.bootstrap("other","Other","B"*32)
        coding.init(self.store)
        self.agent=self.store.snapshot("brandx")["agents"][0]["id"]
        self.project=coding.project_create(self.store,"brandx",
            {"name":"Product Tracker","agent":self.agent,"template":"leads"})["id"]

    def tearDown(self):
        self.temp.cleanup()

    def test_exported_app_runs_frontend_and_persistent_backend(self):
        folder=self.path/"project"
        with zipfile.ZipFile(io.BytesIO(coding.archive(self.store,"brandx",self.project))) as z:
            self.assertIn("web/app.js",z.namelist())
            z.extractall(folder)
        with subprocess.Popen([sys.executable,"server.py","--port","0"],cwd=folder,stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL,text=True) as process:
            try:
                target=process.stdout.readline().strip()
                self.assertTrue(target.startswith("http://127.0.0.1:"))
                with urlopen(target+"/",timeout=4) as r:
                    self.assertIn(b"/app.js",r.read())
                def api(path,payload=None):
                    req=Request(target+path,data=json.dumps(payload).encode() if payload is not None else None,
                                headers={"Content-Type":"application/json"})
                    with urlopen(req,timeout=4) as r:
                        return json.loads(r.read())
                self.assertEqual(api("/api/config")["record"],"Lead")
                item=api("/api/items",{"title":"Demo lead","details":"offline test"})["id"]
                api(f"/api/items/{item}/status",{"status":"Qualified"})
                self.assertEqual(api("/api/items")["items"][0]["status"],"Qualified")
                self.assertTrue((folder/"project.sqlite3").exists())
                api(f"/api/items/{item}/delete",{})
                self.assertEqual(api("/api/items")["items"],[])
            finally:
                process.terminate()

    def test_cross_tenant_scope_and_invalid_paths(self):
        with self.assertRaises(Failure): coding.archive(self.store,"other",self.project)
        self.assertEqual(coding.projects(self.store,"other")["projects"],[])
        for path in ("../secret.txt",".env","/root/a.py","dir\\file.py","NUL.txt","secret.pem","a./z.py"):
            with self.assertRaises(Failure):
                coding.edit(self.store,"brandx",{"project":self.project,"version":1,"changes":[{"path":path,"content":"x"}]})
        with self.assertRaises(Failure):
            coding.edit(self.store,"brandx",{"project":self.project,"version":1,"changes":[{"path":"SERVER.py/z.py","content":"x"}]})

    def test_model_changes_version_review_and_single_apply(self):
        calls=[]
        def fake(*args,**kwargs):
            calls.append((args,kwargs))
            return {"text":json.dumps([{"path":"README.md","content":"Updated only after approval."}])}
        adapter=types.ModuleType("features.models")
        adapter.complete=fake
        raw={"project":self.project,"version":1,"paths":["README.md"],"prompt":"Improve documentation"}
        with patch.dict(sys.modules,{"features.models":adapter}):
            with self.assertRaises(Failure): coding.proposal(self.store,"brandx",raw)
            prop=coding.proposal(self.store,"brandx",{**raw,"allow_provider":True})
        self.assertEqual(len(calls),1)
        self.assertNotIn("def main()",calls[0][0][3])
        loaded=coding.detail(self.store,"brandx",self.project)
        self.assertEqual(loaded["project"]["version"],1)
        self.assertEqual(loaded["proposals"][0]["status"],"pending")
        data={"project":self.project,"proposal":prop["proposal"],"version":1,"approved":True}
        for invalid in ({**data,"content_hash":"0"*64},{**data,"content_hash":prop["content_hash"],"approved":False}):
            with self.assertRaises(Failure): coding.apply(self.store,"brandx",invalid)
        data["content_hash"]=prop["content_hash"]
        self.assertEqual(coding.apply(self.store,"brandx",data)["version"],2)
        with self.assertRaises(Failure): coding.apply(self.store,"brandx",data)
        with zipfile.ZipFile(io.BytesIO(coding.archive(self.store,"brandx",self.project))) as z:
            self.assertEqual(z.read("README.md"),b"Updated only after approval.")

    def test_stale_model_proposal_is_never_applied(self):
        shim=types.ModuleType("features.models")
        shim.complete=lambda *_args,**_kwargs: {"text":json.dumps([{"path":"web/app.js","content":"// new code"}])}
        with patch.dict(sys.modules,{"features.models":shim}):
            proposed=coding.proposal(self.store,"brandx",{"project":self.project,"version":1,"prompt":"change","allow_provider":True})
        coding.edit(self.store,"brandx",{"project":self.project,"version":1,"changes":[{"path":"web/app.js","content":"// owner change"}]})
        with self.assertRaises(Failure) as m:
            coding.apply(self.store,"brandx",{"project":self.project,"proposal":proposed["proposal"],"content_hash":proposed["content_hash"],"version":1,"approved":True})
        self.assertEqual(m.exception.status,409)

if __name__=="__main__":
    unittest.main()
