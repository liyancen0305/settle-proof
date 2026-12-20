let remaining = 24;
const statusLine = document.querySelector('#processing');
async function refresh() {
  try {
    const response = await fetch('/api/v1'+location.pathname);
    if (!response.ok) throw Error();
    const batch = await response.json();
    for (const r of batch.items) {
      const node = document.querySelector('[data-item="'+r.item_id+'"] [data-state]');
      if (node && r.job_id) node.textContent = [r.workflow,...r.holds,'Job '+r.job_id,r.job_state,'Payment '+r.payment].join(' · ');
    }
    if (!batch.busy) statusLine.textContent = 'No background work pending';
    else if (--remaining) setTimeout(refresh,1500);
    else statusLine.textContent = 'Use Refresh results to check again.';
  } catch { statusLine.textContent = 'Refresh to check current access and results.'; }
}
setTimeout(refresh,1000);
