'use strict';
function studioAgent(){const id=$('#media-studio-agent').value;if(!id)throw Error('Choose an enabled agent.');return id;}
async function mediaStudioView(){
 select($('#media-studio-agent'),company.agents.filter(a=>a.enabled).map(a=>[a.id,a.name]));
 await mediaJobs();
}
async function mediaJobs(){
 const id=$('#media-studio-agent').value;
 if(!id){$('#media-studio-state').textContent='Choose an enabled agent.';$('#photo-studio button').disabled=true;$('#video-studio button').disabled=true;return;}
 const [p,v,w]=await Promise.allSettled([api('/api/full/photo?agent='+encodeURIComponent(id)),api('/api/full/video'),api('/api/full/workspace')]);
 if($('#media-studio-agent').value!==id)return;
 const photo=p.status==='fulfilled'?p.value:{};
 const video=v.status==='fulfilled'?v.value:{};
 const photoAvailable=p.status==='fulfilled'&&photo.available!==false;
 const videoAvailable=v.status==='fulfilled'&&video.enabled===true;
 const uploadAvailable=w.status==='fulfilled'&&w.value.enabled===true;
 const photoReason=p.status==='rejected'?' '+p.reason.message:'';
 const videoReason=v.status==='rejected'?' '+v.reason.message:'';
 $('#media-studio-state').textContent=(photoAvailable?'Photo queue available; start the photo worker to render. ':'Photo queue unavailable.'+photoReason+' ')+(!videoAvailable?'Video queue unavailable.'+videoReason:uploadAvailable?'Video queue enabled.':'Video queue is enabled, but source uploads are unavailable.');
 $('#photo-studio button').disabled=!photoAvailable;
 $('#video-studio button').disabled=!videoAvailable||!uploadAvailable;
 list('#photo-studio-jobs',photo.jobs||[],j=>{
  const e=row('Photo job '+String(j.id||'').slice(0,8),j.state||j.status||'Queued');
  const asset=j.output_asset||j.output_id||j.output;
  if(typeof asset==='string'&&['ready','completed','done','succeeded'].includes(j.state||j.status)){
   const format=j.format||'png';
   e.append(button('Download photo',()=>studioDownload('/api/full/photo/download?agent='+encodeURIComponent(id)+'&id='+encodeURIComponent(asset),'voxigo-photo.'+(format==='jpeg'?'jpg':'png'))));
  }
  if(j.error)e.append(node('p',j.error,'muted'));
  return e;
 },'No photo jobs for this agent.');
 list('#video-studio-jobs',(video.jobs||[]).filter(j=>(j.agent||j.agent_id)===id),j=>{
  const e=row('Video job '+String(j.id||'').slice(0,8),j.state||j.status||'Queued');
  if(['ready','completed','done','succeeded'].includes(j.state||j.status))e.append(button('Download video',()=>studioDownload('/api/full/video/download?job='+encodeURIComponent(j.id),'voxigo-sequence.mp4')));
  const err=j.error||j.result?.error;
  if(err)e.append(node('p',err,'muted'));
  return e;
 },'No video jobs for this agent.');
}
function encodeChunk(bytes){let s='';for(const b of bytes)s+=String.fromCharCode(b);return btoa(s);}
async function studioDownload(path,name){
 const r=await fetch(path,{headers:token?{Authorization:'Bearer '+token}:{}});
 if(!r.ok)throw Error('The media file is not ready to download.');
 const u=URL.createObjectURL(await r.blob()), a=node('a');a.href=u;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(u),30000);
}
$('#media-studio-refresh').onclick=go(mediaJobs);
$('#media-studio-agent').onchange=go(mediaJobs);
function rangeControl(title,key,start,min,max,step){
 const l=node('label',title),x=node('input');x.name=key;x.type='number';
 x.min=String(min);x.max=String(max);x.step=String(step);x.value=String(start);x.required=true;
 l.append(x);return l;
}
$('#video-studio').elements.files.onchange=()=>{
 const files=Array.from($('#video-studio').elements.files.files);
 $('#video-clips').replaceChildren(...files.map((file,index)=>{
  const d=row((index+1)+'. '+file.name), fields=node('div','','fields');
  fields.append(rangeControl('Start seconds','start_'+index,0,0,3600,.1),rangeControl('Duration seconds','duration_'+index,5,.25,45,.05),rangeControl('Audio volume','volume_'+index,1,0,2,.05),rangeControl('Fade in seconds','fade_in_'+index,0,0,5,.05),rangeControl('Fade out seconds','fade_out_'+index,0,0,5,.05));
  d.append(fields);return d;
 }));
};
$('#video-studio').onsubmit=go(async e=>{
 const f=e.currentTarget, agent=studioAgent(), files=Array.from(f.elements.files.files);
 if(!files.length||files.length>6||files.some(x=>x.size===0||x.size>16*1024*1024))throw Error('Choose 1–6 MP4 files, each up to 16 MiB.');
 if(files.reduce((n,x)=>n+x.size,0)>32*1024*1024)throw Error('The clips must total at most 32 MiB.');
 const total=files.reduce((n,_,i)=>n+Number(f.elements['duration_'+i].value),0);
 if(total>90)throw Error('The clip sequence must be no longer than 90 seconds.');
 for(let i=0;i<files.length;i++){
   if(Number(f.elements['fade_in_'+i].value)+Number(f.elements['fade_out_'+i].value)>Number(f.elements['duration_'+i].value))throw Error('A clip’s fades cannot exceed its duration.');
 }
 const input=data(f), plan=files.map((_,i)=>({start_seconds:Number(f.elements['start_'+i].value),duration_seconds:Number(f.elements['duration_'+i].value),
     volume:Number(f.elements['volume_'+i].value),fade_in:Number(f.elements['fade_in_'+i].value),fade_out:Number(f.elements['fade_out_'+i].value)}));
 const btn=f.querySelector('button');btn.disabled=true;
 try{
  const clips=[];
  for(let i=0;i<files.length;i++){
   const file=files[i];let asset;
   status('Uploading video '+(i+1)+' of '+files.length+'…');
   for(let offset=0,index=0;offset<file.size;offset+=128*1024,index++){
    const slice=new Uint8Array(await file.slice(offset,offset+128*1024).arrayBuffer());
    const d=await api('/api/full/workspace/upload',{agent,asset,index,chunk:encodeChunk(slice),final:offset+128*1024>=file.size});asset=d.asset;
   }
   clips.push({asset,...plan[i]});
  }
  await api('/api/full/video',{agent,clips,aspect:input.aspect,fit:input.fit,fps:Number(input.fps)});
  status('Video render queued. Refresh the render jobs for its result.');
 }finally{await mediaJobs();}
});
$('#photo-studio').onsubmit=go(async e=>{
 const f=e.currentTarget,d=data(f),agent=studioAgent(),file=f.elements.file.files[0];
 if(!file||!file.size||file.size>8*1024*1024)throw Error('Choose a PNG or JPEG up to 8 MiB.');
 const ops=[];
 if(d.crop_width||d.crop_height){
  if(!d.crop_width||!d.crop_height)throw Error('Enter both crop dimensions.');
  ops.push({type:'crop',x:Number(d.crop_x),y:Number(d.crop_y),width:Number(d.crop_width),height:Number(d.crop_height)});
 }
 if(Number(d.angle))ops.push({type:'rotate',degrees:Number(d.angle)});
 if(d.width||d.height){
  if(!d.width||!d.height)throw Error('Enter both resize dimensions.');
  ops.push({type:'resize',width:Number(d.width),height:Number(d.height)});
 }
 for(const key of ['brightness','contrast'])if(Number(d[key])!==1)ops.push({type:key,factor:Number(d[key])});
 if(!ops.length)ops.push({type:'convert'});
 const btn=f.querySelector('button');btn.disabled=true;
 try{
  status('Uploading photo…');
  const mime=file.type||(/\.png$/i.test(file.name)?'image/png':'image/jpeg');
  const r=await api('/api/full/photo/upload',{agent,mime,bytes:file.size});const id=r.id;
  for(let offset=0;offset<file.size;offset+=96*1024){
   const bytes=new Uint8Array(await file.slice(offset,offset+96*1024).arrayBuffer());
   await api('/api/full/photo/chunk',{agent,id,offset,data:encodeChunk(bytes)});
  }
  await api('/api/full/photo/seal',{agent,id});
  await api('/api/full/photo/jobs',{agent,asset:id,operations:ops,format:d.format});
  status('Photo render queued. Refresh the render jobs for its result.');
 }finally{await mediaJobs();}
});
