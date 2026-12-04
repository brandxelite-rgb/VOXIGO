'use strict';
const assert=require('node:assert/strict');
const { chromium }=require('playwright');
const { spawn }=require('node:child_process');
const { once }=require('node:events');
const fs=require('node:fs'), os=require('node:os'), path=require('node:path');
const root=path.resolve(__dirname,'..');
const temp=fs.mkdtempSync(path.join(os.tmpdir(),'brandx-referral-browser-'));
const owner='qa-referral-owner-token-'+'u'.repeat(16);
const supervisor='qa-referral-platform-token-'+'p'.repeat(20);
const backend=String.raw`
import os
from http.server import ThreadingHTTPServer
import app
from release import ReleaseSaaS
from features import router
s=app.STORE=ReleaseSaaS(os.environ['QA_DB']);router.init(s);s.bootstrap('qa-company','Referral Test Company',os.environ['QA_OWNER'])
h=ThreadingHTTPServer(('127.0.0.1',0),app.Handler); print('QA_PORT='+str(h.server_port),flush=True);h.serve_forever()
`;
async function waitPort(child){
 return new Promise((resolve,reject)=>{
  let buf='';
  const timer=setTimeout(()=>reject(Error('Fixture startup timed out')),10000);
  child.once('error',e=>{clearTimeout(timer);reject(e);});
  child.once('exit',c=>{clearTimeout(timer);reject(Error('Fixture exited '+c));});
  child.stdout.on('data',chunk=>{buf+=chunk.toString();const m=buf.match(/QA_PORT=(\d+)\n/);if(m){clearTimeout(timer);resolve(Number(m[1]));}});
 });
}
async function login(page,base,token,mode='workspace'){
 await page.goto(base+'/');
 await page.locator('#access select[name=panel]').selectOption(mode);
 await page.locator('#access input[name=secret]').fill(token);
 await page.locator('#access button').click();
}
async function run(){
 let child,browser;
 try{
  child=spawn(process.env.PYTHON||'python3',['-u','-c',backend],{cwd:root,env:{
   PATH:process.env.PATH,HOME:process.env.HOME,SYSTEMROOT:process.env.SYSTEMROOT,
   QA_DB:path.join(temp,'referral.sqlite3'),QA_OWNER:owner,BRANDX_SUPER_ADMIN_TOKEN:supervisor,
   BRANDX_ENFORCE_PLAN_LIMITS:'0',BRANDX_RELEASE_MODE:'0',BRANDX_DISABLE_REFERRALS:'0'},stdio:['ignore','pipe','inherit']});
  const base='http://127.0.0.1:'+(await waitPort(child));
  const exe=process.env.CHROMIUM_PATH||process.env.BROWSER;
  browser=await chromium.launch({headless:true,...(exe?{executablePath:exe}:{})});
  const context=await browser.newContext();
  await context.route('**/*',r=>new URL(r.request().url()).origin===base?r.continue():r.abort());
  const referrer=await context.newPage(), applicant=await context.newPage(), admin=await context.newPage();
  const uncaught=[];
  [referrer,applicant,admin].forEach(p=>{p.setDefaultTimeout(7500);p.on('pageerror',e=>uncaught.push(String(e)));});
  await login(referrer,base,owner);
  await referrer.locator('#nav button[data-view=referrals]').click();
  await referrer.locator('#referral-generate').click();
  await referrer.waitForFunction(()=>document.querySelector('#referral-url')?.value.includes('/join?ref='));
  const invite=await referrer.locator('#referral-url').inputValue();
  await applicant.goto(invite);
  await applicant.locator('#signup input[name=company]').fill('Invited Test Company');
  await applicant.locator('#signup input[name=slug]').fill('invite-test-company');
  await applicant.locator('#signup input[name=email]').fill('owner@example.test');
  await applicant.locator('#signup button').click();
  await applicant.locator('#claim-secret pre').waitFor();
  const proof=(await applicant.locator('#claim-secret pre').textContent()).trim();
  assert(proof.length>=24);
  await applicant.locator('#claim button[value=status]').click();
  await applicant.getByText('Awaiting platform review.',{exact:true}).waitFor();
  await login(admin,base,supervisor,'platform');
  await admin.locator('#referral-review').getByText('Invited Test Company',{exact:true}).waitFor();
  admin.once('dialog',d=>d.accept());
  await admin.locator('#referral-review').getByRole('button',{name:'Approve request'}).click();
  await admin.getByText('Referral review saved.',{exact:true}).waitFor();
  await applicant.locator('#claim input[name=claim_token]').fill(proof);
  await applicant.locator('#claim button[value=claim]').click();
  await applicant.locator('#owner-secret pre').waitFor();
  const newOwner=(await applicant.locator('#owner-secret pre').textContent()).trim();
  await login(applicant,base,newOwner);
  await applicant.getByRole('heading',{name:'Invited Test Company'}).waitFor();
  await referrer.locator('#nav button[data-view=referrals]').click();
  await referrer.waitForFunction(()=>/Non-cash points\s*100/.test(document.querySelector('#referral-stats')?.innerText||''));
  assert.deepEqual(uncaught,[]);
  console.log('REFERRAL BROWSER PASS: company invitation, applicant signup, platform approval, workspace claim, new owner login, and one referral reward.');
 }finally{
  if(browser)await browser.close();
  if(child&&child.exitCode===null&&child.signalCode===null){const done=once(child,'exit');child.kill();await done;}
  fs.rmSync(temp,{recursive:true,force:true});
 }
}
run().catch(e=>{console.error(e);process.exitCode=1;});
