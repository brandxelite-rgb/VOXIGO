"""Bounded MP4 editing worker. FFmpeg never sees caller-selected command or path syntax."""
import argparse
import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from core import Failure, uid, utc, value
from release import ReleaseSaaS, settings
from features import workspace

ROOT="/api/full/video"
DIMENSIONS={"landscape":(960,540),"vertical":(540,960),"square":(720,720)}
MAX_CLIPS=6
MAX_OUTPUT=24*1024*1024
MAX_TOTAL=90
MAX_SOURCE_FILE=16*1024*1024
MAX_PX=3840*2160
LABELS=("queued","running","done","failed")


def init(store):
    workspace.init(store)
    with store.tx() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS edit_video_jobs(id TEXT PRIMARY KEY, tenant TEXT NOT NULL,
            agent TEXT NOT NULL, state TEXT NOT NULL, args TEXT NOT NULL, result TEXT, output BLOB,
            created INTEGER NOT NULL, claimed INTEGER, ended INTEGER, lease TEXT,
            FOREIGN KEY(tenant) REFERENCES tenants(id), FOREIGN KEY(agent) REFERENCES agents(id));
        CREATE INDEX IF NOT EXISTS edit_video_queue ON edit_video_jobs(state,created);
        """)


def number(v,minimum,maximum,label):
    if type(v) not in (int,float) or not minimum<=v<=maximum:
        raise Failure(f"{label} must be between {minimum} and {maximum}",422)
    return round(v,3)


def plan(payload):
    clips=payload.get("clips")
    if not isinstance(clips,list) or not 1<=len(clips)<=MAX_CLIPS:
        raise Failure("Add one to six video clips",422)
    aspect=payload.get("aspect","landscape")
    fit=payload.get("fit","pad")
    fps=payload.get("fps",30)
    if not isinstance(aspect,str) or aspect not in DIMENSIONS or fit not in ("pad","fill") or type(fps) is not int or fps not in (24,30):
        raise Failure("Choose a supported aspect ratio, fill method and frame rate",422)
    out=[]
    for i,c in enumerate(clips,1):
        if not isinstance(c,dict):raise Failure(f"Clip {i} must be an object",422)
        asset=value(c,"asset",32)
        if not workspace.ID.fullmatch(asset):raise Failure(f"Clip {i} must refer to an uploaded asset",422)
        start=number(c.get("start_seconds",0),0,3600,f"Clip {i} start")
        length=number(c.get("duration_seconds"),.25,45,f"Clip {i} duration")
        volume=number(c.get("volume",1),0,2,f"Clip {i} volume")
        fade_in=number(c.get("fade_in",0),0,min(length,5),f"Clip {i} fade in")
        fade_out=number(c.get("fade_out",0),0,min(length,5),f"Clip {i} fade out")
        if round(fade_in+fade_out,3)>length:raise Failure(f"Clip {i} fades cannot exceed its duration",422)
        out.append({"asset":asset,"start_seconds":start,"duration_seconds":length,"volume":volume,"fade_in":fade_in,"fade_out":fade_out})
    total=round(sum(x["duration_seconds"] for x in out),3)
    if total>MAX_TOTAL:raise Failure("Total output cannot exceed 90 seconds",422)
    return {"clips":out,"aspect":aspect,"fit":fit,"fps":fps,"duration_seconds":total}


def create_job(store,tenant,payload):
    agent=value(payload,"agent",32)
    args=plan(payload)
    identifier=uid()
    now=utc()
    with store.tx(True) as db:
        workspace.require_agent(db,tenant,agent)
        for asset in {c["asset"] for c in args["clips"]}:
            row=db.execute("SELECT uploaded FROM ws_assets WHERE id=? AND tenant=? AND agent=? AND complete=1",(asset,tenant,agent)).fetchone()
            if not row or not 0<row["uploaded"]<=MAX_SOURCE_FILE:
                raise Failure("A video asset is incomplete or unavailable for this agent",404)
        if db.execute("SELECT count(*) FROM edit_video_jobs WHERE tenant=? AND state IN ('queued','running')",(tenant,)).fetchone()[0]>=6:
            raise Failure("The video render queue is full",429)
        if db.execute("SELECT count(*) FROM edit_video_jobs WHERE tenant=? AND created>?",(tenant,now-86400)).fetchone()[0]>=25:
            raise Failure("The daily video job quota has been reached",429)
        db.execute("DELETE FROM edit_video_jobs WHERE tenant=? AND state IN ('done','failed') AND created<?",(tenant,now-7*86400))
        db.execute("INSERT INTO edit_video_jobs VALUES(?,?,?,'queued',?,NULL,NULL,?,NULL,NULL,NULL)",(identifier,tenant,agent,json.dumps(args),now))
        store.log(db,tenant,"video.queued",identifier)
    return {"job":identifier,"state":"queued","plan":args}


def list_jobs(store,tenant):
    items=[]
    with store.tx() as db:
        for row in db.execute("SELECT id,agent,state,args,result,created,ended FROM edit_video_jobs WHERE tenant=? ORDER BY rowid DESC LIMIT 30",(tenant,)):
            item=dict(row)
            item["plan"]=json.loads(item.pop("args"))
            item["result"]=json.loads(item["result"]) if item["result"] else None
            items.append(item)
    return {"enabled":settings("BRANDX_ENABLE_VIDEO_TOOLS")=="1","jobs":items,"aspects":list(DIMENSIONS)}


def download(store,tenant,identifier):
    if not workspace.ID.fullmatch(identifier):raise Failure("Edited video is not available",404)
    with store.tx() as db:
        row=db.execute("SELECT output FROM edit_video_jobs WHERE id=? AND tenant=? AND state='done'",(identifier,tenant)).fetchone()
    if not row or not row["output"]:raise Failure("Edited video is not available",404)
    return row["output"]


def prepare_sources(store,job,args,folder):
    sources={}
    with store.tx() as db:
        for c in args["clips"]:
            asset=c["asset"]
            if asset in sources:continue
            row=db.execute("SELECT uploaded FROM ws_assets WHERE id=? AND tenant=? AND agent=? AND complete=1",
                           (asset,job["tenant"],job["agent"])).fetchone()
            if not row or not 0<row["uploaded"]<=MAX_SOURCE_FILE:raise Failure("An input video is no longer available",404)
            file=folder/f"in{len(sources)}.mp4"
            n=0
            with file.open("wb") as writer:
                for part in db.execute("SELECT data FROM ws_parts WHERE asset=? ORDER BY part",(asset,)):
                    n+=len(part["data"])
                    if n>MAX_SOURCE_FILE:raise Failure("Input media size exceeds limits",413)
                    writer.write(part["data"])
            if n!=row["uploaded"]:raise Failure("An input video is incomplete",422)
            sources[asset]=file
    return sources


def probe(binary,path):
    opts=[binary,"-v","error","-protocol_whitelist","file,pipe","-f","mov","-enable_drefs","0",
          "-use_absolute_path","0","-analyzeduration","4000000","-probesize","4000000","-max_alloc","67108864",
          "-show_entries","format=duration:stream=codec_type,width,height,duration:stream_disposition=attached_pic",
          "-of","json",str(path)]
    result=subprocess.run(opts,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=8,check=False,cwd=path.parent)
    if result.returncode or len(result.stdout)>65536:raise Failure("Video metadata is not readable within limits",422)
    try:
        data=json.loads(result.stdout)
        streams=data["streams"]
        video=next(s for s in streams if s["codec_type"]=="video")
        if video.get("disposition",{}).get("attached_pic"):raise ValueError()
        w,h=video["width"],video["height"]
        duration=float(video.get("duration") or data["format"]["duration"])
        if type(w) is not int or type(h) is not int or not 16<=w<=4096 or not 16<=h<=4096 or w*h>MAX_PX or not .1<=duration<=7200:raise ValueError()
        return {"width":w,"height":h,"duration":duration,"audio":any(s.get("codec_type")=="audio" for s in streams)}
    except (ValueError,TypeError,KeyError,StopIteration):
        raise Failure("The input must contain a usable video track within the resolution and duration limits",422)


def filters(clips, inspected, width, height, fit, fps):
    graph=[]
    for i,(c,m) in enumerate(zip(clips,inspected)):
        dur=c["duration_seconds"]
        resize="increase" if fit=="fill" else "decrease"
        framing=(f"crop={width}:{height}" if fit=="fill" else f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black")
        video=(f"[{i}:v:0]setpts=PTS-STARTPTS,trim=duration={dur},"
               f"scale={width}:{height}:force_original_aspect_ratio={resize}:force_divisible_by=2,{framing},"
               f"setsar=1,fps={fps},format=yuv420p")
        if c["fade_in"]:video+=f",fade=t=in:st=0:d={c['fade_in']}"
        if c["fade_out"]:video+=f",fade=t=out:st={dur-c['fade_out']:.3f}:d={c['fade_out']}"
        graph.append(video+f"[v{i}]")
        if not m["audio"] or not c["volume"]:
            audio=f"anullsrc=r=48000:cl=stereo,atrim=duration={dur}"
        else:
            audio=(f"[{i}:a:0]asetpts=PTS-STARTPTS,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                   f"volume={c['volume']},apad=whole_dur={dur},atrim=duration={dur}")
            if c["fade_in"]:audio+=f",afade=t=in:st=0:d={c['fade_in']}"
            if c["fade_out"]:audio+=f",afade=t=out:st={dur-c['fade_out']:.3f}:d={c['fade_out']}"
        graph.append(audio+f"[a{i}]")
    graph.append("".join(f"[v{i}][a{i}]" for i in range(len(clips)))+f"concat=n={len(clips)}:v=1:a=1[video][audio]")
    return ";".join(graph)


def render(store,job,args):
    ffmpeg,ffprobe=shutil.which("ffmpeg"),shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:raise Failure("Install FFmpeg and ffprobe on the isolated video worker",503)
    with tempfile.TemporaryDirectory(prefix="brandx-video-") as d:
        folder=Path(d)
        sources=prepare_sources(store,job,args,folder)
        inspected={asset:probe(ffprobe,file) for asset,file in sources.items()}
        width,height=DIMENSIONS[args["aspect"]]
        all_clips=args["clips"]
        cmd=[ffmpeg,"-hide_banner","-loglevel","error","-nostdin","-max_alloc","67108864",
             "-filter_threads","1","-filter_complex_threads","1"]
        for i,c in enumerate(all_clips,1):
            if c["start_seconds"]+c["duration_seconds"]>inspected[c["asset"]]["duration"]+0.06:
                raise Failure(f"Clip {i} extends beyond its source video",422)
            cmd.extend(["-threads","1","-protocol_whitelist","file,pipe","-f","mov","-enable_drefs","0",
                        "-use_absolute_path","0","-analyzeduration","4000000","-probesize","4000000",
                        "-ss",str(c["start_seconds"]),"-t",str(c["duration_seconds"]),"-i",str(sources[c["asset"]])])
        graph=filters(all_clips,[inspected[c["asset"]] for c in all_clips],width,height,args["fit"],args["fps"])
        output=folder/"result.mp4"
        cmd.extend(["-filter_complex",graph,"-map","[video]","-map","[audio]","-map_metadata","-1","-map_chapters","-1",
                    "-c:v","libx264","-threads","1","-preset","veryfast","-crf","22","-maxrate","1500k","-bufsize","3000k",
                    "-c:a","aac","-b:a","96k","-movflags","+faststart","-fs",str(MAX_OUTPUT),"-y",str(output)])
        result=subprocess.run(cmd,stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,stdout=subprocess.DEVNULL,timeout=110,check=False,cwd=folder)
        if result.returncode or not output.is_file() or not 1024<=output.stat().st_size<=MAX_OUTPUT:
            raise Failure("The video could not be encoded within the worker limits",422)
        verified=probe(ffprobe,output)
        if ((verified["width"],verified["height"])!=(width,height) or not verified["audio"]
                or abs(verified["duration"]-args["duration_seconds"])>max(.25,len(all_clips)/args["fps"]+.06)):
            raise Failure("The rendered video did not pass output validation",422)
        return output.read_bytes(), verified


def work_one(store):
    with store.tx(True) as db:
        row=db.execute("""SELECT j.* FROM edit_video_jobs j JOIN agents a ON a.id=j.agent AND a.tenant=j.tenant
          WHERE a.enabled=1 AND NOT EXISTS (SELECT 1 FROM locked_tenants l WHERE l.tenant=j.tenant)
          AND (j.state='queued' OR (j.state='running' AND j.claimed<?))
          ORDER BY j.created,j.rowid LIMIT 1""",(utc()-240,)).fetchone()
        if row is None:return False
        job=dict(row)
        lease=uid()
        db.execute("UPDATE edit_video_jobs SET state='running',claimed=?,lease=? WHERE id=?",(utc(),lease,job["id"]))
    try:
        output,metadata=render(store,job,json.loads(job["args"]))
        state="done"
        result={**metadata,"bytes":len(output),"download":ROOT+"/download?job="+job["id"]}
    except Failure as e:
        state,output,result="failed",None,{"error":str(e)}
    except (OSError,subprocess.SubprocessError,ValueError,RuntimeError):
        state,output,result="failed",None,{"error":"The isolated video worker did not complete the edit."}
    with store.tx(True) as db:
        if output is not None:
            used=db.execute("SELECT coalesce(sum(length(output)),0) FROM edit_video_jobs WHERE tenant=?",(job["tenant"],)).fetchone()[0]
            if used+len(output)>128*1024*1024:
                state,output,result="failed",None,{"error":"Edited video storage quota reached."}
        n=db.execute("UPDATE edit_video_jobs SET state=?,result=?,output=?,ended=? WHERE id=? AND lease=?",
                     (state,json.dumps(result),output,utc(),job["id"],lease)).rowcount
        if n:store.log(db,job["tenant"],"video."+state,job["id"])
    return True


def route(handler,store,method,path):
    if path not in {ROOT,ROOT+"/download"}:return False
    tenant=handler.auth(True)["tenant"]
    if method=="GET":
        if path==ROOT: handler.reply(data=list_jobs(store,tenant))
        else:
            identifier=parse_qs(urlsplit(handler.path).query).get("job",[""])[0]
            handler.reply(data=download(store,tenant,identifier),typ="video/mp4")
    elif method=="POST" and path==ROOT:
        if settings("BRANDX_ENABLE_VIDEO_TOOLS")!="1":raise Failure("The video worker is disabled",503)
        handler.reply(202,create_job(store,tenant,handler.json_body(handler.body())))
    else:raise Failure("Method not allowed",405)
    return True


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--db",default=settings("BRANDX_DB") or "brandx.sqlite3")
    subs=parser.add_subparsers(dest="command",required=True)
    modes=subs.add_parser("work").add_mutually_exclusive_group(required=True)
    modes.add_argument("--once",action="store_true")
    modes.add_argument("--forever",action="store_true")
    args=parser.parse_args()
    if settings("BRANDX_ENABLE_VIDEO_TOOLS")!="1":raise SystemExit("Enable BRANDX_ENABLE_VIDEO_TOOLS=1 on the isolated worker.")
    store=ReleaseSaaS(args.db)
    init(store)
    while True:
        found=work_one(store)
        if args.once:return
        if not found:time.sleep(2)


if __name__=="__main__":
    main()
