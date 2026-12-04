"""Per-agent offline photo editing with bounded SQLite upload and job state."""
import argparse
import base64
import binascii
import io
import json
import math
import re
import time
from urllib.parse import parse_qs,urlsplit

from core import Failure,uid,utc,value
try:
    from PIL import Image,ImageEnhance,ImageOps,UnidentifiedImageError
except ImportError:
    Image=ImageEnhance=ImageOps=None
    UnidentifiedImageError=OSError

PREFIX='/api/full/photo'
MAX_BYTES=8*1024*1024
MAX_CHUNK=160*1024
MAX_PIXELS=12_000_000
MAX_DIM=4096
TENANT_BYTES=80*1024*1024
MODES={'image/png':'PNG','image/jpeg':'JPEG'}
MAGIC={'image/png':b'\x89PNG\r\n\x1a\n','image/jpeg':b'\xff\xd8\xff'}
ALIASES={'png':'image/png','jpeg':'image/jpeg'}
IDENT=re.compile(r'[a-f0-9]{32}')

def init(store):
    with store.tx(True) as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS photo_assets(id TEXT PRIMARY KEY,tenant TEXT NOT NULL REFERENCES tenants(id),agent TEXT NOT NULL REFERENCES agents(id), kind TEXT NOT NULL,
          mime TEXT NOT NULL,state TEXT NOT NULL,expected INTEGER NOT NULL,received INTEGER NOT NULL,blob BLOB,width INTEGER,height INTEGER,created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS photo_chunks(asset TEXT NOT NULL REFERENCES photo_assets(id) ON DELETE CASCADE,offset INTEGER NOT NULL,blob BLOB NOT NULL,
          PRIMARY KEY(asset,offset));
        CREATE TABLE IF NOT EXISTS photo_jobs(id TEXT PRIMARY KEY, tenant TEXT NOT NULL REFERENCES tenants(id),agent TEXT NOT NULL REFERENCES agents(id),
          source TEXT NOT NULL REFERENCES photo_assets(id),output TEXT REFERENCES photo_assets(id),operations TEXT NOT NULL,format TEXT NOT NULL,
          state TEXT NOT NULL,lease TEXT,lease_expires INTEGER,attempts INTEGER NOT NULL,error TEXT,created INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS photo_assets_tenant ON photo_assets(tenant,agent,created);
        CREATE INDEX IF NOT EXISTS photo_jobs_sched ON photo_jobs(state,created);
        """)

def _number(d,k,low,hi):
    x=d.get(k)
    if type(x) is not int or not low<=x<=hi:
        raise Failure(f'{k} must be an integer from {low} to {hi}')
    return x

def _amount(d,k,low,hi):
    x=d.get(k)
    if type(x) not in (int,float) or not low<=x<=hi or not math.isfinite(x):
        raise Failure(f'{k} must be a finite number from {low} to {hi}')
    return x

def _key(s):
    if not isinstance(s,str) or not IDENT.fullmatch(s):raise Failure('Invalid photo reference')
    return s

def _agent(c,t,a):
    if not c.execute('SELECT 1 FROM agents WHERE tenant=? AND id=? AND enabled=1',(t,_key(a))).fetchone():
        raise Failure('Active agent not found in this company',404)

def _asset(c,t,a,i):
    r=c.execute('SELECT id,kind,mime,state,expected,received,width,height,created FROM photo_assets WHERE tenant=? AND agent=? AND id=?',(t,a,_key(i))).fetchone()
    if not r:raise Failure('Photo asset not found',404)
    return r

def _quota(c,t,extra):
    count,total=c.execute('SELECT COUNT(*),COALESCE(SUM(expected),0) FROM photo_assets WHERE tenant=?',(t,)).fetchone()
    if count>=100 or total+extra>TENANT_BYTES:raise Failure('Company photo storage quota reached',409)

def begin(store,t,d):
    a=value(d,'agent',32); mime=value(d,'mime',30); expected=_number(d,'bytes',1,MAX_BYTES)
    if mime not in MODES:raise Failure('Upload a PNG or JPEG image')
    i=uid()
    with store.tx(True) as c:
        _agent(c,t,a);_quota(c,t,expected)
        pending=c.execute("SELECT COUNT(*) FROM photo_assets WHERE tenant=? AND state='uploading'",(t,)).fetchone()[0]
        if pending>=8:raise Failure('Too many unfinished photo uploads',409)
        c.execute("INSERT INTO photo_assets VALUES (?,?,?,'source',?,'uploading',?,0,NULL,NULL,NULL,?)",(i,t,a,mime,expected,utc()))
    return {'id':i,'chunk_bytes':MAX_CHUNK,'received':0,'expected':expected}

def add_chunk(store,t,d):
    a=value(d,'agent',32);i=value(d,'id',32); offset=_number(d,'offset',0,MAX_BYTES-1)
    encoded=value(d,'data',4*((MAX_CHUNK+2)//3))
    try:
        blob=base64.b64decode(encoded,validate=True)
    except (binascii.Error,ValueError):
        raise Failure('Invalid base64 photo chunk') from None
    if not blob or len(blob)>MAX_CHUNK:raise Failure('Photo chunk size is out of range')
    with store.tx(True) as c:
        _agent(c,t,a); r=_asset(c,t,a,i)
        if r['state']!='uploading' or r['kind']!='source':raise Failure('Upload is no longer accepting chunks',409)
        if offset!=r['received'] or offset+len(blob)>r['expected']:raise Failure('Unexpected chunk offset or byte count',409)
        c.execute('INSERT INTO photo_chunks VALUES (?,?,?)',(i,offset,blob))
        c.execute('UPDATE photo_assets SET received=? WHERE id=?',(offset+len(blob),i))
    return {'id':i,'received':offset+len(blob)}

def seal(store,t,d):
    a=value(d,'agent',32);i=value(d,'id',32)
    with store.tx(True) as c:
        _agent(c,t,a); r=_asset(c,t,a,i)
        if r['kind']=='source' and r['state']=='ready':
            return {'id':i,'state':'ready'}
        if r['state']!='uploading' or r['received']!=r['expected']:raise Failure('Photo upload is incomplete',409)
        blob=b''.join(row[0] for row in c.execute('SELECT blob FROM photo_chunks WHERE asset=? ORDER BY offset',(i,)))
        if len(blob)!=r['expected'] or not blob.startswith(MAGIC[r['mime']]):raise Failure('Image signature does not match the declared type')
        c.execute("UPDATE photo_assets SET blob=?,state='ready' WHERE id=?",(blob,i))
        c.execute('DELETE FROM photo_chunks WHERE asset=?',(i,))
        store.log(c,t,'photo.sealed',i)
    return {'id':i,'state':'ready'}

def validate_ops(operations):
    if not isinstance(operations,list) or not 1<=len(operations)<=8:raise Failure('Choose between one and eight photo operations')
    valid=[]
    for op in operations:
        if not isinstance(op,dict):raise Failure('Each photo operation must be an object')
        k=value(op,'type',24)
        d={'type':k}
        if k=='crop':
            d.update(x=_number(op,'x',0,MAX_DIM-1),y=_number(op,'y',0,MAX_DIM-1),
                     width=_number(op,'width',1,MAX_DIM),height=_number(op,'height',1,MAX_DIM))
        elif k=='resize':
            d.update(width=_number(op,'width',1,MAX_DIM),height=_number(op,'height',1,MAX_DIM))
        elif k=='rotate':
            d.update(degrees=_number(op,'degrees',-270,270))
            if d['degrees']%90:raise Failure('Rotation must be a multiple of 90 degrees')
        elif k in ('brightness','contrast'):
            d.update(factor=_amount(op,'factor',0.1,3))
        elif k=='convert':
            pass
        else:raise Failure('Unsupported photo operation')
        if set(op)!=set(d):raise Failure('Unknown operation parameters')
        valid.append(d)
    return valid

def queue(store,t,d):
    a=value(d,'agent',32);source=value(d,'asset',32);fmt=value(d,'format',8)
    if fmt not in ALIASES:raise Failure('Choose png or jpeg as the export format')
    steps=validate_ops(d.get('operations'))
    if Image is None:raise Failure('Pillow photo worker dependency unavailable',503)
    i=uid()
    with store.tx(True) as c:
        _agent(c,t,a);r=_asset(c,t,a,source)
        if r['state']!='ready':raise Failure('Source image is not ready',409)
        count=c.execute("SELECT COUNT(*) FROM photo_jobs WHERE tenant=? AND state IN ('queued','running')",(t,)).fetchone()[0]
        if count>=20:raise Failure('Too many active photo jobs',409)
        c.execute("INSERT INTO photo_jobs VALUES (?,?,?,?,NULL,?,?,'queued',NULL,NULL,0,NULL,?)",
                  (i,t,a,source,json.dumps(steps,separators=(',',':')),fmt,utc()))
        store.log(c,t,'photo.queued',i)
    return {'id':i,'state':'queued'}

def dashboard(store,t,a):
    with store.tx() as c:
        _agent(c,t,a)
        assets=[dict(r) for r in c.execute("""SELECT id,kind,mime,state,expected,received,width,height,created FROM photo_assets
             WHERE tenant=? AND agent=? ORDER BY created DESC,id LIMIT 100""",(t,a))]
        jobs=[dict(r) for r in c.execute("""SELECT id,source,output,format,state,error,created FROM photo_jobs
             WHERE tenant=? AND agent=? ORDER BY created DESC,id LIMIT 100""",(t,a))]
    return {'assets':assets,'jobs':jobs,'available':Image is not None}

def download(store,t,a,i):
    with store.tx() as c:
        _agent(c,t,a);r=_asset(c,t,a,i)
        if r['kind']!='output' or r['state']!='ready':raise Failure('Edited photo not ready',409)
        blob=c.execute('SELECT blob FROM photo_assets WHERE tenant=? AND agent=? AND id=?',(t,a,i)).fetchone()[0]
    return r['mime'],blob

def remove(store,t,d):
    a=value(d,'agent',32);i=value(d,'id',32)
    with store.tx(True) as c:
        _agent(c,t,a);_asset(c,t,a,i)
        referenced=c.execute('SELECT 1 FROM photo_jobs WHERE tenant=? AND agent=? AND (source=? OR output=?) AND state IN (\'queued\',\'running\')',(t,a,i,i)).fetchone()
        if referenced:raise Failure('A queued or running job still needs this photo',409)
        c.execute('DELETE FROM photo_jobs WHERE tenant=? AND agent=? AND (source=? OR output=?)',(t,a,i,i))
        c.execute('DELETE FROM photo_assets WHERE tenant=? AND agent=? AND id=?',(t,a,i))
        store.log(c,t,'photo.deleted',i)
    return {'id':i,'deleted':True}

def _pixels(width,height):
    if not (1<=width<=MAX_DIM and 1<=height<=MAX_DIM and width*height<=MAX_PIXELS):
        raise Failure('Photo exceeds allowed dimensions or pixel count')

class _BoundedOutput(io.BytesIO):
    def write(self,content):
        if self.tell()+len(content)>MAX_BYTES:raise Failure('Photo export exceeds 8 MiB; reduce its dimensions')
        return super().write(content)

def render(blob,mime,steps,fmt):
    if Image is None:raise Failure('Pillow photo worker dependency unavailable',503)
    if mime not in MODES or fmt not in ALIASES or not 1<=len(blob)<=MAX_BYTES or not blob.startswith(MAGIC[mime]):
        raise Failure('Photo file does not match a supported format')
    try:
        with Image.open(io.BytesIO(blob),formats=[MODES[mime]]) as source:
            _pixels(*source.size)
            if getattr(source,'n_frames',1)!=1:raise Failure('Only single-frame photos are supported')
            source.load()
            with ImageOps.exif_transpose(source) as upright:
                _pixels(*upright.size)
                image=upright.convert('RGBA')
        for d in validate_ops(steps):
            k=d['type']
            if k=='convert':continue
            w,h=image.size
            if k=='crop':
                x,y,nw,nh=d['x'],d['y'],d['width'],d['height']
                if x+nw>w or y+nh>h:raise Failure('Crop falls outside photo bounds after prior operations')
                out=image.crop((x,y,x+nw,y+nh))
            elif k=='resize':
                _pixels(d['width'],d['height'])
                out=image.resize((d['width'],d['height']),Image.Resampling.LANCZOS)
            elif k=='rotate':
                turns=(d['degrees']//90)%4
                if not turns:continue
                out=image.transpose((Image.Transpose.ROTATE_90,Image.Transpose.ROTATE_180,Image.Transpose.ROTATE_270)[turns-1])
            else:
                alpha=image.getchannel('A')
                rgb=image.convert('RGB')
                enhanced=(ImageEnhance.Brightness if k=='brightness' else ImageEnhance.Contrast)(rgb).enhance(d['factor'])
                enhanced.putalpha(alpha)
                alpha.close();rgb.close()
                out=enhanced
            image.close()
            image=out
        _pixels(*image.size)
        w,h=image.size
        if fmt=='jpeg':
            bg=Image.new('RGBA',image.size,'white')
            bg.alpha_composite(image)
            clean=bg.convert('RGB')
            bg.close()
        else:
            clean=Image.new('RGBA',image.size)
            clean.paste(image)
        image.close()
        with clean,_BoundedOutput() as buf:
            clean.save(buf,format=MODES[ALIASES[fmt]],**({'quality':90} if fmt=='jpeg' else {}))
            return buf.getvalue(),w,h
    except (OSError,ValueError,Image.DecompressionBombError,UnidentifiedImageError) as exc:
        raise Failure('Photo is corrupt, unsupported, or exceeds safe decoding limits') from None

def _claim(store):
    t=utc()
    with store.tx(True) as c:
        c.execute("UPDATE photo_jobs SET state='failed',error='Worker retry limit reached',lease=NULL,lease_expires=NULL WHERE state='running' AND lease_expires<? AND attempts>=3",(t,))
        j=c.execute("""SELECT j.* FROM photo_jobs j JOIN agents a ON a.id=j.agent AND a.tenant=j.tenant
                WHERE a.enabled=1 AND NOT EXISTS(SELECT 1 FROM locked_tenants l WHERE l.tenant=j.tenant)
                AND (j.state='queued' OR (j.state='running' AND j.lease_expires<? )) AND j.attempts<3 ORDER BY j.created,j.id LIMIT 1""",(t,)).fetchone()
        if not j:return None
        lease=uid()
        c.execute("UPDATE photo_jobs SET state='running',lease=?,lease_expires=?,attempts=attempts+1 WHERE id=?",(lease,t+180,j['id']))
    return dict(j)|{'lease':lease}

def run_one(store):
    j=_claim(store)
    if not j:return False
    t,a,i=j['tenant'],j['agent'],j['id']
    try:
        with store.tx() as c:
            src=c.execute("SELECT mime,blob FROM photo_assets WHERE tenant=? AND agent=? AND id=? AND state='ready'",(t,a,j['source'])).fetchone()
        if not src:raise Failure('Source photo unavailable')
        out,w,h=render(src['blob'],src['mime'],json.loads(j['operations']),j['format'])
        with store.tx(True) as c:
            if not c.execute("SELECT 1 FROM photo_jobs WHERE id=? AND lease=? AND state='running'",(i,j['lease'])).fetchone():return True
            _quota(c,t,len(out))
            aout=uid()
            c.execute("INSERT INTO photo_assets VALUES (?,?,?,'output',?,'ready',?,?,?,?,?,?)",(aout,t,a,ALIASES[j['format']],len(out),len(out),out,w,h,utc()))
            c.execute("UPDATE photo_jobs SET state='ready',output=?,lease=NULL,lease_expires=NULL WHERE id=? AND lease=?",(aout,i,j['lease']))
            store.log(c,t,'photo.ready',i)
    except Failure as exc:
        with store.tx(True) as c:
            c.execute("UPDATE photo_jobs SET state='failed',error=?,lease=NULL,lease_expires=NULL WHERE id=? AND lease=?",
                      (str(exc),i,j['lease']))
    except Exception:
        with store.tx(True) as c:
            c.execute("UPDATE photo_jobs SET state='failed',error='Photo processing failed',lease=NULL,lease_expires=NULL WHERE id=? AND lease=?",(i,j['lease']))
    return True

def route(handler,store,method,path):
    if path!=PREFIX and not path.startswith(PREFIX+'/'):return False
    t=handler.auth(True)['tenant']
    suffix=path[len(PREFIX):]
    if method=='GET':
        args=parse_qs(urlsplit(handler.path).query,max_num_fields=8)
        a=args.get('agent',[''])[0]
        if suffix=='/download':
            mime,blob=download(store,t,a,args.get('id',[''])[0])
            handler.reply(data=blob,typ=mime)
        elif not suffix:
            handler.reply(data=dashboard(store,t,a))
        else:raise Failure('Unknown photo endpoint',404)
    elif method=='POST':
        action={'/upload':begin,'/chunk':add_chunk,'/seal':seal,'/jobs':queue,'/remove':remove}.get(suffix)
        if not action:raise Failure('Unknown photo endpoint',404)
        handler.reply(data=action(store,t,handler.json_body(handler.body())))
    else:raise Failure('Unknown photo endpoint',404)
    return True

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db',required=True)
    p.add_argument('--once',action='store_true')
    args=p.parse_args()
    if Image is None:p.error('Pillow dependency missing')
    from release import ReleaseSaaS
    store=ReleaseSaaS(args.db)
    init(store)
    if args.once:
        run_one(store)
    else:
        while True:
            if not run_one(store):time.sleep(2)

if __name__=='__main__':main()
