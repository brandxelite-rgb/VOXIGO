import base64
import shutil
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import Failure
from features import workspace as ws
from release import ReleaseSaaS


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=ReleaseSaaS(Path(self.tmp.name)/"test.db")
        ws.init(self.store)
        self.store.bootstrap("brandx","Brandx","A"*32)
        self.store.bootstrap("other","Other","B"*32)
        self.a=self.store.snapshot("brandx")["agents"][0]["id"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_ssrf_dns_rejects_private_and_mixed_results(self):
        for url in ("http://example.com","https://user@business.com","https://web.internal","https://example.com:9000"):
            with self.assertRaises(Failure): ws.validate_url(url)
        with patch.object(socket,"getaddrinfo",return_value=[
            (2,1,6,"",("1.1.1.1",443)),(2,1,6,"",("169.254.169.254",443))]):
            with self.assertRaises(Failure): ws.public_address("something.example")
        with patch.object(socket,"getaddrinfo",return_value=[(2,1,6,"",("1.1.1.1",443))]):
            self.assertEqual(ws.public_address("something.example"),"1.1.1.1")

    def test_research_bounds_and_scope(self):
        with self.assertRaises(Failure):
            ws.enqueue(self.store,"other",{"agent":self.a,"kind":"research","url":"https://brandx.com"})
        job=ws.enqueue(self.store,"brandx",{"agent":self.a,"kind":"research","url":"https://brandx.com","follow":True})
        def fake_fetch(url):
            if url=="https://brandx.com/":
                return {"url":url,"text":"Initial"},["/one","https://evil.com","/two","/three"]
            return {"url":url,"text":"Page"},[]
        with patch.object(ws,"fetch_page",side_effect=fake_fetch) as fetch:
            self.assertTrue(ws.work_one(self.store,"research"))
            self.assertEqual([v.args[0] for v in fetch.call_args_list],[
                "https://brandx.com/","https://brandx.com/one","https://brandx.com/two"])
        self.assertEqual(ws.workspace_info(self.store,"brandx")["jobs"][0]["id"],job["job"])
        self.assertEqual(ws.workspace_info(self.store,"other")["jobs"],[])

    def test_desktop_binding_rejects_unapproved_host(self):
        with patch.object(ws,"settings",return_value="desktop.brandx.com"):
            with self.assertRaises(Failure):
                ws.bind_desktop(self.store,"brandx",self.a,"https://other.com/")
            ws.bind_desktop(self.store,"brandx",self.a,"https://desktop.brandx.com/workspaces/one")
        self.assertEqual(len(ws.workspace_info(self.store,"brandx")["desktops"]),1)
        self.assertFalse(ws.workspace_info(self.store,"other")["desktops"])

    @unittest.skipUnless(shutil.which("ffmpeg"),"FFmpeg missing")
    def test_real_ffmpeg_trim_and_mute(self):
        f=Path(self.tmp.name)/"sample.mp4"
        subprocess.run(["ffmpeg","-hide_banner","-loglevel","error","-f","lavfi","-i","testsrc2=size=160x120:rate=12",
                        "-f","lavfi","-i","sine=frequency=440","-t","2","-c:v","libx264","-pix_fmt","yuv420p",
                        "-c:a","aac",str(f)],check=True)
        clip=f.read_bytes()
        a=ws.upload(self.store,"brandx",{"agent":self.a,"index":0,"chunk":base64.b64encode(clip).decode(),"final":True})
        j=ws.enqueue(self.store,"brandx",{"agent":self.a,"kind":"media","asset":a["asset"],"start_seconds":0.5,
                   "duration_seconds":0.75,"mute":True})
        self.assertTrue(ws.work_one(self.store,"media"))
        with self.store.tx() as db:
            row=db.execute("SELECT state,output FROM ws_jobs WHERE id=?",(j["job"],)).fetchone()
        self.assertEqual(row["state"],"done")
        out=Path(self.tmp.name)/"trim.mp4"
        out.write_bytes(row["output"])
        if shutil.which("ffprobe"):
            probe=subprocess.check_output(["ffprobe","-v","error","-show_entries","stream=codec_type",
                                           "-of","default=nw=1:nk=1",str(out)],text=True)
            self.assertEqual(probe.strip(),"video")


if __name__=="__main__": unittest.main()
