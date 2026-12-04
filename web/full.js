'use strict';
const fullEndpoints={voice:'Voice',workspace:'Agent workspace',connectors:'Google and ERP',notifications:'Notifications',billing:'Billing'};
let fullERP=null, fullPayment={};
function fullDisplay(path,obj){$(path).textContent=typeof obj==='string'?obj:JSON.stringify(obj,null,2);}
function fullId(){return globalThis.crypto.randomUUID().replace(/-/g,'');}
function providerRedirect(href,allowed){
 const u=new URL(href);
 if(u.protocol!=='https:'||!allowed.includes(u.hostname)||u.username||u.password)throw Error('Unexpected provider URL');
 location.assign(u.href);
}
async function fullView(){
 const all=await Promise.allSettled(Object.keys(fullEndpoints).map(k=>api('/api/full/'+k)));
 const configs=Object.fromEntries(Object.keys(fullEndpoints).map((k,i)=>[k,all[i].status==='fulfilled'?all[i].value:null]));
 stats('#full-state',Object.entries(fullEndpoints).map(([k,n])=>{
   const x=configs[k];
   return [n,!x?'Not available':(x.configured===false||x.enabled===false)?'Needs setup':'Available'];
 }));
 for(const form of ['full-voice-pref','full-callback','full-browse','full-media']){
   select($('#'+form).elements.agent,company.agents.filter(a=>a.enabled).map(a=>[a.id,a.name]));
 }
 const v=configs.voice||{};
 $('#full-callback button').disabled=!v.callbacks_enabled;
 list('#full-calls',v.calls||v.recent_calls||[],c=>{
  const e=row(c.call_id||c.id||'Call',c.state||c.status||'Recorded');
   const callId=c.call_id||c.id, destination=(v.transfers||[]).find(x=>x.agent===c.agent)?.transfer_to;
  if(v.enabled&&callId&&destination&&(c.state||c.status)==='accepted'){
   e.append(button('Transfer to human',async()=>{
     if(!confirm('Transfer this live call to '+destination+'?'))return;
     const t=await api('/api/full/voice/transfer',{call_id:callId,expected_target:destination,approved:true});
     await fullView();status(t.state==='transfer_submitted'?'Transfer submitted to the carrier.':'Transfer is unconfirmed. Review its status.');
   }));
  }return e;
 },'No calls shown.');
 select($('#full-erp-draft').elements.lead_id,company.leads.map(l=>[l.id,l.summary.slice(0,70)]));
 const w=configs.workspace||{};
 $('#full-browse button').disabled=!w.enabled;$('#full-media button').disabled=!w.enabled;
 list('#full-desktops',w.desktops||[],d=>{
   const id=d.agent_id||d.agent,key=d.url||d.desktop_url||d.access_url;
   const e=row(company.agents.find(a=>a.id===id)?.name||'Agent desktop',d.state||'Managed workspace');
   if(typeof key==='string'&&key.startsWith('https://')){const a=node('a','Open managed desktop');a.href=key;a.target='_blank';a.rel='noreferrer noopener';e.append(a);}
   return e;
 },'No managed desktops are bound. An operator must provision and bind them.');
 list('#full-work',w.jobs||[],j=>{
  const e=row(j.kind||'Workspace job',j.state||j.status||'Queued');
  if(j.result){const d=node('details');d.append(node('summary','Result'),node('pre',typeof j.result==='string'?j.result:JSON.stringify(j.result,null,2)));e.append(d);}
  if(j.kind==='media'&&['done','completed','succeeded'].includes(j.state||j.status)&&j.id)e.append(button('Download video',()=>fullDownload(j.id)));
  return e;
 },'No research or media jobs.');
 const n=configs.notifications||{};
 for(const key of ['enabled','job_success','job_failure'])$('#full-notify-settings').elements[key].checked=n.settings?.[key]===true;
 list('#full-inbox',n.notifications||[],m=>{
   const e=row(m.title||m.kind||'Task update',m.message||m.body||m.detail||'New activity');
   if(!m.acknowledged&&!m.read_at&&!m.ack_at&&m.id)e.append(button('Mark read',async()=>{await api('/api/full/notifications/ack',{id:m.id});await fullView();}));
   return e;
 },'No notifications yet.');
 const b=configs.billing||{};
 const [razor,limits]=await Promise.allSettled([api('/api/full/razorpay'),api('/api/full/entitlements')]);
 fullPayment={stripe:b,razorpay:razor.status==='fulfilled'?razor.value:{}};
 fullCheckoutPlans();
 $('#full-billing-portal').disabled=!(b.portal_available??(b.configured&&Boolean(b.subscription)));
 fullDisplay('#full-billing-state',{stripe:b.subscription||null,razorpay:fullPayment.razorpay.subscription||null});
 if(limits.status==='fulfilled')fullDisplay('#full-plan-state',limits.value);
}
function fullCheckoutPlans(){
 const f=$('#full-checkout'), p=fullPayment[f.elements.provider.value]||{};
 select(f.elements.plan,(p.plans||[]).map(x=>[x.id,x.name||x.id]));
 f.querySelector('button').disabled=!p.configured||!(p.plans||[]).length;
}
$('#full-checkout').elements.provider.onchange=fullCheckoutPlans;
async function fullDownload(id){
 const r=await fetch('/api/full/workspace/download?job='+encodeURIComponent(id),{headers:token?{Authorization:'Bearer '+token}:{}});
 if(!r.ok)throw Error('Video is not available for download');
 const b=await r.blob(), url=URL.createObjectURL(b), a=node('a');
 a.href=url;a.download='voxigo-edit.mp4';a.click();setTimeout(()=>URL.revokeObjectURL(url),30000);
}
$('#full-refresh').onclick=go(fullView);
$('#full-voice-pref').onsubmit=go(async e=>{await api('/api/full/voice/settings',data(e.currentTarget));status('Transfer destination saved.');await fullView();});
$('#full-callback').onsubmit=go(async e=>{
 const f=e.currentTarget,d=data(f);
 if(!f.elements.consent.checked||!confirm('Place a real call to '+d.to+' now?'))return;
 const receipt=await api('/api/full/voice/callback',{agent:d.agent,to:d.to,consent:true,approved:true,request_id:fullId()});
 status(receipt.state==='submitted'?'Callback submitted to the carrier.':'Callback is unconfirmed. Review the call log.');await fullView();
});
$('#full-google').onclick=go(async()=>{
 const r=await api('/api/full/connectors/google/start',{});
 providerRedirect(r.authorization_url,['accounts.google.com']);
});
$('#full-google-disconnect').onclick=go(async()=>{
 if(!confirm('Disconnect this workspace from Google?'))return;
 await api('/api/full/connectors/google/disconnect',{});status('Google connection removed.');
});
document.querySelectorAll('[data-connector]').forEach(b=>b.onclick=go(async()=>{
 const which=b.dataset.connector;
 fullDisplay('#full-connector-result',await api('/api/full/connectors/'+which+(which==='erp'?'?resource=customers':'')));
}));
$('#full-browse').onsubmit=go(async e=>{
 const f=e.currentTarget,d=data(f);d.kind='research';d.follow=f.elements.follow.checked;
 await api('/api/full/workspace',d);status('Research queued.');await fullView();
});
$('#full-media').onsubmit=go(async e=>{
 const f=e.currentTarget,d=data(f), file=f.elements.file.files[0];
 if(!file||!file.size||file.size>16*1024*1024)throw Error('Choose a nonempty video of at most 16 MiB');
 let asset;
 for(let offset=0,index=0;offset<file.size;offset+=128*1024,index++){
   const bytes=new Uint8Array(await file.slice(offset,offset+128*1024).arrayBuffer());
   let binary=''; for(let j=0;j<bytes.length;j++)binary+=String.fromCharCode(bytes[j]);
   const res=await api('/api/full/workspace/upload',{agent:d.agent,asset,index,chunk:btoa(binary),final:offset+128*1024>=file.size});asset=res.asset;
 }
 await api('/api/full/workspace',{agent:d.agent,kind:'media',asset,start_seconds:Number(d.start_seconds),duration_seconds:Number(d.duration_seconds),mute:f.elements.mute.checked});
 status('Media edit queued.');await fullView();
});
$('#full-checkout').onsubmit=go(async e=>{
 const d=data(e.currentTarget);
 const razor=d.provider==='razorpay';
 const r=await api(razor?'/api/full/razorpay/checkout':'/api/full/billing/checkout',{plan:d.plan,approved:true,request_id:fullId()});
 providerRedirect(r.url,razor?['rzp.io','pay.razorpay.com']:['checkout.stripe.com']);
});
$('#full-billing-portal').onclick=go(async()=>{
 const r=await api('/api/full/billing/portal',{approved:true,request_id:fullId()});
 providerRedirect(r.url,['billing.stripe.com']);
});

