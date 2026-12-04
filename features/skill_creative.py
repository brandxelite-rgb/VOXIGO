"""Deterministic creative preparation. These functions never render, publish or call a provider."""
import math
import re
import textwrap
import unicodedata
from collections.abc import Mapping

from core import Failure

SKILLS = {
    "media_timeline": {"title":"Edit timeline and delivery check","description":"Build a reviewable cut list, project captions through cuts and check platform delivery."},
    "captions": {"title":"Captions and SRT","description":"Format timed captions or allocate a draft script across a known duration."},
    "storyboard": {"title":"Storyboard and shot list","description":"Turn written beats into shots, time allocations and production notes."},
    "creative_variants": {"title":"Creative directions","description":"Create differentiated variants from a supplied subject, audience and goal."},
    "concept_check": {"title":"Creative concept check","description":"Flag concrete copy, rights and layout issues for human review."},
}
PRESETS = {
    "vertical_short":{"ratio":"9:16","width":1080,"height":1920,"fps":30,"max_seconds":60,"duration_note":"Editorial target, not a platform upload limit"},
    "landscape":{"ratio":"16:9","width":1920,"height":1080,"fps":30,"max_seconds":None,"duration_note":"No default editorial cap"},
    "square":{"ratio":"1:1","width":1080,"height":1080,"fps":30,"max_seconds":60,"duration_note":"Editorial target, not a platform upload limit"},
}
CONTAINERS={"mp4","mov","mkv","webm"}
CODECS={"h264","h265","vp9","av1","prores"}
ACTIONS={"keep","cut","broll","hold"}
MAX_MS=21_600_000
TIMECODE=re.compile(r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?:[.,](\d{1,3}))?\Z")
TIMED_LINE=re.compile(r"^\s*(\S+)\s*-->\s*(\S+)\s*(?:\|\s*)?(.*?)\s*$")


def fail(message):
    raise Failure(message,422)


def text(p,key,limit=12000,required=False):
    v=p.get(key,"")
    if not isinstance(v,str) or len(v)>limit or (required and not v.strip()):
        fail(f"Provide valid {key} text (up to {limit} characters).")
    return v.strip()


def ms(v):
    if type(v) in (int,float):
        if not 0<=v<=MAX_MS/1000 or not math.isfinite(v): fail("Time must be between zero and six hours.")
        return round(v*1000)
    if isinstance(v,str):
        m=TIMECODE.fullmatch(v.strip())
        if m:
            h,minute,second,fraction=m.groups()
            if int(second)<60 and (h is None or int(minute)<60):
                result=((int(h or 0)*60+int(minute))*60+int(second))*1000+int((fraction or "").ljust(3,"0"))
                if result<=MAX_MS:return result
    fail("Use seconds or a timecode such as 00:12.500 or 01:02:03.250.")


def tc(n,sep="."):
    whole,part=divmod(n,1000); minute,seconds=divmod(whole,60); hours,minute=divmod(minute,60)
    return f"{hours:02}:{minute:02}:{seconds:02}{sep}{part:03}"


def span(start,end):
    return {"start_ms":start,"end_ms":end,"duration_ms":end-start,"start":tc(start),"end":tc(end)}


def preset(p):
    key=p.get("platform","vertical_short")
    if not isinstance(key,str) or key not in PRESETS:fail("Choose vertical_short, landscape, or square.")
    return {"name":key,**PRESETS[key]}


def timed(text_value,kind):
    lines=text_value.splitlines()
    result=[]
    for number,line in enumerate(lines,1):
        if not line.strip():continue
        m=TIMED_LINE.fullmatch(line)
        if not m or not m[3]:
            fail(f"{kind} line {number}: use start --> end | text.")
        start,end,label=m.groups()
        if kind=="Scene":
            action="keep"
            if label.split(":",1)[0].lower() in ACTIONS and ":" in label:
                action,label=label.split(":",1)
                action=action.lower()
            result.append({"start":start,"end":end,"label":label.strip(),"action":action})
        else:
            result.append({"start":start,"end":end,"text":label.strip()})
    return result


