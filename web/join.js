'use strict';
const $=s=>document.querySelector(s),msg=$('#notice');
const code=new URLSearchParams(location.search).get('ref');
if(code)$('#signup').elements.code.value=code.slice(0,64);
function message(text,bad=false){msg.textContent=text;msg.classList.toggle('bad',bad);}
async function post(path,fields){
 const r=await fetch('/api/referrals/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(fields)});
 const d=await r.json();
 if(!r.ok)throw Error(d.error||'Request failed');return d;
}
function secret(target,title,token){
 const t=$(target), h=document.createElement('strong'), code=document.createElement('pre');
 h.textContent=title;code.textContent=token;t.replaceChildren(h,code);t.hidden=false;
}
$('#signup').onsubmit=async e=>{
 e.preventDefault();
 try{
   const d=await post('signup',Object.fromEntries(new FormData(e.currentTarget)));
   secret('#claim-secret','Save this private claim token. It will not be emailed.',d.claim_token);
   $('#claim').elements.claim_token.value=d.claim_token;
   message('Request submitted. Check the status after the administrator reviews it.');
 }catch(error){message(error.message,true);}
};
$('#claim').onsubmit=async e=>{
 e.preventDefault();
 try{
   const action=e.submitter?.value==='claim'?'claim':'status';
   const d=await post(action,Object.fromEntries(new FormData(e.currentTarget)));
   if(d.owner_token){
     secret('#owner-secret','Save this one-time company owner token, then sign in.',d.owner_token);
     $('#claim-secret').replaceChildren();$('#claim-secret').hidden=true;e.currentTarget.reset();
   }
   message({pending:'Awaiting platform review.',approved:'Approved. You can now claim your workspace.',rejected:'The request was not approved.',claimed:d.owner_token?'Workspace created. Save your owner token before closing this page.':'This workspace has already been claimed.'}[d.state]||'Status updated.');
 }catch(error){message(error.message,true);}
};
