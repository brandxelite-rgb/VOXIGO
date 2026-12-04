'use strict';
const $=s=>document.querySelector(s);
const N=$('#notice');
let verifiedMode=false, token='', company=null, selected='', current='agents';
const messages={
 agent:'Agent saved.', memory:'Memory saved.', skill:'Draft saved. Test it, then publish when ready.',
 train:'Model trained. Review the held-out results before activation.'
};
function node(tag,text='',className=''){const x=document.createElement(tag);x.textContent=text;if(className)x.className=className;return x;}
function select(x,pairs,keep=true){const old=x.value;x.replaceChildren(...pairs.map(([a,b])=>new Option(b,a)));if(keep&&pairs.some(([a])=>a===old))x.value=old;}
function status(text,bad=false){N.textContent=text;N.classList.toggle('bad',bad);}
const pendingForms=new WeakSet();
function go(fn){return async e=>{
 e?.preventDefault();
 const control=e?.currentTarget, form=control?.tagName==='FORM'?control:null;
 if(form&&pendingForms.has(form))return;
 if(form){
   pendingForms.add(form);form.setAttribute('aria-busy','true');
   form.querySelector('.form-feedback')?.remove();
 }
 status('');
 try{await fn(e);}
 catch(ex){
   const message=ex.message||'Request failed';
   if(form){
     const warning=node('p',message,'form-feedback');warning.setAttribute('role','alert');warning.tabIndex=-1;
     form.append(warning);if(!form.closest('[hidden]'))warning.focus();
   }else status(message,true);
 }finally{if(form){pendingForms.delete(form);form.removeAttribute('aria-busy');}}
};}
function button(text,fn,style='secondary'){const b=node('button',text,style);b.type='button';b.onclick=go(fn);return b;}
function data(f){return Object.fromEntries(new FormData(f));}
function heading(top,title,description){$('#eyebrow').textContent=top;$('#page-title').textContent=title;$('#page-summary').textContent=description;}
function list(target,items,make,empty){$(target).replaceChildren(...(items.length?items.map(make):[node('p',empty,'muted')]));}
function stats(target,pairs){$(target).replaceChildren(...pairs.map(([label,value])=>{const v=node('div','','stat');v.append(node('span',label,'muted'),node('strong',value));return v;}));}
function row(title,description=''){const x=node('div','','row');x.append(node('strong',title));if(description)x.append(node('p',description,'muted'));return x;}
function showSecret(target,k){
 const x=$(target);
 x.hidden=false;
 x.replaceChildren(node('strong','Copy this token now. This is its only display.'),node('pre',k));
}
async function api(url,body){
 const opts={headers:token?{Authorization:'Bearer '+token}:{}};
 if(body!==undefined){opts.method='POST';opts.headers['Content-Type']='application/json';opts.body=JSON.stringify(body);}
 const r=await fetch(url,opts);
 const isJson=(r.headers.get('content-type')||'').toLowerCase().includes('json');
 let out;
 if(isJson){try{out=await r.json();}catch{}}
 if(!r.ok)throw Error(typeof out?.error==='string'&&out.error?out.error:'Request failed (HTTP '+r.status+').');
 if(!isJson||out===undefined)throw Error('Unexpected server response. Sign in again or contact your administrator.');
 return out;
}
function path(s){if(!selected)throw Error('Select an agent first.');return '/api/v2/agents/'+selected+'/'+s;}
function oldPath(s){if(!selected)throw Error('Select an agent first.');return '/api/agents/'+selected+'/'+s;}
function activeAgent(){return company?.agents.find(a=>a.id===selected);}
function editing(a){
 const f=$('#agent-form'), q=f.elements;
 if(!a){f.reset();q.id.value='';q.role.value='reception';q.audience.value='public';q.voice.value='neutral';q.avatar.value='🤖';$('#agent-edit-title').textContent='Add an agent';return;}
 for(const k of ['id','name','role','audience','voice','avatar','whatsapp_id','phone'])q[k].value=a[k]||'';
 q.enabled.checked=Boolean(a.enabled);$('#agent-edit-title').textContent='Edit '+a.name;q.name.focus();
}
async function companyRefresh(){
 company=await api('/api/workspace');
 select($('#pick-agent'),company.agents.map(a=>[a.id,a.avatar+'  '+a.name]));
 if(!company.agents.some(a=>a.id===selected))selected=$('#pick-agent').value;
 $('#pick-agent').value=selected;
 const f=$('#agent-form').elements;
 select(f.role,Object.entries(company.roles).map(([v,a])=>[v,a[0]]));select(f.voice,company.voices.map(v=>[v,v]));select(f.avatar,company.avatars.map(v=>[v,v]));
 select($('#invite').elements.agent,company.agents.filter(a=>a.enabled).map(a=>[a.id,a.name]));
}
function directory(){
 stats('#company-stats',[['AI staff',company.agents.length],['Active',company.agents.filter(a=>a.enabled).length],['Leads in current view',company.leads.length],['Pending quotes',company.quotes.filter(q=>q.status==='pending').length]]);
 list('#agents',company.agents,a=>{
   const card=node('div','','card');card.append(node('h3',a.avatar+' '+a.name),node('div',company.roles[a.role][0]+' · '+a.audience,'badge'),node('p',(a.enabled?'Active':'Disabled')+' · '+(a.whatsapp_id?'WhatsApp configured':'No WhatsApp line'),'muted'),button('Edit',()=>editing(a)));
   return card;
 },'No agents yet.');
}
function resetMemory(){$('#memory-form').reset();$('#memory-form').elements.id.value='';}
async function memory(){
 const r=await api(path('memory'));
 list('#memory-list',r.notes,n=>{const x=row(n.title,n.body);
   if(n.expires)x.append(node('p','Expires '+new Date(n.expires*1000).toLocaleDateString(),'muted'));
   x.append(button('Edit',()=>{const f=$('#memory-form').elements;f.id.value=n.id;f.title.value=n.title;f.body.value=n.body;f.days.value=n.expires?Math.max(1,Math.ceil((n.expires-Date.now()/1000)/86400)):0;f.title.focus();}),
     button('Forget',async()=>{if(confirm('Delete this memory?')){await api(path('forget'),{id:n.id});resetMemory();await memory();status('Memory deleted.');}},'danger'));return x;
 },'No active memories. Add one above.');
}
async function skills(){
 const r=await api(oldPath('workspace'));
 select($('#play').elements.draft,[['','Published skills'],...r.skills.map(s=>[s.id,s.title+' · '+s.status])]);
 list('#versions',r.skills,s=>{const x=row(s.title,s.status);const d=node('details');d.append(node('summary','Show prompt and example'),node('pre',s.instruction+'\n\n'+s.example));
   x.append(d,button('Test this version',()=>{$('#play').elements.draft.value=s.id;$('#play').elements.message.focus();}),
   button(s.status==='published'?'Archive':'Publish',async()=>{if(confirm('Apply this skill change?')){await api(oldPath('publish'),{id:s.id,enabled:s.status!=='published'});await skills();status('Skill status updated.');}}));return x;
 },'No prompt versions yet.');
}
async function learning(){
 const r=await api(path('training'));select($('#example').elements.label,r.labels.map(l=>[l,l]));
 list('#examples',r.examples,x=>{const e=row(x.label+' · '+x.split,x.body);e.append(button('Remove',async()=>{await api(path('remove-example'),{id:x.id});await learning();},'danger'));return e;},'No labeled examples.');
 list('#models',r.versions,m=>{
   const label=r.active===m.id?'Active model':'Version '+m.id.slice(0,7);
   const details=m.training_examples+' trained · '+m.evaluation_examples+' evaluated · '+(m.accuracy===null?'no accuracy measured':Math.round(m.accuracy*100)+'% accuracy on held-out examples');
   const e=row(label,details);const matrix=node('details');matrix.append(node('summary','Confusion matrix'),node('pre',JSON.stringify(m.matrix,null,2)));e.append(matrix);
   if(r.active!==m.id){const b=button('Activate version',async()=>{await api(path('activate'),{id:m.id});await learning();status('Routing model activated for suggestions.');});b.disabled=m.evaluation_examples<2;e.append(b);}return e;
 },'No model versions yet.');
}
async function staff(){
 const r=await api('/api/v2/staff');
 list('#staff-list',r.members,m=>{const e=row(m.name,company.agents.find(a=>a.id===m.agent)?.name||'Unassigned');e.append(button('Revoke',async()=>{if(confirm('Revoke this staff token?')){await api('/api/v2/staff/revoke',{id:m.id});await staff();status('Staff access revoked.');}},'danger'));return e;},'No staff access tokens issued yet.');
}
async function platform(){
 const r=await api('/api/v2/platform');
 stats('#platform-stats',[['Workspaces',r.workspaces.length],['Active',r.workspaces.filter(x=>!x.locked).length],['Agents',r.workspaces.reduce((n,x)=>n+x.agents,0)]]);
 select($('#authorize').elements.slug,r.workspaces.map(x=>[x.id,x.name]));
 list('#workspace-list',r.workspaces,w=>{const e=row(w.name,w.id+' · '+w.agents+' agents · '+w.members+' members · '+(w.locked?'Suspended':'Active'));
 e.append(button(w.locked?'Reactivate':'Suspend',async()=>{if(confirm((w.locked?'Reactivate ':'Suspend ')+w.name+'?')){await api('/api/v2/platform/state',{slug:w.id,locked:!w.locked});await platform();status('Workspace updated.');}},w.locked?'secondary':'danger'));return e;},'No registered organizations.');
 await referralReview();
}
async function desk(me){
 const r=await api('/api/v2/desk');$('#desk-title').textContent=r.agent.avatar+' '+r.agent.name;
 list('#desk-leads',r.leads,l=>{const e=row(l.summary,l.channel+' · '+l.status);
   for(const v of ['in_progress','resolved'])if(l.status!==v)e.append(button(v==='resolved'?'Resolve':'Mark in progress',async()=>{await api('/api/v2/desk/update',{lead:l.id,status:v});await desk(me);status('Lead status saved.');}));return e;},'No leads assigned to this agent.');
}
async function view(v){
 current=v;
 document.querySelectorAll('.view').forEach(x=>{x.hidden=x.id!=='view-'+v;});
 document.querySelectorAll('#nav button').forEach(x=>{x.classList.toggle('active',x.dataset.view===v);if(x.dataset.view===v)x.setAttribute('aria-current','page');else x.removeAttribute('aria-current');});
 const a=activeAgent();
 $('#agent-context').textContent=a?company.roles[a.role][0]+' · '+(a.enabled?'Active':'Disabled'):'';
 if(v==='agents')directory();else if(v==='memory')await memory();else if(v==='skills')await skills();else if(v==='learning')await learning();else if(v==='staff')await staff();else if(v==='referrals')await referrals();else if(v==='tasks')await tasks();else if(v==='integrations')await fullView();else if(v==='builder')await builderView();else if(v==='skillcenter')await skillsCenterView();else if(v==='mediastudio')await mediaStudioView();
}
$('#access').onsubmit=go(async e=>{
 const f=e.currentTarget,d=data(f);token=d.secret;
 if(d.panel==='platform'){await platform();$('#platform').hidden=false;heading('PLATFORM / SUPER ADMIN','Platform overview','Provision companies and manage verified channels.');}
 else{
   const me=await api('/api/v2/me');
   if(me.role==='owner'){await companyRefresh();await view('agents');$('#admin').hidden=false;$('#nav').hidden=false;heading('COMPANY / CONTROL CENTER',company.name,'Manage AI staff, skills, memory, and team access.');}
   else{await desk(me);$('#desk').hidden=false;heading('STAFF / WORKBENCH','Welcome, '+me.name,'Work only on leads assigned to your agent.');}
 }
 f.reset();$('#login').hidden=true;$('#exit').hidden=false;
});
$('#exit').onclick=()=>{if(verifiedMode)location.assign('/oauth2/sign_out');else location.reload();};
document.querySelectorAll('#nav button').forEach(b=>b.onclick=go(()=>view(b.dataset.view)));
$('#pick-agent').onchange=go(async e=>{selected=e.currentTarget.value;resetMemory();$('#skill-form').reset();$('#example').reset();$('#predict').reset();$('#play').reset();$('#preview').replaceChildren();$('#prediction').textContent='';await view(current);});
$('#agent-form').elements.role.onchange=()=>{const f=$('#agent-form').elements;f.audience.value=company.roles[f.role.value][1];};
$('#agent-form').onsubmit=go(async e=>{const f=e.currentTarget,d=data(f), id=d.id;delete d.id;d.enabled=f.elements.enabled.checked;await api('/api/agents'+(id?'/'+id:''),d);await companyRefresh();await view('agents');status(messages.agent);});
$('#reset-agent').onclick=()=>editing(null);
$('#preview-voice').onclick=go(()=>{if(!('speechSynthesis' in window))throw Error('Voice playback is unavailable in this browser.');const f=$('#agent-form').elements;const u=new SpeechSynthesisUtterance('Hello. I am '+(f.name.value||'your Voxigo AI assistant')+'.');u.pitch={neutral:1,warm:.87,bright:1.17}[f.voice.value];speechSynthesis.cancel();speechSynthesis.speak(u);status('Browser voice preview. Carrier voice may sound different.');});
$('#reset-memory').onclick=resetMemory;
$('#memory-form').onsubmit=go(async e=>{const d=data(e.currentTarget);d.days=Number(d.days);await api(path('memory'),d);resetMemory();await memory();status(messages.memory);});
$('#skill-form').onsubmit=go(async e=>{const f=e.currentTarget;await api(oldPath('skills'),data(f));f.reset();await skills();status(messages.skill);});
$('#play').onsubmit=go(async e=>{const f=e.currentTarget,d=data(f);d.memory=f.elements.memory.checked;d.web=f.elements.web.checked;const r=await api(oldPath('test'),d);
 const out=$('#preview');out.replaceChildren(node('p',r.text));
 if(r.memory_hits?.length)out.append(node('p','Retrieved: '+r.memory_hits.join(', '),'muted'));
 for(const s of r.sources||[]){const a=node('a',s.title||'Source');a.href=s.url;a.rel='noopener noreferrer';a.target='_blank';out.append(node('br'),a);}
});
$('#example').onsubmit=go(async e=>{const f=e.currentTarget;await api(path('examples'),data(f));f.elements.body.value='';await learning();status('Example added.');});
$('#train').onclick=go(async()=>{await api(path('train'),{});await learning();status(messages.train);});
$('#predict').onsubmit=go(async e=>{const r=await api(path('predict'),data(e.currentTarget));$('#prediction').textContent=r.label+' · '+Math.round(r.confidence*100)+'% model score · '+r.known_words+' learned words';});
$('#invite').onsubmit=go(async e=>{const f=e.currentTarget;const x=await api('/api/v2/staff',data(f));if(x.token){showSecret('#staff-token',x.token);}else{$('#staff-token').textContent='Verified identity granted staff access: '+x.email;$('#staff-token').hidden=false;}f.elements.name.value='';await staff();status('Staff access created.');});
$('#new-workspace').onsubmit=go(async e=>{const f=e.currentTarget;const x=await api('/api/v2/platform/workspaces',data(f));if(x.owner_token){showSecret('#owner-token',x.owner_token);}else{$('#owner-token').textContent='Verified owner identity mapped: '+x.owner_email;$('#owner-token').hidden=false;}f.reset();await platform();status('Workspace created.');});
$('#authorize').onsubmit=go(async e=>{const f=e.currentTarget;await api('/api/v2/platform/channels',data(f));f.elements.address.value='';status('Channel authorized. An owner can bind it to an agent.');});
async function referrals(){
 const d=await api('/api/referrals/dashboard');
 const link=d.code?new URL('/join?ref='+encodeURIComponent(d.code),location.origin).href:'';
 $('#referral-url').value=link;
 $('#referral-generate').disabled=Boolean(link);
 $('#referral-copy').disabled=!link;$('#referral-rotate').disabled=!link;
 stats('#referral-stats',[['Under review',d.counts.pending||0],['Approved requests',d.counts.approved||0],['Activated companies',(d.points/100)|0],['Non-cash points',d.points]]);
}
$('#referral-generate').onclick=go(async()=>{await api('/api/referrals/link',{});await referrals();status('Referral link generated.');});
$('#referral-rotate').onclick=go(async()=>{if(confirm('Replace the current link? The old link will stop accepting new signups.')){await api('/api/referrals/link',{rotate:true});await referrals();status('Referral link replaced.');}});
$('#referral-copy').onclick=go(async()=>{
 const f=$('#referral-url');f.focus();f.select();
 try{await navigator.clipboard.writeText(f.value);status('Referral link copied.');}
 catch{status('Link selected. Press Ctrl+C to copy.');}
});
async function referralReview(){
 const r=await api('/api/referrals/admin');
 list('#referral-review',r.requests,item=>{
   const e=row(item.company,item.slug+' · '+item.email+' · Referred by '+item.referrer+' · '+(item.claimed?'Activated':item.state));
   if(item.state==='pending')for(const approve of [true,false])e.append(button(approve?'Approve request':'Reject request',async()=>{
     if(!confirm((approve?'Approve ':'Reject ')+item.company+'?'))return;
     await api('/api/referrals/review',{id:item.id,approve});await referralReview();status('Referral review saved.');
   },approve?'secondary':'danger'));
   return e;
 },'No referral requests yet.');
}
async function tasks(){
 select($('#new-task').elements.agent,company.agents.filter(x=>x.enabled).map(x=>[x.id,x.name]));
 const d=await api('/api/tasks');
 const actions={scheduled:['pause','cancel'],running:['pause','cancel'],paused:['resume','cancel'],failed:['resume','cancel']};
 list('#task-list',d.tasks,t=>{
   const e=row(t.title,t.agent_name+' · '+t.kind+' · '+t.state+' · '+new Date(t.due*1000).toLocaleString());
   for(const a of actions[t.state]||[])e.append(button(a[0].toUpperCase()+a.slice(1),async()=>{await api('/api/tasks/control',{id:t.id,action:a});await tasks();}));
   if(t.runs.length){const details=node('details');details.append(node('summary','Latest runs'));for(const r of t.runs)details.append(node('p',new Date(r.ended*1000).toLocaleString()+' · '+r.status),node('pre',r.result));e.append(details);}
   return e;
 },'No tasks scheduled.');
}
$('#refresh-tasks').onclick=go(tasks);
$('#new-task').onsubmit=go(async e=>{
 const f=e.currentTarget,d=data(f);d.repeat_minutes=Number(d.repeat_minutes);
 if(d.when)d.due=Math.floor(new Date(d.when).getTime()/1000);
 delete d.when;await api('/api/tasks',d);f.reset();await tasks();status('Task scheduled.');
});

fetch('/api/release/mode').then(r=>r.json()).then(m=>{
 if(!m.identity_proxy)return;verifiedMode=true;
 $('#secret-field').hidden=true;$('#access').elements.secret.required=false;
 $('#signin-context').textContent='Continue with your verified company identity. No application token is needed.';
 $('#staff-email').hidden=false;$('#staff-email input').required=true;$('#staff-submit').textContent='Add staff access';
 $('#owner-email').hidden=false;$('#owner-email input').required=true;
}).catch(()=>status('Could not check the sign-in configuration.',true));
