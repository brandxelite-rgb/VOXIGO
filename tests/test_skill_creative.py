import unittest

from core import Failure
from features import skill_creative as skills


class CreativeSkills(unittest.TestCase):
    def test_media_projection_through_source_cut(self):
        result=skills.run("media_timeline",{
            "input":"00:00.000 --> 00:03.000 | Opening\n00:03.000 --> 00:05.000 | cut: Pause\n00:05.000 --> 00:08.000 | broll: product detail",
            "source_duration":9,
            "cues":[{"start":2,"end":6,"text":"Dialogue overlaps the trim"}],
            "format":{"width":1920,"height":1080,"fps":25,"video_codec":"vp9","container":"webm"}
        })
        self.assertEqual(result["execution"],"review only")
        self.assertEqual((result["output_duration_ms"],result["removed_duration_ms"]),(6000,3000))
        self.assertEqual(result["timeline"][1]["output"]["start_ms"],3000)
        self.assertEqual([(r["start_ms"],r["end_ms"]) for r in result["captions"]["cues"]],
                         [(2000,3000),(3000,4000)])
        self.assertTrue(any("Aspect ratio" in w for w in result["format_check"]["warnings"]))

    def test_timecode_and_format_validation(self):
        result=skills.run("media_timeline",{
            "scenes":[{"start":0,"end":1.02,"label":"Shot"}],
            "format":{"width":1080,"height":1920,"fps":30,"video_codec":"h264","container":"mp4"}
        })
        self.assertEqual(result["source_off_frame_clips"],[1])
        for bad in ({"start":True,"end":1,"label":"No"},
                    {"start":0,"end":0,"label":"No"},
                    {"start":"00:78","end":80,"label":"No"}):
            with self.assertRaises(Failure):skills.run("media_timeline",{"scenes":[bad]})
        with self.assertRaises(Failure):skills.run("media_timeline",{
            "input":"00:00 --> 00:01 | Intro","format":{"container":[]}})

    def test_caption_srt_and_estimated_script(self):
        timed=skills.run("captions",{"input":"00:00.000 --> 00:01.000 | Welcome!\n00:01.000 --> 00:03.000 | Let us get started."})
        self.assertIn("00:00:01,000 --> 00:00:03,000",timed["srt"])
        self.assertEqual(timed["timing"],"supplied")
        draft=skills.run("captions",{"input":"നമസ്കാരം. This is an English caption.", "duration":5})
        self.assertEqual(draft["timing"],"estimated")
        self.assertEqual(draft["cues"][-1]["end_ms"],5000)
        self.assertIn("നമസ്കാരം",draft["srt"])
        with self.assertRaises(Failure):
            skills.run("captions",{"cues":[{"start":0,"end":2,"text":"one"},{"start":1,"end":3,"text":"two"}]})

    def test_storyboard_beats_and_total(self):
        payload={"input":"1. Introduce the product.\n2. Show one example.\n3. End with next step.","duration":15,"platform":"square"}
        result=skills.run("storyboard",payload)
        self.assertEqual(result["shots"][0]["role"],"Hook")
        self.assertEqual(result["shots"][-1]["role"],"Resolution")
        self.assertEqual(sum(x["duration_ms"] for x in result["shots"]),15000)
        self.assertEqual(result["delivery"]["ratio"],"1:1")
        self.assertEqual(result,skills.run("storyboard",payload))

    def test_variants_and_concept_check(self):
        variants=skills.run("creative_variants",{"input":"A local bakery subscription","audience":"Office managers","cta":"Request menu"})
        self.assertEqual(len(set(v["direction"] for v in variants["variants"])),3)
        self.assertTrue(all(v["cta"]=="Request menu" and v["proof_needed"] for v in variants["variants"]))
        result=skills.run("concept_check",{"input":"100% guaranteed. Request menu.","cta":"Request menu"})
        self.assertIn("100%",result["claim_terms"])
        self.assertIn("guaranteed",result["claim_terms"])
        self.assertEqual(result["checks"][0]["status"],"present")

if __name__=="__main__":
    unittest.main()
