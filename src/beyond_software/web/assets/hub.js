// Beyond Software window. Everything from the server reaches the page as text (textContent), never as HTML.
'use strict';

const el = (id) => document.getElementById(id);
const PHASES = {download: 'Downloading', unpack: 'Unpacking', setup: 'Setting up', open: 'Opening', stop: 'Stopping',
  backup: 'Backing up', uninstall: 'Removing', doctor: 'Checking'};
const VERBS = {install: 'Installing', update: 'Updating', open: 'Opening', uninstall: 'Removing', doctor: 'Checking',
  'update-hub': 'Updating'};
let STATE = null;
let lastFinished = null;
let removing = null;

// ---- theme: Classic (navy, yellow, red) or Light (cream, peach, rose), remembered as on the website --------------------

function savedTheme() {
  try { return localStorage.getItem('beyondia-theme'); } catch (e) { return null; }
}
function applyTheme(theme) {
  if (theme === 'light') document.documentElement.setAttribute('data-theme', 'light');
  else document.documentElement.removeAttribute('data-theme');
  el('themeBtn').textContent = theme === 'light' ? 'Classic' : 'Light';
}
function toggleTheme() {
  const next = document.documentElement.getAttribute('data-theme') === 'light' ? 'classic' : 'light';
  try { localStorage.setItem('beyondia-theme', next); } catch (e) { /* private window: the choice lasts this visit */ }
  applyTheme(next);
}

// ---- talking to the hub -----------------------------------------------------------------------------------------------

async function api(path, body) {
  const options = body === undefined ? {} :
    {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)};
  try {
    const response = await fetch(path, options);
    const data = await response.json().catch(() => ({}));
    return {ok: response.ok, status: response.status, data};
  } catch (e) {
    return {ok: false, status: 0, data: {error: 'Beyond Software is not answering. Start it again from its icon.'}};
  }
}

function notice(text, isError) {
  const box = el('notice');
  box.textContent = text || '';
  box.classList.toggle('is-hidden', !text);
  box.classList.toggle('is-error', Boolean(isError));
}

async function load(refresh) {
  const {ok, data} = await api('/api/state' + (refresh ? '?refresh=1' : ''));
  if (!ok) { notice(data.error || 'Could not read the products.', true); return; }
  STATE = data;
  el('hubVersion').textContent = data.hub_version;
  el('autoCheck').checked = data.check_updates;
  el('platform').textContent = data.platform ? 'This computer: ' + data.platform : 'There are no Beyond packages for this computer.';
  notice(data.catalog_error ? data.catalog_error + ' Installed products still open and can be removed.' : '', false);
  el('hubUpdateText').textContent = data.hub_update ? 'Beyond Software ' + data.hub_update + ' is available.' : '';
  el('hubUpdate').classList.toggle('is-hidden', !data.hub_update);
  el('hubUpdateBtn').disabled = isBusy();
  renderCards();
  renderJob(data.job);
}

// ---- product cards ----------------------------------------------------------------------------------------------------

function node(tag, className, text) {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (text !== undefined) item.textContent = text;
  return item;
}

function button(label, className, onClick) {
  const item = node('button', 'btn ' + className, label);
  item.type = 'button';
  item.disabled = isBusy();
  item.addEventListener('click', onClick);
  return item;
}

function isBusy() {
  return Boolean(STATE && STATE.job && STATE.job.state === 'running');
}

function statusLine(product) {
  const line = node('p', 'status');
  if (product.installed) {
    line.appendChild(node('span', 'tag is-ok', 'Installed ' + product.installed));
    if (product.update_available) line.appendChild(node('span', 'tag is-update', 'Update ' + product.newest));
  } else if (product.newest) {
    line.appendChild(node('span', '', 'Not installed · version ' + product.newest));
  } else {
    line.appendChild(node('span', '', 'No version for this computer'));
  }
  return line;
}

function card(product) {
  const box = node('article', 'card');
  box.appendChild(node('h2', '', product.name));
  if (product.description) box.appendChild(node('p', 'desc', product.description));
  box.appendChild(statusLine(product));
  if (product.last_error) {
    const details = node('details');
    details.appendChild(node('summary', '', 'The last operation did not finish'));
    details.appendChild(node('pre', '', product.last_error));
    box.appendChild(details);
  }
  const actions = node('div', 'actions');
  if (product.installed) {
    actions.appendChild(button('Open', 'primary', () => start('open', product.id)));
    if (product.update_available) actions.appendChild(button('Update to ' + product.newest, '', () => start('update', product.id)));
    actions.appendChild(button('Check', '', () => start('doctor', product.id)));
    actions.appendChild(button('Remove…', 'danger', () => askRemove(product)));
  } else if (product.newest) {
    actions.appendChild(button('Install', 'primary', () => start('install', product.id)));
  }
  box.appendChild(actions);
  return box;
}

