const {chromium}=require('playwright');
const {spawn,execFileSync}=require('node:child_process');
const fs=require('node:fs');const os=require('node:os');const path=require('node:path');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'brandx-ui-'));const db=path.join(dir,'pilot.db');
const token='browser-test-token-not-for-production';
const python=process.env.PYTHON||'python3', origin='http://127.0.0.1:18357';
execFileSync(python,['app.py','--db',db,'init','brandx','Brandx Smoke'],{env:{...process.env,BRANDX_BOOTSTRAP_TOKEN:token}});
const p=spawn(python,['app.py','--db',db,'serve','--port','18357'],{stdio:'ignore'});
(async()=>{let browser;
try{
  for(let i=0;i<40;i++){try{if((await fetch(origin+'/health')).ok)break;}catch{}await new Promise(r=>setTimeout(r,100));}
  browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||'/usr/bin/chromium',headless:true});
  const page=await browser.newPage();const errs=[];page.on('pageerror',e=>errs.push(e.message));
  await page.goto(origin+'/operations');await page.locator('#token').fill(token);
  await page.getByRole('button',{name:'Open workspace'}).click();
  await page.getByRole('heading',{name:'Brandx Smoke'}).waitFor();
  await page.locator('#agent [name=name]').fill('Nila Sales');
  await page.locator('#agent [name=role]').selectOption('sales');
  await page.locator('#agent [name=voice]').selectOption('warm');
  await page.locator('#agent [name=avatar]').selectOption('🎧');
  await page.getByRole('button',{name:'Save agent'}).click();
  await page.getByRole('heading',{name:'🎧 Nila Sales'}).waitFor();
  await page.locator('#test select').selectOption({label:'Nila Sales'});
  await page.locator('#test textarea').fill('I need a quote for a company site');
  await page.getByRole('button',{name:'Simulate incoming message'}).click();
  await page.getByText('Demo lead created.').waitFor();
  await page.locator('#quote [name=amount]').fill('14500');
  await page.locator('#quote [name=body]').fill('Company website design');
  await page.getByRole('button',{name:'Save quote'}).click();
  const approval=page.getByRole('button',{name:'Approve this exact version'});
  await approval.waitFor();
  page.once('dialog',async d=>{await d.accept();});
  await approval.click();
  await page.getByText('Quote approved. Nothing sent.').waitFor();
  if(errs.length)throw Error(errs.join('; '));
  console.log('Browser smoke passed: sign-in, agent creation, name/voice/avatar, demo lead, quote and owner approval.');
} finally {if(browser)await browser.close();p.kill();await new Promise(r=>p.once('exit',r));fs.rmSync(dir,{recursive:true,force:true});}
})().catch(e=>{console.error(e);process.exitCode=1;});
