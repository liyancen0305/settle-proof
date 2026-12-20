const form = document.querySelector('#upload');
const picker = form.elements.files, choose = form.querySelector('#choose');
const drop = form.querySelector('#drop'), clearButton = form.querySelector('#clear');
const totals = form.querySelector('#totals'), transfer = form.querySelector('#transfer');
const list = form.querySelector('#selection'), submit = form.querySelector('[type=submit]');
const mib = 1024 ** 2;
let files = [], busy = false, key = crypto.randomUUID();
choose.hidden = false;
picker.hidden = picker.labels[0].hidden = true;
picker.required = false;
function show() {
  key = crypto.randomUUID();
  const batch = new DataTransfer();
  list.replaceChildren();
  let size = 0;
  files.forEach((file, i) => {
    batch.items.add(file);
    size += file.size;
    const row = document.createElement('li'), remove = document.createElement('button');
    remove.type = 'button';
    remove.textContent = 'Remove';
    remove.onclick = () => { if (!busy) { files.splice(i,1); show(); choose.focus(); } };
    const issue = file.size > 10*mib ? 'Over 10 MiB' : !file.size ? 'Empty file' :
      !/\.(txt|csv|json|pdf)$/i.test(file.name) ? 'Unsupported type' : '';
    row.append(file.name+' · '+file.size+' bytes '+issue+' ', remove);
    list.append(row);
  });
  picker.files = batch.files;
  const invalid = files.length > (picker.multiple ? 50 : 1) || size > 50*mib;
  totals.textContent = files.length+' files · '+size+' bytes'+(invalid ? ' · Split this selection before submitting.' : '');
  clearButton.hidden = !files.length;
  choose.textContent = files.length ? (picker.multiple ? 'Add more' : 'Choose again') : 'Choose files';
  submit.disabled = invalid || !files.length;
  transfer.textContent = '';
}
function add(input) {
  if (busy) return;
  files = picker.multiple ? files.concat([...input]) : [...input];
  show();
}
choose.onclick = () => { picker.value = ''; picker.click(); };
picker.onchange = () => add(picker.files);
clearButton.onclick = () => { files = []; show(); choose.focus(); };
drop.ondragover = event => { event.preventDefault(); drop.classList.add('active'); transfer.textContent = 'Release files to add'; };
drop.ondragleave = () => { drop.classList.remove('active'); transfer.textContent = ''; };
drop.ondrop = event => { event.preventDefault(); drop.ondragleave(); add(event.dataTransfer.files); };
form.elements.email.oninput = () => { key = crypto.randomUUID(); };
form.onsubmit = event => {
  event.preventDefault();
  if (busy || !files.length) return;
  const data = new FormData(form);
  data.delete('files');
  files.forEach(file => data.append('files',file));
  busy = submit.disabled = clearButton.disabled = choose.disabled = form.elements.email.disabled = true;
  const request = new XMLHttpRequest();
  request.open('POST','/api/v1/uploads');
  request.setRequestHeader('X-CSRF-Token',data.get('csrf'));
  request.setRequestHeader('Idempotency-Key',key);
  request.responseType = 'json';
  request.upload.onprogress = e => { transfer.textContent = e.loaded+' bytes transferred'; };
  request.upload.onload = () => { transfer.textContent = 'Transfer complete. Assessing files…'; };
  request.onloadend = () => {
    if (request.status === 202) { location.assign(request.response.url); return; }
    busy = submit.disabled = clearButton.disabled = choose.disabled = form.elements.email.disabled = false;
    transfer.textContent = request.response?.explanation || 'Response unavailable. Submit again to recover.';
  };
  request.send(data);
};
show();
