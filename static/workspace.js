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
  localStorage.setItem("sessionChanged",crypto.randomUUID());
}
window.addEventListener("storage",event=>{
  if(event.key==="sessionChanged"){
    document.body.replaceChildren();
    location.replace("/");
  }
});