def rows(p,name,key,raw,kind,max_rows):
    data=p.get(name)
    if data is None:data=timed(raw,kind)
    if not isinstance(data,list) or not 1<=len(data)<=max_rows:
        fail(f"Provide 1–{max_rows} {name}.")
    out=[]
    for i,row in enumerate(data,1):
        if not isinstance(row,dict) or not {"start","end",key}<=set(row):
            fail(f"{kind} {i} needs start, end and {key}.")
        a,b=ms(row["start"]),ms(row["end"])
        content=text({"body":row[key]},"body",400,True)
        if a>=b:fail(f"{kind} {i} has a non-positive duration.")
        item={**span(a,b),key:content}
        if name=="scenes":
            action=row.get("action","keep")
            if not isinstance(action,str) or action not in ACTIONS:fail(f"Scene {i} has an unsupported action.")
            item["action"]=action
        out.append(item)
    if any(out[i]["start_ms"]<out[i-1]["end_ms"] for i in range(1,len(out))):
        fail(f"{name.capitalize()} must be chronological without overlaps.")
    return out


def character_count(s):
    return sum(not unicodedata.combining(c) for c in s if not c.isspace())


def caption_review(cues,draft=False):
    out=[]; warnings=[]; blocks=[]
    for i,cue in enumerate(cues,1):
        raw=" ".join(cue["text"].split())
        lines=textwrap.wrap(raw,42,break_long_words=False,break_on_hyphens=False)
        if not lines:fail(f"Cue {i} has no usable caption.")
        cps=round(character_count(raw)*1000/cue["duration_ms"],1)
        notes=[]
        if len(lines)>2 or any(len(x)>42 for x in lines):notes.append("Layout exceeds 2 lines or 42 characters per line.")
        if cps>17:notes.append("Reading speed exceeds 17 visible characters/second.")
        if cue["duration_ms"]<1000:notes.append("On-screen time is below one second.")
        if cue["duration_ms"]>7000:notes.append("On-screen time exceeds seven seconds.")
        if notes:warnings.extend(f"Cue {i}: {n}" for n in notes)
        out.append({**cue,"number":i,"lines":lines,"characters_per_second":cps,"checks":notes})
        blocks.append(f"{i}\n{tc(cue['start_ms'], ',')} --> {tc(cue['end_ms'], ',')}\n"+"\n".join(lines))
    return {"cues":out,"srt":"\n\n".join(blocks)+("\n" if blocks else ""), "warnings":warnings,"timing":"estimated" if draft else "supplied"}


def distribute(duration,weights):
    denominator=sum(weights)
    boundaries=[0]; cumulative=0
    for weight in weights:
        cumulative+=weight
        boundaries.append(round(duration*cumulative/denominator))
    return list(zip(boundaries,boundaries[1:]))


def captions(p):
    raw=text(p,"input",required=p.get("cues") is None)
    draft=False
    if p.get("cues") is not None or "-->" in raw:
        cues=rows(p,"cues","text",raw,"Cue",150)
        if p.get("duration") is not None and cues[-1]["end_ms"]>ms(p["duration"]):
            fail("A caption extends beyond the supplied duration.")
    else:
        if p.get("duration") is None:fail("Give a duration for a plain script, or supply timed cues.")
        duration=ms(p["duration"])
        sentences=[s.strip() for s in re.split(r"(?<=[.!?。！？])\s+|\n+",raw) if s.strip()]
        chunks=[chunk for sentence in sentences for chunk in textwrap.wrap(sentence,72,break_long_words=False,break_on_hyphens=False)]
        if not 1<=len(chunks)<=150 or duration<len(chunks)*100:
            fail("The script is too long or duration too short for usable draft captions.")
        cues=[{**span(a,b),"text":chunk} for chunk,(a,b) in zip(chunks,distribute(duration,[max(1,character_count(c)) for c in chunks]))]
        draft=True
    out=caption_review(cues,draft)
    if draft:out["warnings"].insert(0,"Timing is estimated from script length. Check against spoken audio before export.")
    return out


