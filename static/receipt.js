"use strict";
const popup=document.querySelector(".receipt dialog");
let selectedField,load;
popup.onclose=()=>{load.abort();selectedField.focus()};
for(const field of document.querySelectorAll("[data-preview]")){
  field.onclick=async()=>{
    selectedField=field;
    load=new AbortController();
    const line=popup.querySelector(".fragment"), loc=popup.querySelector(".location");
    popup.querySelector(".imagePane").hidden=true;
    line.textContent="";
    loc.textContent="Loading selection…";
    popup.showModal();
    try{
      const response=await fetch(field.dataset.preview,{signal:load.signal});
      if(!response.ok)throw Error();
      const row=await response.json();
      line.dataset.index=row.index;
      line.textContent=row.raw;
      const select=popup.querySelector(".locate");
      select.dataset.source=JSON.stringify({...row,preview:field.dataset.preview});
      select.click();
      popup.querySelector(".back").onclick=e=>{e.preventDefault();popup.close()};
    }catch(e){if(e.name!=="AbortError")loc.textContent="Source unavailable";}
  };
}

document.querySelector("#audit-return")?.addEventListener("click", () => {
  location.assign("/audit" + (sessionStorage.getItem("audit-filters") || ""));
});
