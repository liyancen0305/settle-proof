const menu = document.querySelector("#menu");
const rail = document.querySelector("#rail");
function disclose(open) {
  rail.classList.toggle("open", open);
  menu.setAttribute("aria-expanded", String(open));
}
menu.addEventListener("click", () => disclose(!rail.classList.contains("open")));
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && rail.classList.contains("open")) {
    disclose(false);
    menu.focus();
  }
});
window.addEventListener("pagehide", () => { document.body.hidden = true; });
window.addEventListener("pageshow", event => {
  if (event.persisted) window.location.reload();
});
const returnLink=document.querySelector("#back-list");
if(returnLink && document.referrer){
  const prior=new URL(document.referrer);
  if(prior.origin===location.origin && ["/","/invoices","/approvals"].includes(prior.pathname)){
    returnLink.href=prior.pathname+prior.search;
    returnLink.textContent="Return to list";
  }
}
if(location.hash==="#progress") document.querySelector("#progress")?.setAttribute("open","");
if(new URLSearchParams(location.search).get("switched")==="1"){
  if(performance.getEntriesByType("navigation")[0]?.type==="navigate")localStorage.setItem("sessionChanged",crypto.randomUUID());
}
window.addEventListener("storage",event=>{
  if(event.key==="sessionChanged"){
    document.body.replaceChildren();
    location.replace("/");
  }
});
for(const form of document.querySelectorAll(".setting form")){
  form.addEventListener("input",event=>{
    const input=form.querySelector("[data-setting]");
    if(!input)return;
    const slider=form.querySelector("[type=range]");
    if(slider){
      if(event.target===slider)input.value=slider.value;
      else slider.value=input.value;
    }
    const target=form.querySelector("output");
    target.textContent="Current "+input.defaultValue+" → Proposed "+input.value;
    if(input.dataset.setting.endsWith("ceiling")){
      const dollars=k=>document.querySelector('[data-setting="'+k+'"]');
      const cents=x=>/^\d{1,15}(\.\d{1,2})?$/.test(x)?BigInt(x.split(".")[0])*100n+BigInt((x.split(".")[1]||"").padEnd(2,"0")):0n;
      const limit=k=>cents(dollars(k)===input?input.value:dollars(k).defaultValue);
      const a=limit("l1_ceiling"),b=limit("l2_ceiling");
      const usd=x=>"$"+(x/100n).toLocaleString("en-US")+"."+String(x%100n).padStart(2,"0");
      target.textContent+=a>0n&&b>a?" · L1 through "+usd(a)+" · AP "+usd(a+1n)+"–"+usd(b)+" · AP then VP above "+usd(b):" · Check limits and precision";
    }
  });
}
const scenario=document.querySelector(".scenario form");
if(scenario){
  let pending,timer;
  scenario.addEventListener("input",event=>{
    if(event.target.dataset.percent)scenario.elements[event.target.dataset.percent].value=event.target.value;
    else if(event.target.name.endsWith("_pct")){
      const slider=scenario.querySelector('[data-percent="'+event.target.name+'"]');
      if(slider)slider.value=event.target.value;
    }
    clearTimeout(timer);
    pending?.abort();
    const output=document.querySelector("#estimates"),issue=document.querySelector("#issue");
    output.hidden=true;
    issue.textContent="Checking assumptions…";
    pending=new AbortController();
    const signal=pending.signal;
    timer=setTimeout(async()=>{
      try{
        const body=Object.fromEntries(new FormData(scenario));
        const csrf=body.csrf;
        delete body.csrf;
        delete body.command_id;
        const response=await fetch(scenario.action,{method:"POST",signal,headers:{"Content-Type":"application/json","X-CSRF-Token":csrf,"Idempotency-Key":crypto.randomUUID()},body:JSON.stringify(body)});
        if(!response.ok)throw Error();
        const values=await response.json();
        if(signal.aborted)return;
        for(const node of output.querySelectorAll("[data-output]"))node.textContent=values[node.dataset.output]??"Unavailable";
        for(const bar of output.querySelectorAll("meter")){
          bar.max=Math.max(1,values.gross_usd,values.incremental_usd);
          bar.value=values[bar.dataset.bar];
        }
        output.hidden=false;
        issue.textContent=values.infeasible?"Break-even above 100% is infeasible.":"";
      }catch{if(!signal.aborted)issue.textContent="Cannot preview. Check the values, required fields and session."}
    },250);
  });
}
if(document.querySelector("#heartbeat")){
  let dirty=false;
  document.addEventListener("input",()=>{dirty=true});
  setInterval(()=>{
    if(!dirty && !document.hidden && document.activeElement===document.body &&
      !window.scrollY && !document.querySelector("main details[open]"))location.reload();
  },60000);
}
for(const link of document.querySelectorAll("[data-expand]")){
  link.addEventListener("click",()=>{document.getElementById(link.dataset.expand).open=true});
}
if(!returnLink && ["/","/invoices","/completed"].includes(location.pathname)){
  const position="return:"+location.pathname+location.search;
  if(sessionStorage.getItem(position)){
    window.scrollTo(0,Number(sessionStorage.getItem(position)));
    sessionStorage.removeItem(position);
  }
  document.addEventListener("click",event=>{
    if(event.target.closest('a[href^="/invoices/"]:not([target])'))sessionStorage.setItem(position,String(window.scrollY));
  });
}
