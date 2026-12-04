import base64
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import Failure
from features import video_tools as video
from features import workspace
from release import ReleaseSaaS


class VideoTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.folder=Path(self.temp.name)
        self.store=ReleaseSaaS(self.folder/"video.db")
        self.store.bootstrap("brandx","Brandx","A"*32)
        self.store.bootstrap("other","Other","B"*32)
        video.init(self.store)
        self.agent=self.store.snapshot("brandx")["agents"][0]["id"]
        self.agent2=self.store.snapshot("brandx")["agents"][1]["id"]

    def tearDown(self):
        self.temp.cleanup()

    def put(self,payload):
        asset=None
        parts=[payload[i:i+workspace.PART] for i in range(0,len(payload),workspace.PART)]
        for i,chunk in enumerate(parts):
            d={"agent":self.agent,"index":i,"chunk":base64.b64encode(chunk).decode(),"final":i==len(parts)-1}
            if asset:d["asset"]=asset
            asset=workspace.upload(self.store,"brandx",d)["asset"]
        return asset

    def test_tenant_agent_and_parameter_validation(self):
        asset=self.put(b"xxxxftyp"+b"x"*512)
        valid={"agent":self.agent,"clips":[{"asset":asset,"start_seconds":0,"duration_seconds":1}]}
        with self.assertRaises(Failure):video.create_job(self.store,"other",valid)
        with self.assertRaises(Failure):video.create_job(self.store,"brandx",{**valid,"agent":self.agent2})
        for bad in ({"volume":"2;nullsrc"},{"fade_in":.8,"fade_out":.8},{"duration_seconds":float("nan")},{"start_seconds":True}):
            with self.assertRaises(Failure):
                video.create_job(self.store,"brandx",{**valid,"clips":[{**valid["clips"][0],**bad}]})
        item=video.create_job(self.store,"brandx",valid)["job"]
        self.assertEqual(video.list_jobs(self.store,"brandx")["jobs"][0]["id"],item)
        self.assertEqual(video.list_jobs(self.store,"other")["jobs"],[])
        with self.assertRaises(Failure):video.download(self.store,"other",item)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg and ffprobe are required")
    def test_real_render_crop_merge_fades_and_volume(self):
        one,two=(self.folder/f"source{i}.mp4" for i in (1,2))
        for path,size,tone in ((one,"160x120",440),(two,"96x150",660)):
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i",f"color=c=blue:size={size}:rate=24",
                            "-f","lavfi","-i",f"sine=frequency={tone}:sample_rate=48000",
                            "-t","1.5","-c:v","libx264","-c:a","aac",str(path)],check=True,timeout=15)
        assets=[self.put(one.read_bytes()),self.put(two.read_bytes())]
        request={"agent":self.agent,"aspect":"vertical","fit":"fill","fps":24,"clips":[
            {"asset":assets[0],"start_seconds":.2,"duration_seconds":.6,"volume":.5,"fade_in":.1,"fade_out":.1},
            {"asset":assets[1],"start_seconds":.1,"duration_seconds":.5,"volume":0}
        ]}
        identifier=video.create_job(self.store,"brandx",request)["job"]
        self.assertTrue(video.work_one(self.store))
        row=video.list_jobs(self.store,"brandx")["jobs"][0]
        self.assertEqual(row["state"],"done",row.get("result"))
        self.assertEqual([row["result"]["width"],row["result"]["height"]],[540,960])
        output=self.folder/"render.mp4"
        output.write_bytes(video.download(self.store,"brandx",identifier))
        subprocess.run(["ffmpeg","-v","error","-i",str(output),"-f","null","-"],check=True,timeout=20)
        with self.assertRaises(Failure):video.download(self.store,"other",identifier)
        import array
        pcm=subprocess.check_output(["ffmpeg","-v","error","-i",str(output),"-map","0:a","-f","s16le","-ac","1","-ar","48000","-"],timeout=15)
        audio=array.array("h",pcm)
        self.assertGreater(max(abs(x) for x in audio[7000:20000]),100)
        self.assertLess(max(abs(x) for x in audio[35000:45000]),40)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg and ffprobe are required")
    def test_silent_input_still_has_audio_in_padded_result(self):
        file=self.folder/"silent.mp4"
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","color=c=blue:size=160x90:rate=30",
                        "-t","1","-c:v","libx264","-an",str(file)],check=True,timeout=15)
        identifier=video.create_job(self.store,"brandx",{"agent":self.agent,"aspect":"square","fit":"pad","clips":[
            {"asset":self.put(file.read_bytes()),"duration_seconds":.5}
        ]})["job"]
        self.assertTrue(video.work_one(self.store))
        row=video.list_jobs(self.store,"brandx")["jobs"][0]
        self.assertEqual(row["state"],"done",row.get("result"))
        self.assertTrue(row["result"]["audio"])
        self.assertGreater(len(video.download(self.store,"brandx",identifier)),1024)

if __name__=="__main__":
    unittest.main()