function renderCards() {
  const cards = el('cards');
  cards.replaceChildren(...STATE.products.map(card));
  el('empty').classList.toggle('is-hidden', STATE.products.length > 0);
}

// ---- operations and their progress ------------------------------------------------------------------------------------

function productName(id) {
  if (id === 'beyond-software') return 'Beyond Software';
  const found = STATE && STATE.products.find((product) => product.id === id);
  return found ? found.name : id;
}

function renderJob(job) {
  const box = el('job');
  if (!job) { box.classList.add('is-hidden'); return; }
  box.classList.remove('is-hidden', 'is-done', 'is-failed');
  const name = productName(job.product);
  const running = job.state === 'running';
  el('jobTitle').textContent = running ? (VERBS[job.action] || job.action) + ' ' + name + '…'
    : (job.state === 'done' ? 'Done: ' : 'Did not finish: ') + name;
  if (!running) box.classList.add(job.state === 'done' ? 'is-done' : 'is-failed');
  const percent = job.phase === 'download' && job.total ? Math.round(100 * job.done / job.total) : null;
  el('jobPhase').textContent = running ? (PHASES[job.phase] || 'Starting') + (percent === null ? '' : ' ' + percent + '%') : '';
  el('jobBarWrap').classList.toggle('is-hidden', !running);
  el('jobBarWrap').classList.toggle('is-indeterminate', running && percent === null);
  el('jobBar').style.width = percent === null ? '' : percent + '%';
  el('jobMessage').textContent = job.message || '';
  el('jobMessage').classList.toggle('is-hidden', !job.message);
}

async function start(action, product, extra) {
  const {ok, data} = await api('/api/action', Object.assign({action, product}, extra || {}));
  if (!ok) { notice(data.error || 'The operation could not start.', true); return; }
  STATE.job = data.job;
  renderJob(data.job);
  renderCards();
}

async function poll() {
  const {ok, data} = await api('/api/job');
  if (ok) {
    const job = data.job;
    const wasBusy = isBusy();
    if (STATE) STATE.job = job;
    renderJob(job);
    if (job && job.state !== 'running' && job.id !== lastFinished) {
      lastFinished = job.id;
      if (wasBusy) await load(true);  // fresh versions after an install, update or removal
    } else if (wasBusy !== isBusy()) {
      renderCards();
    }
  }
  setTimeout(poll, 2000);  // also tells the hub the window is still open
}

// ---- removing a product -----------------------------------------------------------------------------------------------

function askRemove(product) {
  removing = product;
  el('removeName').textContent = product.name;
  el('removeId').textContent = product.id;
  el('removeDir').textContent = product.data_dir || 'its data folder';
  el('removeData').checked = false;
  el('removeConfirm').value = '';
  updateRemove();
  el('removeDlg').showModal();
}

function updateRemove() {
  const deleting = el('removeData').checked;
  el('removeConfirmWrap').classList.toggle('is-hidden', !deleting);
  el('removeOk').disabled = deleting && el('removeConfirm').value.trim() !== (removing && removing.id);
  el('removeOk').textContent = deleting ? 'Remove with all data' : 'Remove';
}

function confirmRemove(event) {
  event.preventDefault();
  const deleting = el('removeData').checked;
  el('removeDlg').close();
  start('uninstall', removing.id, deleting ? {delete_data: true, confirm: el('removeConfirm').value.trim()} : {});
}

// ---- start ------------------------------------------------------------------------------------------------------------

document.addEventListener('DOMContentLoaded', () => {
  const theme = savedTheme() || (window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'classic');
  applyTheme(theme);
  el('themeBtn').addEventListener('click', toggleTheme);
  el('refreshBtn').addEventListener('click', () => load(true));
  el('hubUpdateBtn').addEventListener('click', () => start('update-hub', 'beyond-software'));
  el('autoCheck').addEventListener('change', (event) => api('/api/settings', {check_updates: event.target.checked}));
  el('removeData').addEventListener('change', updateRemove);
  el('removeConfirm').addEventListener('input', updateRemove);
  el('removeCancel').addEventListener('click', () => el('removeDlg').close());
  el('removeForm').addEventListener('submit', confirmRemove);
  load(false);
  setTimeout(poll, 2000);
});
