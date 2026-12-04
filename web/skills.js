'use strict';
let skillCenterRegistry={skills:[],assignments:{}}, shownSkill=null;
async function skillsCenterView(){
 skillCenterRegistry=await api('/api/full/skills');
 select($('#skill-agent'),company.agents.filter(x=>x.enabled).map(x=>[x.id,x.name]));
 renderSkillCenter();
}
function renderSkillCenter(){
 const agent=$('#skill-agent').value,a=company.agents.find(x=>x.id===agent),role=a?.role;
 const catalog=skillCenterRegistry.skills.filter(s=>!s.role||s.role===role);
 const assigned=skillCenterRegistry.assignments[agent]??skillCenterRegistry.defaults?.[role]??[];
 $('#skill-role-context').textContent=a?company.roles[role][0]+' · Specialist skills are restricted to this role.':'Choose an enabled agent.';
 $('#skill-save').disabled=!a;
 list('#skill-checklist',catalog,s=>{
   const label=node('label','','tick'), cb=node('input');
   cb.type='checkbox';cb.value=s.id;cb.checked=assigned.includes(s.id);
   label.append(cb,node('span',s.title||s.id));return label;
 },'No skill modules available.');
 select($('#skill-run').elements.skill,catalog.filter(s=>assigned.includes(s.id)).map(s=>[s.id,s.title||s.id]));
 renderSkillDescription();
}
function renderSkillDescription(){
 const f=$('#skill-run'), s=skillCenterRegistry.skills.find(x=>x.id===f.elements.skill.value);
 $('#skill-desc').textContent=s?.description||'Assign a skill first.';
 $('#skill-refine-area').hidden=!s?.ai_refinement;
 if(!s?.ai_refinement)f.elements.refine.checked=false;
 const structured=s?.input_type==='json';
 $('#skill-run-now').disabled=!s;
 $('#skill-example').hidden=!structured;
 $('#skill-schedule').hidden=!structured;
 $('#skill-schedule-area').hidden=!structured;
 if(s?.id!==shownSkill){
   if(structured)f.elements.format.value='json';
   else if(f.elements.format.value==='json')f.elements.format.value='auto';
   shownSkill=s?.id;
 }
 f.elements.format.disabled=structured;
}
$('#skill-agent').onchange=()=>{renderSkillCenter();$('#skill-result').textContent='';};
$('#skill-run').elements.skill.onchange=()=>{renderSkillDescription();$('#skill-result').textContent='';};
$('#skill-save').onclick=go(async()=>{
 await api('/api/full/skills/assign',{agent:$('#skill-agent').value,skills:Array.from(document.querySelectorAll('#skill-checklist input:checked')).map(x=>x.value)});
 await skillsCenterView();status('Agent skill permissions saved.');
});
$('#skill-example').onclick=()=>{
 const f=$('#skill-run'),s=skillCenterRegistry.skills.find(x=>x.id===f.elements.skill.value);
 if(s?.example){f.elements.input.value=JSON.stringify(s.example,null,2);f.elements.format.value='json';f.elements.input.focus();}
};
$('#skill-run').onsubmit=go(async e=>{
 const f=e.currentTarget,d=data(f);d.agent=$('#skill-agent').value;d.format=f.elements.format.value;
 if(e.submitter?.value==='schedule'){
   const p={agent:d.agent,skill:d.skill,input:d.input,repeat_minutes:Number(d.repeat_minutes||0)};
   if(d.when)p.due=Math.floor(new Date(d.when).getTime()/1000);
   $('#skill-result').textContent='';
   const r=await api('/api/full/skills/schedule',p);
   $('#skill-result').textContent='Scheduled '+r.id+'. Open Tasks & schedules for the run result.';return;
 }
 delete d.when;delete d.repeat_minutes;
 d.refine=f.elements.refine.checked;
 d.allow_provider=d.refine;
 if(d.duration)d.duration=Number(d.duration);else delete d.duration;
 for(const k of ['audience','goal','platform','url'])if(!d[k])delete d[k];
 if(d.refine&&!confirm('Send this generated report to OpenAI for refinement? Do not continue if it contains confidential data.'))return;
 $('#skill-result').textContent='';
 const r=await api('/api/full/skills/run',d);
 $('#skill-result').textContent=JSON.stringify(r,null,2);
});