def format_check(p,profile,duration):
    warnings=[]
    if profile["max_seconds"] and duration>profile["max_seconds"]*1000:
        warnings.append("Timeline exceeds this preset's editorial length target.")
    f=p.get("format")
    if f is None:return {"status":"not supplied","warnings":warnings}
    if not isinstance(f,dict):fail("Format must be a JSON object.")
    if (not isinstance(f.get("container"),str) or f["container"] not in CONTAINERS
            or not isinstance(f.get("video_codec"),str) or f["video_codec"] not in CODECS):
        fail("Provide supported container and video_codec values.")
    w,h,fps=f.get("width"),f.get("height"),f.get("fps")
    if type(w) is not int or type(h) is not int or not 1<=w<=8192 or not 1<=h<=8192 \
        or type(fps) not in (int,float) or not 1<=fps<=240:
        fail("Provide valid width, height and frame rate.")
    if abs((w/h)/(profile["width"]/profile["height"])-1)>0.01:warnings.append("Aspect ratio needs cropping, pillarboxing or reframing.")
    if w<profile["width"] or h<profile["height"]:warnings.append("Resolution is below the delivery preset.")
    if abs(fps-profile["fps"])>=0.2:warnings.append("Frame rate differs from the target; check motion and audio sync.")
    if f["container"]!="mp4" or f["video_codec"]!="h264":warnings.append("Check deliverable compatibility; the suggested export is MP4/H.264.")
    return {"status":"review" if warnings else "matches suggested delivery","supplied":f,"warnings":warnings}


def media_timeline(p):
    raw=text(p,"input",required=p.get("scenes") is None)
    scenes=rows(p,"scenes","label",raw,"Scene",100)
    length=ms(p["source_duration"]) if p.get("source_duration") is not None else scenes[-1]["end_ms"]
    if scenes[-1]["end_ms"]>length:fail("Scene timing extends beyond source duration.")
    timeline=[]; removals=[]; cursor=0; last=0
    for scene in scenes:
        a,b=scene["start_ms"],scene["end_ms"]
        if a>last:removals.append({**span(last,a),"reason":"gap outside the selected scenes"})
        if scene["action"]=="cut":
            removals.append({**span(a,b),"reason":scene["label"]})
        else:
            timeline.append({"source":span(a,b),"output":span(cursor,cursor+b-a),
                             "label":scene["label"],"action":scene["action"]})
            cursor+=b-a
        last=b
    if last<length:removals.append({**span(last,length),"reason":"trailing unused footage"})
    if not timeline:fail("Keep at least one scene in the timeline.")
    profile=preset(p)
    source_cues=[]
    if p.get("cues") is not None or p.get("transcript"):
        source_cues=rows(p,"cues","text",text(p,"transcript"),"Cue",150)
        if source_cues[-1]["end_ms"]>length:fail("Captions extend beyond source duration.")
    projected=[]
    for clip in timeline:
        src,dest=clip["source"],clip["output"]["start_ms"]
        for cue in source_cues:
            a,b=max(src["start_ms"],cue["start_ms"]),min(src["end_ms"],cue["end_ms"])
            if b>a:
                projected.append({**span(dest+a-src["start_ms"],dest+b-src["start_ms"]),"text":cue["text"]})
                if len(projected)>500:fail("Too many caption splits. Reduce the number of edit cuts.")
    cut_fps=(p.get("format") or {}).get("fps",profile["fps"]) if isinstance(p.get("format"),dict) else profile["fps"]
    checked_format=format_check(p,profile,cursor)
    off_frame=[i for i,c in enumerate(timeline,1) if any(
        abs(moment*cut_fps/1000-round(moment*cut_fps/1000))>0.051
        for moment in (c["source"]["start_ms"],c["source"]["end_ms"]))]
    if off_frame:
        checked_format["warnings"].append("One or more source cut boundaries fall between frames at the stated frame rate.")
        if checked_format["status"]!="not supplied": checked_format["status"]="review"
    return {"execution":"review only","source_duration_ms":length,"output_duration_ms":cursor,
            "removed_duration_ms":length-cursor,"timeline":timeline,"removed":removals,
            "delivery":profile,"format_check":checked_format,"source_off_frame_clips":off_frame,
            "captions":caption_review(projected),
            "review":["Check frame boundaries, dialogue continuity and transition handles.",
                      "B-roll and hold are annotations; confirm visuals and placement before rendering."]}


