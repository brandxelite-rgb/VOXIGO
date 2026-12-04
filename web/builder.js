'use strict';
let builderModels={}, builderProject=null;
function builderText(id,x){$(id).textContent=typeof x==='string'?x:JSON.stringify(x,null,2);}
function builderList(x){
 if(Array.isArray(x))return x.map(m=>typeof m==='string'?[m,m]:[m.id||m.model,m.name||m.label||m.id||m.model]);
 return Object.entries(x||{}).map(([k,m])=>[k,typeof m==='string'?m:m.name||m.label||k]);
}
function reflectProfile(){
 const f=$('#builder-models').elements,key=f.agent.value;
 const profiles=builderModels.profiles||builderModels.agents||[];
 const p=(Array.isArray(profiles)?profiles.find(x=>(x.agent||x.id||x.agent_id)===key):profiles[key])||{};
 if(p.chat_model)f.chat_model.value=p.chat_model;
 if(p.coding_model)f.coding_model.value=p.coding_model;
 f.daily_requests.value=p.daily_requests||20;
}
async function builderView(){
 const [m,c]=await Promise.all([api('/api/full/models'),api('/api/full/coding')]);builderModels=m;
 builderText('#builder-model-usage',m.enabled?{day_utc:m.day_utc,daily_company_limit:m.tenant_daily_max,used:m.usage}:'OpenAI is not configured on this server.');
 const agents=company.agents.filter(a=>a.enabled).map(a=>[a.id,a.name]);
 for(const id of ['#builder-models','#builder-model-test','#builder-project-create'])select($(id).elements.agent,agents);
 for(const key of ['chat_model','coding_model'])select($('#builder-models').elements[key],builderList(m.models||m.allowlist));
 reflectProfile();
 select($('#builder-project-create').elements.template,builderList(c.templates));
 select($('#builder-project-select'),[['','Select a project'],...(c.projects||[]).map(x=>[x.id,x.name])]);
 if($('#builder-project-select').value)await builderProjectOpen($('#builder-project-select').value);
 else{
   builderProject=null;
   $('#builder-project-work').hidden=true;$('#builder-project-download').disabled=true;$('#builder-project-propose button').disabled=true;
   $('#builder-proposals').replaceChildren();
 }
}
async function builderProjectOpen(id){
 if(!id){await builderView();return;}
 const b=await api('/api/full/coding/project?id='+encodeURIComponent(id));builderProject=b;
 $('#builder-project-work').hidden=false;$('#builder-project-download').disabled=false;$('#builder-project-propose button').disabled=false;
 const listOfFiles=Array.isArray(b.files)?b.files:Object.entries(b.files||{}).map(([path,content])=>({path,content}));
 builderProject.files=listOfFiles;
 select($('#builder-file-list'),listOfFiles.map(x=>[x.path,x.path]));
 select($('#builder-project-propose').elements.paths,listOfFiles.map(x=>[x.path,x.path]));
 builderFileShow();
 list('#builder-proposals',b.proposals||[],p=>{
  const e=row(p.title||'Code proposal '+p.id.slice(0,7),p.state||p.status||'Review');
  if(p.changes){const d=node('details');d.append(node('summary','Inspect exact proposed code'),node('pre',JSON.stringify(p.changes,null,2)));e.append(d);}
  if((p.state||p.status)==='pending'||(p.state||p.status)==='proposed'||(p.state||p.status)==='draft'){
    e.append(button('Approve and apply this version',async()=>{
     if(!confirm('Apply this exact proposal to the selected project? This will not execute or deploy it.'))return;
     await api('/api/full/coding/apply',{project:b.project.id,proposal:p.id,version:b.project.version,content_hash:p.content_hash,approved:true});
     await builderProjectOpen(b.project.id);status('Approved code changes applied.');
    }));
  }return e;
 },'No AI proposals for this project.');
}
function builderFileShow(){
 const f=builderProject?.files.find(x=>x.path===$('#builder-file-list').value);
 $('#builder-file-edit').elements.content.value=f?.content||'';
 $('#builder-file-edit button').disabled=!f;
}
$('#builder-models').elements.agent.onchange=reflectProfile;
$('#builder-models').onsubmit=go(async e=>{
 const d=data(e.currentTarget);d.daily_requests=Number(d.daily_requests);await api('/api/full/models/settings',d);
 await builderView();status('Agent model profile saved.');
});
$('#builder-model-test').onsubmit=go(async e=>{
 const f=e.currentTarget,d=data(f);d.memory=f.elements.memory.checked;
 const r=await api('/api/full/models/generate',d);
 builderText('#builder-model-result',(r.model?r.model+'\n\n':'')+(r.text||'No output.'));
});
$('#builder-project-create').onsubmit=go(async e=>{
 const r=await api('/api/full/coding',data(e.currentTarget));
 await builderView();const id=r.id||r.project?.id;
 if(id){$('#builder-project-select').value=id;await builderProjectOpen(id);}
 status('Starter project created.');
});
$('#builder-project-select').onchange=go(e=>builderProjectOpen(e.currentTarget.value));
$('#builder-file-list').onchange=builderFileShow;
$('#builder-file-edit').onsubmit=go(async e=>{
 if(!builderProject)throw Error('Select a project.');
 const p=builderProject.project,f=e.currentTarget;
 await api('/api/full/coding/edit',{project:p.id,version:p.version,changes:[{path:$('#builder-file-list').value,content:f.elements.content.value}]});
 await builderProjectOpen(p.id);status('Source file saved.');
});
$('#builder-project-propose').onsubmit=go(async e=>{
 if(!builderProject)throw Error('Select a project.');
 const p=builderProject.project,f=e.currentTarget;
 const paths=Array.from(f.elements.paths.selectedOptions).map(o=>o.value);
 if(paths.length>8)throw Error('Select no more than eight source files.');
 await api('/api/full/coding/propose',{project:p.id,version:p.version,prompt:f.elements.prompt.value,allow_provider:f.elements.allow_provider.checked,paths});
 f.reset();await builderProjectOpen(p.id);status('Proposed changes are ready for review. Nothing was executed.');
});
$('#builder-project-download').onclick=go(async()=>{
 if(!builderProject)throw Error('Select a project.');
 const r=await fetch('/api/full/coding/download?id='+encodeURIComponent(builderProject.project.id),{headers:token?{Authorization:'Bearer '+token}:{}});
 if(!r.ok)throw Error('The project ZIP could not be downloaded.');
 const u=URL.createObjectURL(await r.blob()),a=node('a');a.href=u;a.download='voxigo-project.zip';a.click();setTimeout(()=>URL.revokeObjectURL(u),30000);
});
