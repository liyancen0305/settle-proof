window.addEventListener("pagehide", () => { document.body.hidden = true })
window.addEventListener("pageshow", event => {
  if (event.persisted) location.reload()
})
