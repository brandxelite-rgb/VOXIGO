"""Tenant-scoped, bounded read-only research, MP4 tasks and desktop bindings."""
import argparse
import base64
import binascii
import http.client
import ipaddress
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import tempfile
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, quote, urljoin, urlsplit, urlunsplit

from core import Failure, uid, utc, value
from release import ReleaseSaaS, settings

ROOT = "/api/full/workspace"
ID = re.compile(r"[a-f0-9]{32}\Z")
PART = 128 * 1024
ASSET = 16 * 1024 * 1024
OUTPUT = 12 * 1024 * 1024
PAGE = 256 * 1024
KINDS = ("research", "media")


def init(store):
    with store.tx() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS ws_desktops(tenant TEXT, agent TEXT, url TEXT, PRIMARY KEY(tenant,agent),
          FOREIGN KEY(tenant) REFERENCES tenants(id), FOREIGN KEY(agent) REFERENCES agents(id));
        CREATE TABLE IF NOT EXISTS ws_assets(id TEXT PRIMARY KEY, tenant TEXT, agent TEXT, uploaded INTEGER,
          next_part INTEGER, complete INTEGER, created INTEGER,
          FOREIGN KEY(tenant) REFERENCES tenants(id), FOREIGN KEY(agent) REFERENCES agents(id));
        CREATE TABLE IF NOT EXISTS ws_parts(asset TEXT, part INTEGER, data BLOB, PRIMARY KEY(asset,part),
          FOREIGN KEY(asset) REFERENCES ws_assets(id) ON DELETE CASCADE);
        CREATE TABLE IF NOT EXISTS ws_jobs(id TEXT PRIMARY KEY, tenant TEXT, agent TEXT, kind TEXT, state TEXT,
          args TEXT, result TEXT, output BLOB, created INTEGER, claimed INTEGER, ended INTEGER, lease TEXT,
          FOREIGN KEY(tenant) REFERENCES tenants(id), FOREIGN KEY(agent) REFERENCES agents(id));
        CREATE INDEX IF NOT EXISTS ws_jobs_work ON ws_jobs(state,kind,created);
        """)


def require_agent(db, tenant, agent):
    if not ID.fullmatch(agent) or not db.execute("SELECT 1 FROM agents WHERE id=? AND tenant=? AND enabled=1",(agent,tenant)).fetchone():
        raise Failure("This agent is not available in this workspace",404)


def validate_url(url):
    if any(ord(c)<33 or ord(c)==127 for c in url) or "\\" in url:
        raise Failure("Use a plain HTTPS URL")
    u = urlsplit(url)
    try:
        host = (u.hostname or "").encode("idna").decode().lower()
        if u.scheme != "https" or u.username is not None or u.password is not None or u.port not in (None,443):
            raise ValueError()
    except (UnicodeError,ValueError):
        raise Failure("Use public HTTPS on port 443")
    if len(host)>253 or not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+",host):
        raise Failure("Use a public website hostname")
    if host.endswith((".local",".localhost",".internal",".test",".invalid")):
        raise Failure("Private and local hostnames are not allowed")
    path=quote(u.path or "/",safe="/%:@!$&'()*+,;=-._~")
    query=quote(u.query,safe="!$&'()*+,;=:@/?!%[]-._~")
    return urlunsplit(("https",host,path,query,"")), host


def public_address(host):
    records=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
    addresses={ipaddress.ip_address(row[4][0]) for row in records}
    if not addresses or any(not a.is_global or a.is_multicast or a.is_reserved or a.is_loopback or a.is_link_local for a in addresses):
        raise Failure("The website must resolve only to public internet addresses")
    return str(sorted(addresses,key=lambda i:(i.version,int(i)))[0])


class PinnedConnection(http.client.HTTPSConnection):
    def __init__(self,host,ip):
        super().__init__(host,port=443,timeout=5,context=ssl.create_default_context())
        self.ip=ip

    def connect(self):
        raw=socket.create_connection((self.ip,443),self.timeout)
        try:
            self.sock=self._context.wrap_socket(raw,server_hostname=self.host)
        except Exception:
            raw.close()
            raise


class TextPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text=[]
        self.title=[]
        self.links=[]
        self.hidden=0
        self.titled=False

    def handle_starttag(self,tag,attrs):
        if tag in {"script","style","noscript","svg","template"}: self.hidden+=1
        if tag=="title": self.titled=True
        if tag=="a" and not self.hidden and len(self.links)<30:
            href=dict(attrs).get("href")
            if href and len(href)<1000: self.links.append(href)

    def handle_endtag(self,tag):
        if tag in {"script","style","noscript","svg","template"}: self.hidden=max(0,self.hidden-1)
        if tag=="title": self.titled=False

    def handle_data(self,data):
        if not self.hidden:
            target=self.title if self.titled else self.text
            if len(target)<2000: target.append(" ".join(data.split()))


def fetch_page(raw_url):
    url,host=validate_url(raw_url)
    ip=public_address(host)
    conn=PinnedConnection(host,ip)
    u=urlsplit(url)
    try:
        target=u.path+("?" + u.query if u.query else "")
        conn.request("GET",target,headers={"Accept":"text/html,text/plain","Accept-Encoding":"identity","User-Agent":"BrandxResearch/1.0"})
        response=conn.getresponse()
        # No redirects: a resource never gets to select the actual connection destination.
        if not 200<=response.status<300:
            raise Failure("The website did not return a direct successful response",502)
        typ=response.getheader("Content-Type","").split(";",1)[0].strip().lower()
        if typ not in {"text/html","text/plain","application/xhtml+xml"} or response.getheader("Content-Encoding","identity") not in {"","identity"}:
            raise Failure("Only uncompressed textual pages are supported",422)
        deadline=time.monotonic()+5
        chunks=[]
        n=0
        while n<=PAGE:
            if time.monotonic()>=deadline: raise Failure("The page exceeded the research time limit",504)
            part=response.read1(min(8192,PAGE+1-n))
            if not part: break
            chunks.append(part)
            n+=len(part)
        data=b"".join(chunks)
        if len(data)>PAGE: raise Failure("The page exceeds the research limit",413)
    finally:
        conn.close()
    text=data.decode("utf-8",errors="replace")
    if typ=="text/plain":
        return {"url":url,"title":"","text":text[:8000]},[]
    doc=TextPage()
    doc.feed(text)
    return {"url":url,"title":" ".join(doc.title)[:250],"text":" ".join(doc.text).strip()[:8000]},doc.links


def research(url,follow):
    page,links=fetch_page(url)
    result=[page]
    if follow:
        seen={page["url"]}
        for href in links:
            try:
                candidate,host=validate_url(urljoin(page["url"],href))
            except (ValueError,Failure):
                continue
            if host!=urlsplit(page["url"]).hostname or candidate in seen: continue
            seen.add(candidate)
            # At most two additional attempts, including failures.
            try:
                child,_=fetch_page(candidate)
                result.append(child)
            except (Failure, OSError, http.client.HTTPException, ValueError):
                pass
            if len(seen)>=3: break
    return {"pages":result}


def workspace_info(store,tenant):
    with store.tx() as db:
        jobs=[]
        for r in db.execute("SELECT id, agent,kind,state,result,created,ended FROM ws_jobs WHERE tenant=? ORDER BY created DESC,rowid DESC LIMIT 30",(tenant,)):
            row=dict(r)
            row["result"]=json.loads(row["result"]) if row["result"] else None
            jobs.append(row)
        desktops=[dict(r) for r in db.execute("SELECT w.agent,w.url FROM ws_desktops w JOIN agents a ON a.id=w.agent AND a.tenant=w.tenant WHERE w.tenant=? AND a.enabled=1",(tenant,))]
    return {"enabled":settings("BRANDX_ENABLE_AGENT_WORKSPACE")=="1","jobs":jobs,"desktops":desktops}


def upload(store,tenant,payload):
    agent=value(payload,"agent",32)
    asset=value(payload,"asset",32) or uid()
    index=payload.get("index")
    final=payload.get("final")
    chunk=payload.get("chunk")
    if not ID.fullmatch(asset) or type(index) is not int or not 0<=index<128 or type(final) is not bool or not isinstance(chunk,str) or len(chunk)>176000:
        raise Failure("Invalid upload part")
    try: raw=base64.b64decode(chunk,validate=True)
    except (binascii.Error,ValueError): raise Failure("Invalid base64 upload data")
    if not raw or len(raw)>PART or (not final and len(raw)!=PART):
        raise Failure("Use 128 KiB parts except for the final part")
    with store.tx(True) as db:
        require_agent(db,tenant,agent)
        current=db.execute("SELECT * FROM ws_assets WHERE id=?",(asset,)).fetchone()
        if current is None:
            if index or payload.get("asset"): raise Failure("Upload does not exist",404)
            if db.execute("SELECT count(*) FROM ws_assets WHERE tenant=?",(tenant,)).fetchone()[0]>=16:
                raise Failure("Workspace upload quota reached",429)
            if len(raw)<12 or raw[4:8]!=b"ftyp":
                raise Failure("Upload an MP4 file",422)
            db.execute("INSERT INTO ws_assets VALUES(?,?,?,0,0,0,?)",(asset,tenant,agent,utc()))
            size=0
        else:
            if current["tenant"]!=tenant or current["agent"]!=agent: raise Failure("Upload does not exist",404)
            size=current["uploaded"]
            if current["complete"] or index!=current["next_part"]: raise Failure("The upload part is out of order",409)
        if size+len(raw)>ASSET: raise Failure("MP4 uploads are capped at 16 MiB",413)
        db.execute("INSERT INTO ws_parts VALUES(?,?,?)",(asset,index,raw))
        db.execute("UPDATE ws_assets SET uploaded=?,next_part=?,complete=? WHERE id=?",
                   (size+len(raw),index+1,int(final),asset))
    return {"asset":asset,"uploaded":size+len(raw),"complete":final,"next_index":index+1}


def discard_upload(store,tenant,payload):
    agent=value(payload,"agent",32)
    asset=value(payload,"asset",32)
    with store.tx(True) as db:
        require_agent(db,tenant,agent)
        if not db.execute("SELECT 1 FROM ws_assets WHERE id=? AND tenant=? AND agent=?",(asset,tenant,agent)).fetchone():
            raise Failure("Upload not found",404)
        for row in db.execute("SELECT args FROM ws_jobs WHERE tenant=? AND agent=? AND state IN ('queued','running') AND kind='media'",(tenant,agent)):
            if json.loads(row["args"]).get("asset")==asset:
                raise Failure("Wait for jobs using this upload to finish",409)
        db.execute("DELETE FROM ws_assets WHERE id=?",(asset,))
    return {"deleted":True}


def enqueue(store,tenant,payload):
    agent=value(payload,"agent",32)
    kind=value(payload,"kind",15)
    with store.tx(True) as db:
        require_agent(db,tenant,agent)
        if db.execute("SELECT count(*) FROM ws_jobs WHERE tenant=? AND state IN ('queued','running')",(tenant,)).fetchone()[0]>=8:
            raise Failure("The workspace queue is full",429)
        if db.execute("SELECT count(*) FROM ws_jobs WHERE tenant=? AND created>=?",(tenant,utc()-86400)).fetchone()[0]>=50:
            raise Failure("The workspace daily job quota is full",429)
        if kind=="research":
            url,_=validate_url(value(payload,"url",1500))
            follow=payload.get("follow",False)
            if type(follow) is not bool: raise Failure("Invalid follow setting")
            args={"url":url,"follow":follow}
        elif kind=="media":
            asset=value(payload,"asset",32)
            start=payload.get("start_seconds",0)
            length=payload.get("duration_seconds")
            mute=payload.get("mute",False)
            if type(start) not in (int,float) or not 0<=start<=3600 or type(length) not in (int,float) or not 0.25<=length<=60 or type(mute) is not bool:
                raise Failure("Choose a valid start time and a duration of 0.25–60 seconds")
            if not db.execute("SELECT 1 FROM ws_assets WHERE id=? AND tenant=? AND agent=? AND complete=1",(asset,tenant,agent)).fetchone():
                raise Failure("Upload is incomplete or unavailable",404)
            args={"asset":asset,"start_seconds":start,"duration_seconds":length,"mute":mute}
        else: raise Failure("Choose research or media")
        job=uid()
        db.execute("INSERT INTO ws_jobs VALUES(?,?,?,?,'queued',?,NULL,NULL,?,NULL,NULL,NULL)",
                   (job,tenant,agent,kind,json.dumps(args),utc()))
        db.execute("DELETE FROM ws_jobs WHERE tenant=? AND state IN ('done','failed') AND created<?",(tenant,utc()-86400))
        store.log(db,tenant,"workspace.job_queued",job)
    return {"job":job,"state":"queued"}


def ffmpeg_edit(store,job,args):
    ffmpeg=shutil.which("ffmpeg")
    if not ffmpeg: raise Failure("FFmpeg is not installed on the media worker",503)
    with tempfile.TemporaryDirectory(prefix="brandx-media-") as tmp:
        inbound=Path(tmp)/"input.mp4"
        outbound=Path(tmp)/"output.mp4"
        with store.tx() as db, inbound.open("wb") as file:
            for r in db.execute("SELECT p.data FROM ws_parts p JOIN ws_assets a ON a.id=p.asset WHERE a.id=? AND a.tenant=? AND a.agent=? AND a.complete=1 ORDER BY p.part",
                                (args["asset"],job["tenant"],job["agent"])):
                file.write(r["data"])
        cmd=[ffmpeg,"-hide_banner","-loglevel","error","-nostdin","-threads","1","-protocol_whitelist","file,pipe",
             "-max_alloc","67108864","-f","mov","-enable_drefs","0","-use_absolute_path","0",
             "-ss",str(args["start_seconds"]),"-i",str(inbound),"-t",str(args["duration_seconds"]),
             "-map","0:v:0","-map_metadata","-1","-map_chapters","-1","-filter_threads","1",
             "-vf","scale='min(960,iw)':-2","-threads","1","-pix_fmt","yuv420p","-c:v","libx264",
             "-preset","ultrafast","-movflags","+faststart","-fs",str(OUTPUT)]
        cmd.extend(["-an"] if args["mute"] else ["-map","0:a:0?","-c:a","aac"])
        completed=subprocess.run(cmd+[str(outbound)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=40,check=False,cwd=tmp)
        if completed.returncode or not outbound.exists() or outbound.stat().st_size not in range(1024,OUTPUT+1):
            raise Failure("The clip could not be rendered within the media limits",422)
        return outbound.read_bytes()


def work_one(store,kind=None):
    with store.tx(True) as db:
        row=db.execute("""SELECT j.* FROM ws_jobs j JOIN agents a ON a.id=j.agent AND a.tenant=j.tenant
            WHERE a.enabled=1 AND NOT EXISTS(SELECT 1 FROM locked_tenants l WHERE l.tenant=j.tenant)
            AND (j.state='queued' OR (j.state='running' AND j.claimed<?))
            AND (? IS NULL OR j.kind=?) ORDER BY j.created,j.rowid LIMIT 1""",(utc()-120,kind,kind)).fetchone()
        if not row: return False
        job=dict(row)
        lease=uid()
        db.execute("UPDATE ws_jobs SET state='running',claimed=?,lease=? WHERE id=?",(utc(),lease,job["id"]))
    try:
        args=json.loads(job["args"])
        output=None
        if job["kind"]=="research":
            result=research(args["url"],args["follow"])
        else:
            output=ffmpeg_edit(store,job,args)
            result={"bytes":len(output),"download":ROOT+"/download?job="+job["id"]}
        state="done"
    except Failure as e:
        result,output,state={"error":str(e)},None,"failed"
    except (OSError,ValueError,http.client.HTTPException,subprocess.SubprocessError):
        result,output,state={"error":"The worker could not complete this job"},None,"failed"
    with store.tx(True) as db:
        if output:
            used=db.execute("SELECT coalesce(sum(length(output)),0) FROM ws_jobs WHERE tenant=?",(job["tenant"],)).fetchone()[0]
            if used+len(output)>128*1024*1024:
                state, output, result="failed", None, {"error":"Edited video storage quota exceeded"}
        db.execute("UPDATE ws_jobs SET state=?,result=?,output=?,ended=? WHERE id=? AND lease=?",
                   (state,json.dumps(result),output,utc(),job["id"],lease))
        if job["kind"]=="media" and state=="done":
            db.execute("DELETE FROM ws_assets WHERE id=? AND NOT EXISTS (SELECT 1 FROM ws_jobs WHERE tenant=? AND agent=? AND state IN ('queued','running') AND kind='media')",
                       (args["asset"],job["tenant"],job["agent"]))
    return True


def bind_desktop(store,tenant,agent,url):
    normalized,host=validate_url(url)
    allowed={h.strip().lower() for h in settings("BRANDX_DESKTOP_ALLOWED_HOSTS").split(",") if h.strip()}
    if host not in allowed or urlsplit(normalized).query:
        raise Failure("Desktop access must use an operator-allowlisted gateway without URL credentials")
    with store.tx(True) as db:
        require_agent(db,tenant,agent)
        db.execute("INSERT INTO ws_desktops VALUES(?,?,?) ON CONFLICT(tenant,agent) DO UPDATE SET url=excluded.url",(tenant,agent,normalized))
        store.log(db,tenant,"workspace.desktop_bound",agent)


def route(handler,store,method,path):
    if path not in {ROOT,ROOT+"/upload",ROOT+"/download"}: return False
    tenant=handler.auth(True)["tenant"]
    if method=="GET" and path==ROOT:
        handler.reply(data=workspace_info(store,tenant))
    elif method=="GET" and path.endswith("/download"):
        identifier=parse_qs(urlsplit(handler.path).query).get("job",[""])[0]
        with store.tx() as db:
            row=db.execute("SELECT output FROM ws_jobs WHERE tenant=? AND id=? AND kind='media' AND state='done'",(tenant,identifier)).fetchone()
        if not row or not row["output"]: raise Failure("Edited video is not available",404)
        handler.reply(data=row["output"],typ="video/mp4")
    elif method=="POST" and path in {ROOT,ROOT+"/upload",ROOT+"/discard-upload"}:
        if settings("BRANDX_ENABLE_AGENT_WORKSPACE")!="1": raise Failure("Agent workspace workers are disabled",503)
        payload=handler.json_body(handler.body())
        if path.endswith("/upload"): handler.reply(201,upload(store,tenant,payload))
        elif path.endswith("/discard-upload"): handler.reply(data=discard_upload(store,tenant,payload))
        else: handler.reply(202,enqueue(store,tenant,payload))
    else: raise Failure("Method not allowed",405)
    return True


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--db",default=settings("BRANDX_DB") or "brandx.sqlite3")
    subs=p.add_subparsers(dest="command",required=True)
    work=subs.add_parser("work")
    mode=work.add_mutually_exclusive_group(required=True)
    mode.add_argument("--once",action="store_true")
    mode.add_argument("--forever",action="store_true")
    work.add_argument("--kind", choices=KINDS)
    desktop=subs.add_parser("bind-desktop")
    for arg in ("tenant","agent","url"): desktop.add_argument(arg)
    args=p.parse_args()
    store=ReleaseSaaS(args.db)
    init(store)
    if args.command=="bind-desktop":
        bind_desktop(store,args.tenant,args.agent,args.url)
        return
    while True:
        found=work_one(store,args.kind)
        if args.once: return
        if not found: time.sleep(2)


if __name__=="__main__": main()