def storyboard(p):
    raw=text(p,"input",7000,True)
    context=text(p,"context",1500)
    beats=[re.sub(r"^\s*(?:[•*-]|\d+[.)])\s+","",line).strip() for line in raw.splitlines() if line.strip()]
    if any(not b or len(b)>500 for b in beats) or not 1<=len(beats)<=20:
        fail("Provide 1–20 nonempty beats, with 500 characters or fewer per beat.")
    duration=ms(p.get("duration",30))
    if duration<len(beats)*1000:fail("Allow at least one second per beat.")
    profile=preset(p)
    specs=[("Hook","close or wide reveal","Lead with the most distinctive visual."),
           ("Demonstration","medium or detail","Show visible action or concrete evidence."),
           ("Resolution","clean product or end frame","Leave space for a concise on-screen next step.")]
    shots=[]
    for i,(beat,(a,b)) in enumerate(zip(beats,distribute(duration,[max(10,min(80,len(x))) for x in beats])),1):
        role,framing,production=specs[0 if i==1 else 2 if i==len(beats) else 1]
        shots.append({**span(a,b),"shot":i,"role":role,"framing":framing,"beat":beat,"direction":production})
    return {"context":context,"duration_ms":duration,"delivery":profile,"shots":shots,
            "warnings":format_check({},profile,duration)["warnings"],
            "review":["Confirm visual continuity, readable overlay contrast, audio, and rights for each asset."]}


def creative_variants(p):
    subject=text(p,"input",180,True)
    audience=text(p,"audience",120) or "your intended audience"
    goal=text(p,"goal",140) or "help viewers see why this matters"
    tone=text(p,"tone",80) or "clear, specific, credible"
    cta=text(p,"cta",100) or "Learn more"
    context=text(p,"context",1500)
    variants=[
        ("Outcome first",f"What could {subject} change for you?","Show the desired outcome before explaining what produced it.","Needs one substantiated benefit.", "Test click-through on the explicit next step."),
        ("Demonstration",f"See {subject} in action.","Show one step from start to finish using actual product or footage.","Needs a genuine use case and an authorized screen recording.", "Test completion of the demonstration."),
        ("Question and answer",f"Is {subject} right for you?","Open on a real audience question. Make the answer visible immediately.","Needs one genuine question or carefully labeled hypothetical.", "Test engagement from the target segment."),
    ]
    return {"brief":{"subject":subject,"audience":audience,"goal":goal,"tone":tone,"cta":cta,"context":context},
            "variants":[{"direction":a,"headline":b,"visual":c,"proof_needed":d,"measurement":e,"cta":cta} for a,b,c,d,e in variants],
            "review":["Replace hypothetical examples with approved evidence; no claim, image or testimonial has been fact-checked."]}


def concept_check(p):
    copy=text(p,"input",9000,True)
    prof=preset(p)
    desired=text(p,"cta",100)
    words=re.findall(r"\b[\w'-]+\b",copy)
    checks=[]
    def add(key,level,detail):checks.append({"key":key,"status":level,"detail":detail})
    if not desired:
        add("next_step","review","Specify the action you want viewers to take.")
    else:
        add("next_step","present" if desired.casefold() in copy.casefold() else "review",
            "Chosen CTA appears in the supplied copy." if desired.casefold() in copy.casefold() else "Chosen CTA does not appear in the supplied copy.")
    claim_pattern=r"(?i)\b(?:guaranteed|number one|best in|free|lose weight|clinically proven)\b|\d+(?:\.\d+)?\s*%"
    claims=[m.group() for m in re.finditer(claim_pattern,copy)][:12]
    add("claim_risk","review" if claims else "not detected","Substantiate matches and qualifications." if claims else "No built-in trigger terms detected; this is not fact-checking.")
    long=[i for i,line in enumerate(copy.splitlines(),1) if len(line)>72]
    add("layout","review" if long else "no long lines","Check contrast and text-safe areas on actual preview frames.")
    add("rights","review","Confirm media rights, consent and any disclosures. These cannot be inferred from text.")
    return {"words":len(words),"characters":len(copy),"estimated_spoken_seconds_at_150_wpm":round(len(words)*0.4,1),
            "claim_terms":claims,"long_line_numbers":long,"delivery":prof,"checks":checks}


RUNNERS={"media_timeline":media_timeline,"captions":captions,"storyboard":storyboard,
         "creative_variants":creative_variants,"concept_check":concept_check}


def run(skill_id,payload):
    if not isinstance(skill_id,str) or skill_id not in RUNNERS: raise Failure("Creative skill not found",404)
    if not isinstance(payload,Mapping):fail("Supply a JSON object.")
    return RUNNERS[skill_id](payload)
