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

if (location.pathname === "/audit") sessionStorage.setItem("audit-filters", location.search);
