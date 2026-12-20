"use strict";
function rotateBox([x,y,r,b], turns) {
  for(let n=0;n<turns;n++) [x,y,r,b]=[1-b,x,1-y,r];
  return [x,y,r,b];
}
function bindViewers(){
for(const viewer of document.querySelectorAll(".viewer")){
  const source=viewer.querySelector(".original"), pane=source.querySelector(".imagePane");
  const canvas=pane.querySelector("canvas"), locationText=source.querySelector(".location");
  let zoom=1, turns=0, image, selected;
  function paint(){
    const width=(turns%2?image.height:image.width)*zoom, height=(turns%2?image.width:image.height)*zoom;
    canvas.width=width;canvas.height=height;
    const ctx=canvas.getContext("2d");
    ctx.save();ctx.translate(width/2,height/2);ctx.rotate(turns*Math.PI/2);
    ctx.drawImage(image,-image.width*zoom/2,-image.height*zoom/2,image.width*zoom,image.height*zoom);
    ctx.restore();
    const [x,y,r,b]=rotateBox(selected.box,turns+selected.locator.rotation/90);
    ctx.fillStyle="rgba(255,185,0,.45)";
    ctx.fillRect(x*width,y*height,(r-x)*width,(b-y)*height);
    canvas.dataset.rect=JSON.stringify([x*width,y*height,r*width,b*height]);
    pane.hidden=false;
    canvas.parentElement.scrollTo(Math.max(0,x*width-20),Math.max(0,y*height-20));
  }
  pane.querySelector(".zoom").onclick=()=>{zoom=zoom===1?2:1;paint()};
  pane.querySelector(".rotate").onclick=()=>{turns=(turns+1)%4;paint()};
  for(const button of viewer.querySelectorAll(".locate"))button.onclick=async()=>{
    const row=selected=JSON.parse(button.dataset.source);
    source.querySelectorAll("mark").forEach(m=>m.replaceWith(m.textContent));
    source.querySelector(".back").onclick=e=>{e.preventDefault();button.focus()};
    const line=source.querySelector('[data-index="'+row.index+'"]');
    source.focus();pane.hidden=true;
    const loc=row.locator;
    const labels={
      TXT:"Line "+loc.line+" · characters "+loc.start+"–"+loc.end,
      CSV:"Record "+loc.record+" · column "+loc.column+" · "+loc.field,
      JSON:"JSON Pointer "+loc.pointer,
      PDF:"PDF · page "+loc.page
    };
    locationText.textContent=labels[loc.kind];
    if(row.locator.kind==="PDF"){
      if(!row.id||!row.box){locationText.textContent="Page locator unavailable";return}
      const img=new Image();img.src=row.preview?row.preview+"&image=true":"/api/v1/evidence/"+row.id+"?image=true";
      try{await img.decode()}catch{locationText.textContent="Page unavailable";return}
      if(row!==selected)return;
      image=img;zoom=1;turns=0;paint();source.scrollTop=0;
    }else if(row.start>=0){
      const mark=document.createElement("mark");mark.textContent=row.value;
      line.replaceChildren(row.raw.slice(0,row.start),mark,row.raw.slice(row.start+row.value.length));
      mark.scrollIntoView({block:"center"});
    }else locationText.textContent="Exact locator unavailable";
  };
}
}
bindViewers();
const statusLine=document.querySelector("main [role=status]"), warning=document.querySelector("main [role=alert]");
const link=r=>"/invoices/"+r.invoice_id+"/versions/"+r.version;
document.addEventListener("submit",async event=>{
  const form=event.target;
  if(!form.matches(".review"))return;
  if(form.dataset.submitting){event.preventDefault();return}
  event.preventDefault();
  const button=event.submitter, body=Object.fromEntries(new FormData(form,button));
  const next=body.decision==="next";
  if(next)body.decision="approve";
  if(["return","reject"].includes(body.decision)&&!body.reason.trim()){
    form.querySelector("#required").textContent="Enter a decision reason.";form.elements.reason.focus();return;
  }
  if(!body.action){body.version=Number(form.dataset.version);if(!body.decision&&!body.anchor)body.invoice_id=form.dataset.id}
  if(body.anchor){body.evidence_ids=[body.anchor];delete body.anchor}
  if(body.amount_minor)body.amount_minor=Number(body.amount_minor);
  if(body.unsolicited)body.unsolicited=true;
  if(!body.email_url)delete body.email_url;
  const url=link({invoice_id:form.dataset.id,version:form.dataset.version});
  form.dataset.submitting="true";button.disabled=true;
  try{
    const result=await fetch(form.getAttribute("action"),{method:"POST",headers:{"Content-Type":"application/json","If-Match":form.dataset.revision,"X-CSRF-Token":form.dataset.csrf,"Idempotency-Key":crypto.randomUUID()},body:JSON.stringify(body)});
    if([401,403].includes(result.status)){window.location.reload();return}
    if([409,412].includes(result.status)){
      const fresh=await fetch("/invoices/"+form.dataset.id);
      const doc=new DOMParser().parseFromString(await fresh.text(),"text/html");
      const updated=doc.querySelector("#review");
      if(!updated||updated.dataset.actor!==document.querySelector("#review").dataset.actor){window.location.reload();return}
      const draft=body.reason;
      document.querySelector("#review").replaceWith(updated);
      const prior=document.querySelector("main > article");
      if(prior)prior.replaceWith(doc.querySelector("main > article"));
      document.querySelector("#title").textContent=doc.querySelector("#title").textContent;
      const pinned="main .record-links a[href*='/receipt?']";
      if(doc.querySelector(pinned))document.querySelector(pinned).href=doc.querySelector(pinned).href;
      bindViewers();
      warning.textContent="Facts changed. Review again. Unsent note · "+draft;
      warning.scrollIntoView();return;
    }
    if(!result.ok){warning.textContent="Check the required fields and evidence.";warning.scrollIntoView();return}
    const saved=await result.json();
    if(!next){window.location.assign(saved.version?link({invoice_id:form.dataset.id,version:saved.version}):url);return}
    const record=document.createElement("a");record.href=url;record.textContent="Decision recorded · Event "+saved.event_id;
    const receipt=document.createElement("a");
    receipt.href=url+"/receipt?as_of_event_id="+saved.event_id;
    receipt.textContent="Open recorded receipt";
    statusLine.replaceChildren(record," · ",receipt);statusLine.scrollIntoView();
    form.remove();
    const queue=await fetch("/api/v1/approvals");
    if(!queue.ok)throw Error();
    const {items}=await queue.json();
    if(items.length)window.location.assign(link(items[0]));
    else {
      const fresh=await fetch(url);
      if(!fresh.ok)throw Error();
      const doc=new DOMParser().parseFromString(await fresh.text(),"text/html");
      const updated=doc.querySelector("#review");
      if(!updated||updated.dataset.actor!==document.querySelector("#review").dataset.actor){window.location.reload();return}
      const done=document.createElement("p");
      done.textContent="No decisions waiting.";
      updated.prepend(done);
      document.querySelector("#review").replaceWith(updated);
      document.querySelector(".record").replaceWith(doc.querySelector(".record"));
      document.querySelector("main .record-links a[href*='/receipt?']").href=doc.querySelector("main .record-links a[href*='/receipt?']").href;
      bindViewers();
    }
  }catch{warning.textContent="Refresh to confirm the result before trying again."}
  finally{delete form.dataset.submitting;button.disabled=false}
});
document.querySelector("[name=amount_usd]")?.addEventListener("input", ({target})=>{
  document.querySelector("#preview").textContent=target.checkValidity() ? "$"+target.value : "Enter USD with up to two decimal places";
});
