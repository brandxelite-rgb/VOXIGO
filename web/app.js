'use strict';
const $=s=>document.querySelector(s), status=$('#status');
let token='', ws=null;
function el(tag,text,cls){const x=document.createElement(tag);x.textContent=text;if(cls)x.className=cls;return x;}
function opts(sel,items){sel.replaceChildren(...items.map(([v,l])=>new Option(l,v)));}
function fields(f){return Object.fromEntries(new FormData(f));}
async function request(path,data){
  const r=await fetch(path,{method:data===undefined?'GET':'POST',headers:{...(token?{Authorization:'Bearer '+token}:{}),'Content-Type':'application/json'},body:data===undefined?undefined:JSON.stringify(data)});
  let x;if((r.headers.get('content-type')||'').toLowerCase().includes('json')){try{x=await r.json();}catch{}}
  if(!r.ok)throw Error(typeof x?.error==='string'&&x.error?x.error:'Request failed (HTTP '+r.status+').');
  if(x===undefined)throw Error('Unexpected server response. Sign in again or contact your administrator.');
  return x;
}
const busyForms=new WeakSet();
function wrap(fn){return async e=>{
  const f=e?.currentTarget?.tagName==='FORM'?e.currentTarget:null;
  if(f&&busyForms.has(f)){e.preventDefault();return;}
  if(f){busyForms.add(f);f.querySelector('.form-feedback')?.remove();}
  try{status.textContent='';await fn(e);}catch(ex){
    if(f){const p=el('p',ex.message,'form-feedback');p.setAttribute('role','alert');p.tabIndex=-1;f.append(p);if(!f.closest('[hidden]'))p.focus();}
    else status.textContent=ex.message;
  }finally{if(f)busyForms.delete(f);}
};}
async function refresh(){
  ws=await request('/api/workspace');$('#portal').hidden=false;$('#login').hidden=true;
  $('#tenant').textContent=ws.name;
  const f=$('#agent'), old=fields(f);
  opts(f.elements.role,Object.entries(ws.roles).map(([id,r])=>[id,r[0]]));
  opts(f.elements.voice,ws.voices.map(v=>[v,v]));opts(f.elements.avatar,ws.avatars.map(v=>[v,v]));
  if(old.role)f.elements.role.value=old.role;
  f.elements.voice.value=old.voice||'neutral';f.elements.avatar.value=old.avatar||'🤖';
  const active=ws.agents.filter(a=>a.enabled).map(a=>[a.id,a.name]);
  opts($('#test').elements.id,active);
  const picker=$('#workspace-agent'), prior=picker.value;
  opts(picker,ws.agents.map(a=>[a.id,a.name]));
  if(ws.agents.some(a=>a.id===prior))picker.value=prior;
  await showWorkspace();
  opts($('#quote').elements.lead,ws.leads.map(a=>[a.id,a.summary.slice(0,80)]));
  opts($('#quote').elements.id,[['','New quote'],...ws.quotes.map(q=>[q.id,'v'+q.version+' · '+q.body.slice(0,60)])]);
  $('#team').replaceChildren(...ws.agents.map(a=>{
    const box=el('article','','box'), b=el('button','Edit');
    b.onclick=()=>{for(const k of ['id','name','role','audience','voice','avatar','whatsapp_id','phone']) f.elements[k].value=a[k]||'';f.elements.enabled.checked=Boolean(a.enabled);$('#form-title').textContent='Edit '+a.name;f.elements.name.focus();};
    box.append(el('h3',a.avatar+' '+a.name),el('p',ws.roles[a.role][0]+' · '+a.audience+(a.enabled?'':' · Disabled')),el('p','WhatsApp ID: '+(a.whatsapp_id||'Not connected')+'\nPhone: '+(a.phone||'Not connected')),b);return box;
  }));
  $('#leads').replaceChildren(...ws.leads.map(l=>{
    const row=el('div','','row'), select=el('select',''), b=el('button','Assign');opts(select,active);select.value=l.agent;
    b.onclick=wrap(async()=>{await request('/api/leads/'+l.id+'/assign',{agent:select.value});await refresh();status.textContent='Lead assigned.';});
    row.append(el('p',l.summary+' · '+l.channel+' · '+l.status),select,b);return row;
  }));
  $('#quotes').replaceChildren(...ws.quotes.map(q=>{
    const row=el('div','','row');row.append(el('p',q.currency+' '+q.amount+' minor units · v'+q.version+' · '+q.status+(q.delivery?' · '+q.delivery:'')),el('pre',q.body));
    if(q.status==='pending'){const b=el('button','Approve this exact version');b.onclick=wrap(async()=>{if(!confirm('Approve the displayed quote? This does not send it.'))return;await request('/api/quotes/'+q.id+'/approve',{hash:q.hash});await refresh();status.textContent='Quote approved. Nothing sent.';});row.append(b);}
    if(q.status==='approved'){const b=el('button','Queue approved WhatsApp quote');b.onclick=wrap(async()=>{if(!confirm('Queue this approved quote to the lead’s WhatsApp contact?'))return;await request('/api/quotes/'+q.id+'/send',{hash:q.hash});await refresh();status.textContent='Quote queued. Not yet submitted.';});row.append(b);}
    return row;
  }));
  $('#audit').replaceChildren(...ws.audit.slice(0,25).map(a=>el('div',new Date(a.created*1000).toLocaleString()+' · '+a.action,'row')));
}
$('#signin').onsubmit=wrap(async e=>{e.preventDefault();token=$('#token').value;await refresh();$('#token').value='';});
$('#logout').onclick=()=>{token='';if(document.body.dataset.verified==='yes')location.assign('/oauth2/sign_out');else location.reload();};
fetch('/api/release/mode').then(r=>r.json()).then(m=>{if(m.identity_proxy){document.body.dataset.verified='yes';$('#token').required=false;$('#token').closest('label').hidden=true;}}).catch(()=>{});
$('#agent').elements.role.onchange=()=>{$('#agent').elements.audience.value=ws.roles[$('#agent').elements.role.value][1];};
$('#agent').onsubmit=wrap(async e=>{e.preventDefault();const d=fields(e.currentTarget), id=d.id;delete d.id;d.enabled=e.currentTarget.elements.enabled.checked;await request('/api/agents'+(id?'/'+id:''),d);await refresh();status.textContent='Agent saved.';});
$('#clear').onclick=()=>{const f=$('#agent');f.reset();f.elements.id.value='';f.elements.audience.value=ws.roles[f.elements.role.value][1];f.elements.avatar.value='🤖';f.elements.voice.value='neutral';$('#form-title').textContent='Add agent';};
$('#preview').onclick=wrap(()=>{if(!('speechSynthesis' in window))throw new Error('This browser cannot preview speech.');const v=$('#agent').elements.voice.value,u=new SpeechSynthesisUtterance('Hello. I am '+($('#agent').elements.name.value||'your Voxigo assistant')+'.');u.pitch={neutral:1,warm:.85,bright:1.2}[v];window.speechSynthesis.cancel();window.speechSynthesis.speak(u);status.textContent='Browser preview; phone voice may differ.';});
$('#contact').onsubmit=wrap(async e=>{e.preventDefault();await request('/api/contacts',fields(e.currentTarget));status.textContent='Contact authorized.';});
$('#test').onsubmit=wrap(async e=>{e.preventDefault();const d=fields(e.currentTarget),mode=e.submitter.value;const r=await request('/api/agents/'+d.id+'/'+mode,{message:d.message,web:e.currentTarget.elements.web.checked});$('#result').textContent=r.text||(r.lead?'Demo lead created.':r.accepted?'Demo event accepted.':'Not accepted.');if(r.sources?.length){for(const source of r.sources){const a=el('a',source.title);a.href=source.url;a.target='_blank';a.rel='noreferrer';$('#result').append(document.createElement('br'),a);}}await refresh();});
$('#quote').elements.id.onchange=e=>{
  const q=ws.quotes.find(x=>x.id===e.target.value), f=$('#quote').elements;
  if(q){ f.lead.value=q.lead;f.amount.value=q.amount;f.currency.value=q.currency;f.body.value=q.body; }
};
$('#quote').onsubmit=wrap(async e=>{e.preventDefault();const d=fields(e.currentTarget);d.amount=Number(d.amount);await request('/api/quotes',d);await refresh();status.textContent='Draft saved for review.';});

