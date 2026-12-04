'use strict';
// Offline browser QA against real routes plus a synthetic upstream-error fixture.
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn,execFileSync}=require('node:child_process');
const {once}=require('node:events');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const ROOT=path.resolve(__dirname,'..');
const token='synthetic-qa-token-not-for-production';
const dbdir=fs.mkdtempSync(path.join(os.tmpdir(),'brandx-qa-ui-'));
const python=process.env.PYTHON||'python3';

const fixture=String.raw`
import json,os
from http.server import ThreadingHTTPServer
import app
from release import ReleaseSaaS
from core import uid,utc
from features import router
store=ReleaseSaaS(os.environ["QA_DB"])
store.bootstrap("brandx","Brandx QA",os.environ["QA_TOKEN"])
router.init(store)
app.STORE=store
with store.tx(True) as db:
    agent=db.execute("SELECT id FROM agents WHERE tenant='brandx' AND role='creative'").fetchone()["id"]
    db.execute("INSERT INTO edit_video_jobs VALUES(?,?,?,'failed',?,?,NULL,?,NULL,?,NULL)",(uid(),"brandx",agent,json.dumps({"aspect":"square","clips":[]}),json.dumps({"error":"QA fixture: source clip is too short"}),utc(),utc()))
server=ThreadingHTTPServer(("127.0.0.1",0),app.Handler)
print("QA_BASE=http://127.0.0.1:"+str(server.server_port),flush=True)
server.serve_forever()
`;
function randomReady(child){
 return new Promise((resolve,reject)=>{
  let lines='';
  const timeout=setTimeout(()=>reject(Error('Timed out waiting for the local QA server')),15000);
  child.once('error',e=>{clearTimeout(timeout);reject(e);});
  child.once('exit',code=>{clearTimeout(timeout);reject(Error('QA server exited with code '+code));});
  child.stdout.on('data',chunk=>{
    lines+=chunk.toString();const m=lines.match(/QA_BASE=(http:\/\/127\.0\.0\.1:[0-9]+)\n/);
    if(m){clearTimeout(timeout);resolve(m[1]);}
  });
 });
}
async function stop(child){
 if(!child||child.exitCode!==null||child.signalCode!==null)return;
 const exited=once(child,'exit');child.kill();const forced=setTimeout(()=>child.kill('SIGKILL'),2500);
 try{await exited;}finally{clearTimeout(forced);}
}
async function present(page,sel,message){
 await page.waitForFunction(([s,m])=>document.querySelector(s)?.textContent.includes(m),[sel,message]);
}
async function tab(page,id){
 await page.locator('#nav button[data-view='+id+']').click();
 await page.locator('#view-'+id).waitFor({state:'visible'});
 assert.equal(await page.locator('#nav button[data-view='+id+']').getAttribute('aria-current'),'page');
}
async function noOverflow(page){
 const widths=await page.evaluate(()=>[document.documentElement.scrollWidth,document.documentElement.clientWidth]);
 assert(widths[0]<=widths[1]+1,'Horizontal page overflow: '+widths.join(' > '));
}
async function apiSmoke(base){
 const req=(route,body)=>fetch(base+route,{method:body===undefined?'GET':'POST',
   headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body)});
 const get=async(route,body)=>{const r=await req(route,body);assert(r.ok,route+' HTTP '+r.status);return r.json();};
 const html=await fetch(base+'/');assert(html.ok);assert((await html.text()).includes('view-mediastudio'));
 const me=await get('/api/v2/me');assert.equal(me.role,'owner');
 const ws=await get('/api/workspace');
 const agent=role=>ws.agents.find(a=>a.role===role).id;
 const catalog=await get('/api/full/skills');
 const specialist=catalog.skills.find(s=>s.title==='Lead qualification score');
 const report=await get('/api/full/skills/run',{agent:agent('sales'),skill:specialist.id,input:JSON.stringify(specialist.example),format:'json'});
 assert(Number.isFinite(report.report.score_out_of_100));
 const growth=await get('/api/full/skills/run',{agent:agent('marketing'),skill:'marketing_campaign',input:'A local service launch.'});
 assert.equal(growth.report.title,'Digital Marketing Campaign');
 const error=await req('/api/full/skills/run',{agent:agent('sales'),skill:specialist.id,input:'invalid JSON'});
 assert([400,422].includes(error.status));assert.equal(typeof (await error.json()).error,'string');
 const videos=await get('/api/full/video');
 assert.equal(videos.jobs.find(j=>j.agent===agent('creative')).result.error,'QA fixture: source clip is too short');
 const project=await get('/api/full/coding',{agent:agent('creative'),template:'tasks',name:'API QA'});
 const zip=await req('/api/full/coding/download?id='+project.id);
 assert(zip.ok);assert.equal(Buffer.from(await zip.arrayBuffer()).subarray(0,4).toString('hex'),'504b0304');
 console.log('API PASS: real sign-in fixture, specialist/growth reports, actionable JSON error, video state, and source ZIP.');
}
async function run(){
 let browser,child;
 try{
  const env={PATH:process.env.PATH,HOME:process.env.HOME,SYSTEMROOT:process.env.SYSTEMROOT,
   QA_TOKEN:token,QA_DB:path.join(dbdir,'qa.sqlite3'),BRANDX_RELEASE_MODE:'0',
   BRANDX_ENABLE_AGENT_WORKSPACE:'1',BRANDX_ENABLE_VIDEO_TOOLS:'1'};
  child=spawn(python,['-u','-c',fixture],{cwd:ROOT,env,stdio:['ignore','pipe','inherit']});
  const base=await randomReady(child);
  await apiSmoke(base);
  if(process.argv.includes('--api-only'))return;
  const executablePath=process.env.CHROMIUM_PATH||process.env.BROWSER||undefined;
  browser=await chromium.launch({headless:true, ...(executablePath?{executablePath}:{}),args:['--disable-background-networking']});
  const context=await browser.newContext({viewport:{width:1280,height:700}});
  await context.route('**/*',route=>new URL(route.request().url()).origin===base?route.continue():route.abort());
  const page=await context.newPage();
  page.setDefaultTimeout(6500);
  const uncaught=[];
  page.on('pageerror',e=>uncaught.push(String(e)));
  await page.goto(base+'/');
  await page.locator('#access input[name=secret]').fill('wrong-token');
  await page.locator('#access button').click();
  await present(page,'#access .form-feedback','Invalid access token');
  assert(await page.locator('#access .form-feedback').isVisible());
  await page.locator('#access input[name=secret]').fill(token);
  await page.locator('#access button').click();
  await present(page,'#page-title','Brandx QA');
  assert.equal(await page.locator('#access .form-feedback').count(),0);

  await tab(page,'skillcenter');
  await page.locator('#skill-agent').selectOption({label:'Sales'});
  await page.locator('#skill-run select[name=skill]').selectOption({label:'Lead qualification score'});
  await page.locator('#skill-example').click();
  assert.equal(await page.locator('#skill-run select[name=format]').inputValue(),'json');
  await page.locator('#skill-run-now').click();
  await present(page,'#skill-result','score_out_of_100');
  await page.locator('#skill-agent').selectOption({label:'Marketing'});
  await page.locator('#skill-run select[name=skill]').selectOption('marketing_campaign');
  assert.equal(await page.locator('#skill-run select[name=format]').inputValue(),'auto');
  await page.locator('#skill-run textarea[name=input]').fill('A consent-aware launch for a new local service.');
  await page.locator('#skill-run-now').click();
  await present(page,'#skill-result','Digital Marketing Campaign');

  const gateway=route=>route.fulfill({status:502,contentType:'text/html',body:'<html>synthetic gateway failure</html>'});
  await page.route(base+'/api/full/skills/run',gateway);
  await page.locator('#skill-run-now').click();
  await present(page,'#skill-run .form-feedback','HTTP 502');
  assert.equal(await page.locator('#skill-run textarea[name=input]').inputValue(),'A consent-aware launch for a new local service.');
  assert(await page.locator('#skill-run .form-feedback').isVisible());
  await page.unroute(base+'/api/full/skills/run',gateway);
  await page.locator('#skill-run-now').click();
  await present(page,'#skill-result','Digital Marketing Campaign');
  assert.equal(await page.locator('#skill-run .form-feedback').count(),0);

  await tab(page,'mediastudio');
  await page.locator('#media-studio-agent').selectOption({label:'Creative'});
  await present(page,'#video-studio-jobs','QA fixture: source clip is too short');
  const disabledUploads=route=>route.fulfill({status:200,json:{enabled:false,jobs:[],desktops:[]}});
  await page.route(base+'/api/full/workspace',disabledUploads);
  await page.locator('#media-studio-refresh').click();
  await present(page,'#media-studio-state','source uploads are unavailable');
  assert(await page.locator('#video-studio button').isDisabled());
  await page.unroute(base+'/api/full/workspace',disabledUploads);

  const png=path.join(dbdir,'source.png'), resized=path.join(dbdir,'resized.png');
  execFileSync(python,['-c','from PIL import Image; import sys; Image.new("RGB", (32, 24), (30, 80, 120)).save(sys.argv[1])',png],
    {cwd:ROOT,env,timeout:5000});
  await page.locator('#photo-studio input[name=file]').setInputFiles(png);
  await page.locator('#photo-studio input[name=width]').fill('16');
  await page.locator('#photo-studio input[name=height]').fill('12');
  await page.locator('#photo-studio button').click();
  await present(page,'#notice','Photo render queued');
  execFileSync(python,['-m','features.photo_tools','--db',env.QA_DB,'--once'],{cwd:ROOT,env,timeout:10000});
  await page.locator('#media-studio-refresh').click();
  const photoButton=page.locator('#photo-studio-jobs').getByRole('button',{name:'Download photo'});
  await photoButton.waitFor();
  const photoDownload=page.waitForEvent('download');
  await photoButton.click();
  const photo=await photoDownload;
  assert.equal(photo.suggestedFilename(),'voxigo-photo.png');
  await photo.saveAs(resized);
  const image=fs.readFileSync(resized);
  assert.equal(image.subarray(0,8).toString('hex'),'89504e470d0a1a0a');
  assert.deepEqual([image.readUInt32BE(16),image.readUInt32BE(20)],[16,12]);

  await tab(page,'builder');
  await page.locator('#builder-project-create input[name=name]').fill('Browser QA Project');
  await page.locator('#builder-project-create select[name=template]').selectOption('tasks');
  await page.locator('#builder-project-create button').click();
  await page.locator('#builder-project-work').waitFor({state:'visible'});
  await present(page,'#notice','Starter project created.');
  const download=page.waitForEvent('download');
  await page.locator('#builder-project-download').click();
  const zip=await download;
  assert.equal(zip.suggestedFilename(),'voxigo-project.zip');
  await zip.saveAs(path.join(dbdir,'export.zip'));
  const magic=fs.readFileSync(path.join(dbdir,'export.zip')).subarray(0,4).toString('hex');
  assert.equal(magic,'504b0304');

  const sampleDestination='+12025550138';
  const voiceReply={enabled:true,callbacks_enabled:false,calls:[
    {id:'test-call',agent:'test-agent',state:'accepted'},{id:'no-target',agent:'other-agent',state:'accepted'}],
    transfers:[{agent:'test-agent',transfer_to:sampleDestination}]};
  let transfer;
  await page.route(base+'/api/full/voice',route=>route.fulfill({status:200,json:voiceReply}));
  await page.route(base+'/api/full/voice/transfer',route=>{
    transfer=route.request().postDataJSON();return route.fulfill({status:200,json:{state:'transfer_submitted'}});
  });
  await tab(page,'integrations');
  const transferButton=page.locator('#full-calls').getByRole('button',{name:'Transfer to human'});
  await transferButton.waitFor();assert.equal(await transferButton.count(),1);
  let shownConfirm='';
  page.once('dialog',d=>{shownConfirm=d.message();return d.accept();});
  await transferButton.click();
  await present(page,'#notice','Transfer submitted');
  assert(shownConfirm.includes(sampleDestination));
  assert.deepEqual(transfer,{call_id:'test-call',expected_target:sampleDestination,approved:true});

  await page.setViewportSize({width:390,height:780});
  for(const id of ['agents','integrations','builder','skillcenter','mediastudio']){
    await tab(page,id);await noOverflow(page);
  }
  await page.locator('#exit').click();
  await page.locator('#login').waitFor({state:'visible'});
  assert.deepEqual(uncaught,[]);
  console.log('BROWSER PASS: sign-in/errors, specialist and growth reports, failed video details, upload gating, real photo upload/edit/download, coding ZIP, transfer confirmation, mobile navigation/sign-out.');
 }finally{
  if(browser)await browser.close();
  await stop(child);
  fs.rmSync(dbdir,{recursive:true,force:true});
 }
}
run().catch(e=>{console.error(e);process.exitCode=1;});