function updateERP(action){
 fullERP=action;
 fullDisplay('#full-erp-preview',action);
 $('#full-erp-approve').disabled=action.state!=='draft';
 $('#full-erp-send').disabled=action.state!=='approved';
}
$('#full-erp-draft').onsubmit=go(async e=>{
 const r=await api('/api/full/connectors/erp/draft',data(e.currentTarget));
 updateERP(await api('/api/full/connectors/erp/actions/'+r.id));
});
$('#full-erp-approve').onclick=go(async()=>{
 if(!fullERP||!confirm('Approve only the displayed ERP data? No record will be submitted yet.'))return;
 await api('/api/full/connectors/erp/approve',{id:fullERP.id,digest:fullERP.digest,confirmed:true});
 updateERP(await api('/api/full/connectors/erp/actions/'+fullERP.id));
});
$('#full-erp-send').onclick=go(async()=>{
 if(!fullERP||!confirm('Send the approved record to your real ERP now?'))return;
 await api('/api/full/connectors/erp/execute',{id:fullERP.id,digest:fullERP.digest,confirmed:true});
 updateERP(await api('/api/full/connectors/erp/actions/'+fullERP.id));
});
$('#full-notify-settings').onsubmit=go(async e=>{
 const f=e.currentTarget;
 await api('/api/full/notifications/settings',Object.fromEntries(['enabled','job_success','job_failure'].map(k=>[k,f.elements[k].checked])));
 await fullView();status('Inbox preferences saved.');
});
let liveBrowserAlerts=false,lastAlertCount=0;
$('#full-notify-browser').onclick=go(async()=>{
 if(!('Notification' in window))throw Error('This browser does not support notifications');
 if(await Notification.requestPermission()!=='granted')throw Error('Browser notification permission was not granted');
 const r=await api('/api/full/notifications');lastAlertCount=r.unread;liveBrowserAlerts=true;
 status('Browser alerts are enabled for this tab only.');
});
setInterval(async()=>{
 if(!liveBrowserAlerts||!company)return;
 try{
  const r=await api('/api/full/notifications');
  if(r.unread>lastAlertCount&&Notification.permission==='granted')new Notification('Voxigo workspace',{body:'You have new task updates.',tag:'brandx-tasks'});
  lastAlertCount=r.unread;
 }catch{}
},45000);
