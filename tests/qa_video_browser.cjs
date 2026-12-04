'use strict';
// Two synthetic clips through the real Media Studio, render worker and download.
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn,execFileSync}=require('node:child_process');
const {once}=require('node:events');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const root=path.resolve(__dirname,'..');
const temp=fs.mkdtempSync(path.join(os.tmpdir(),'brandx-browser-video-'));
const python=process.env.PYTHON||'python3';
const key='synthetic-video-qa-token-'+'v'.repeat(20);
const db=path.join(temp,'video.sqlite3');
const env={PATH:process.env.PATH,HOME:process.env.HOME,SYSTEMROOT:process.env.SYSTEMROOT,
 QA_TOKEN:key,QA_DB:db,BRANDX_RELEASE_MODE:'0',BRANDX_ENABLE_AGENT_WORKSPACE:'1',BRANDX_ENABLE_VIDEO_TOOLS:'1',BRANDX_ENFORCE_PLAN_LIMITS:'0'};
const fixture=String.raw`
import os
from http.server import ThreadingHTTPServer
import app
from release import ReleaseSaaS
from features import router
s=app.STORE=ReleaseSaaS(os.environ['QA_DB']);router.init(s)
s.bootstrap('qa-video','Video QA',os.environ['QA_TOKEN'])
h=ThreadingHTTPServer(('127.0.0.1',0),app.Handler);print('QA_PORT='+str(h.server_port),flush=True);h.serve_forever()
`;
function portFor(p){
 return new Promise((resolve,reject)=>{
  const timer=setTimeout(()=>reject(Error('Server start timed out.')),10000);let b='';
  p.once('error',e=>{clearTimeout(timer);reject(e);});
  p.once('exit',c=>{clearTimeout(timer);reject(Error('Server exited '+c));});
  p.stdout.on('data',v=>{b+=v.toString();const m=b.match(/QA_PORT=(\d+)\n/);if(m){clearTimeout(timer);resolve(m[1]);}});
 });
}
async function run(){
 let browser,child;
 try{
   const files=['blue','red'].map((color,i)=>{
     const name=path.join(temp,'clip'+i+'.mp4');
     execFileSync('ffmpeg',['-hide_banner','-loglevel','error','-f','lavfi','-i','color=c='+color+':s=320x240:r=24',
       '-f','lavfi','-i','sine=frequency='+(440+220*i)+':sample_rate=48000','-t','1.4','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac','-movflags','+faststart',name]);
     return name;
   });
   child=spawn(python,['-u','-c',fixture],{cwd:root,env,stdio:['ignore','pipe','inherit']});
   const base='http://127.0.0.1:'+(await portFor(child));
   const exe=process.env.CHROMIUM_PATH||process.env.BROWSER;
   browser=await chromium.launch({headless:true,...(exe?{executablePath:exe}:{})});
   const ctx=await browser.newContext();
   await ctx.route('**/*',r=>new URL(r.request().url()).origin===base?r.continue():r.abort());
   const page=await ctx.newPage();page.setDefaultTimeout(8000);
   const errs=[];
   page.on('pageerror',e=>errs.push(String(e)));
   await page.goto(base+'/');
   await page.locator('#access input[name=secret]').fill(key);
   await page.locator('#access button').click();
   await page.locator('#nav button[data-view=mediastudio]').click();
   await page.locator('#media-studio-agent').selectOption({label:'Creative'});
   await page.locator('#video-studio input[name=files]').setInputFiles(files);
   await page.locator('#video-studio input[name=duration_0]').fill('0.7');
   await page.locator('#video-studio input[name=duration_1]').fill('0.8');
   await page.locator('#video-studio input[name=volume_1]').fill('0');
   await page.locator('#video-studio input[name=fade_in_0]').fill('0.15');
   await page.locator('#video-studio select[name=aspect]').selectOption('square');
   await page.locator('#video-studio select[name=fps]').selectOption('24');
   await page.locator('#video-studio button').click();
   await page.waitForFunction(()=>document.querySelector('#notice')?.textContent.includes('Video render queued'));
   execFileSync(python,['-m','features.video_tools','--db',db,'work','--once'],{cwd:root,env});
   await page.locator('#media-studio-refresh').click();
   const btn=page.getByRole('button',{name:'Download video',exact:true});await btn.waitFor();
   const pending=page.waitForEvent('download');await btn.click();const dl=await pending;
   const f=path.join(temp,'browser-export.mp4');await dl.saveAs(f);
   const probe=JSON.parse(execFileSync('ffprobe',['-v','error','-show_streams','-show_format','-of','json',f],{encoding:'utf8'}));
   const video=probe.streams.find(s=>s.codec_type==='video');
   assert(video&&video.width===video.height);assert.equal(video.avg_frame_rate,'24/1');
   assert(probe.streams.some(s=>s.codec_type==='audio'));
   assert(Number(probe.format.duration)>=1.45&&Number(probe.format.duration)<=1.8);
   assert.deepEqual(errs,[]);
   console.log('VIDEO BROWSER PASS: two file uploads, clip order/trim, fade and mute settings, worker render, downloaded square 24fps MP4 verified by ffprobe.');
 }finally{
   if(browser)await browser.close();
   if(child&&child.exitCode===null&&child.signalCode===null){const done=once(child,'exit');child.kill();await done;}
   fs.rmSync(temp,{recursive:true,force:true});
 }
}
run().catch(e=>{console.error(e);process.exitCode=1;});