async function showWorkspace(){
 const id=$('#workspace-agent').value;
 if(!id)return;
 const r=await request('/api/agents/'+id+'/workspace');
 $('#files').replaceChildren(...r.files.map(f=>{const d=el('details','');d.append(el('summary',f.filename),el('pre',f.content));return d;}));
 $('#skills').replaceChildren(...r.skills.map(s=>{
   const d=el('details','');d.append(el('summary',s.title+' · '+s.status),el('pre',s.instruction+'\n'+s.example));
   const b=el('button',s.status==='published'?'Archive skill':'Publish skill');
   b.onclick=wrap(async()=>{await request('/api/agents/'+id+'/publish',{id:s.id,enabled:s.status!=='published'});await showWorkspace();});d.append(b);return d;
 }));
}
$('#workspace-agent').onchange=wrap(showWorkspace);
$('#file').onsubmit=wrap(async e=>{e.preventDefault();await request('/api/agents/'+$('#workspace-agent').value+'/files',fields(e.currentTarget));await showWorkspace();status.textContent='Workspace file saved.';});
$('#skill').onsubmit=wrap(async e=>{e.preventDefault();await request('/api/agents/'+$('#workspace-agent').value+'/skills',fields(e.currentTarget));e.currentTarget.reset();await showWorkspace();status.textContent='Skill draft saved. Publish it to activate it.';});
