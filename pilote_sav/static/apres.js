'use strict';

const $ = selector => document.querySelector(selector);
const icon = id => `<svg aria-hidden="true"><use href="#${id}"/></svg>`;
const mobile = () => matchMedia('(max-width:760px)').matches;

function menu(open) {
  $('#mobile-menu').setAttribute('aria-expanded', String(open));
  $('#nav').classList.toggle('open', open);
}
$('#mobile-menu').onclick = () => menu(!$('#nav').classList.contains('open'));
document.addEventListener('click', event => {
  if (!event.target.closest('#mobile-menu')) menu(false);
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape') menu(false);
});

for (const modal of document.querySelectorAll('dialog')) {
  modal.addEventListener('click', event => {
    if (event.target.closest('[data-close]')) modal.close();
    if (event.target !== modal) return;
    const box = modal.getBoundingClientRect();
    if (event.clientX < box.left || event.clientX > box.right ||
        event.clientY < box.top || event.clientY > box.bottom) modal.close();
  });
}
const film = $('#film');
const video = $('#film video');
$('#watch').onclick = () => {
  film.showModal();
  video.play().catch(() => { /* Native video controls remain available. */ });
};
film.onclose = () => {
  video.pause();
  video.currentTime = 0;
};
$('#privacy').onclick = () => $('#information').showModal();
for (const button of document.querySelectorAll('[data-contact]')) {
  button.onclick = () => {
    film.close();
    $('#contact-ask').hidden = false;
    $('#thanks').hidden = true;
    $('#contact').showModal();
  };
}
const contact = $('#contact-form');
function showError(form, message) {
  const error = form.querySelector('.error');
  error.hidden = !message;
  error.textContent = message;
}
contact.onsubmit = async event => {
  event.preventDefault();
  const button = contact.querySelector('button[type=submit]');
  button.disabled = true;
  showError(contact, '');
  try {
    const form = Object.fromEntries(new FormData(contact));
    form.accord = contact.elements.accord.checked;
    const result = await fetch('/api/demandes', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(form),
    });
    if (result.status === 422) return showError(contact, 'Vérifiez le nom de votre boutique et votre adresse e-mail.');
    if (!result.ok || !(await result.json()).ok) throw new Error();
    contact.reset();
    $('#contact-ask').hidden = true;
    $('#thanks').hidden = false;
    $('#thanks button').focus();
  } catch {
    showError(contact, 'Enregistrement impossible. Réessayez un peu plus tard.');
  } finally {
    button.disabled = false;
  }
};

// The only server-side data on this page is the fixed, fictional scenario.
// Edits and resolutions are held in this tab, keyed to one order AND one issue.
const done = new Set();
const drafts = new Map();
const settings = $('#settings-form');
const settingsPanel = $('#settings-panel');
const details = $('#details');
const rows = $('#rows');
const symbols = {stalled: 'van', late: 'clock', missing: 'box', return: 'return', repeat: 'message', ok: 'check', done: 'check'};
let orders = [];
let active = '#1048';
let filter = 'all';
let delays = new FormData(settings);
const key = order => order.number + ':' + order.alerts[0]?.code;
const completed = order => done.has(key(order));
const openCase = order => order.alerts.length > 0 && !completed(order);
const filters = {all: () => true, open: openCase, done: completed};

function selectView(before) {
  $('#before').setAttribute('aria-pressed', String(before));
  $('#after').setAttribute('aria-pressed', String(!before));
  $('#previous').hidden = !before;
  $('#current').hidden = before;
  $('#tools').hidden = before;
}
$('#before').onclick = () => selectView(true);
$('#after').onclick = () => selectView(false);
$('#compare').onclick = () => {
  selectView(false);
  filter = 'all';
  active = '#1048';
  render();
  $('#demo').scrollIntoView();
};
$('#inspect').onclick = () => {
  selectView(false);
  filter = 'all';
  active = '#1048';
  render();
};

function showOrder(order) {
  if (!order) {
    details.innerHTML = '<p class="empty">Sélectionnez une commande pour ouvrir son dossier.</p>';
    return;
  }
  const issue = order.alerts[0];
  const id = key(order);
  const n = order.requests;
  const messages = n > 1 ? `${n} demandes regroupées` : n === 1 ? '1 demande' : 'Aucune demande';
  const resolved = completed(order);
  details.innerHTML = `
    <div class="meta"><strong>${icon('box')} Dossier ${order.number}</strong><span>${messages}</span></div>
    <h3>${issue?.reason || 'Aucune alerte'}</h3>
    <p class="trace">${order.state} · ${order.event}</p>
    <p class="next">${icon(resolved || !issue ? 'check' : 'arrow')}
      ${resolved ? 'Dossier marqué comme traité dans cette démo.' : issue?.action || 'Rien à traiter avec ces seuils.'}</p>
    ${issue ? `
      <div class="draft">
        <div class="draft-title">
          <label for="draft">${icon('mail')} Brouillon de réponse</label>
          <button id="copy-draft">${icon('copy')} Copier</button>
        </div>
        <textarea id="draft" rows="4" spellcheck="true"></textarea>
      </div>
      <button class="btn compact ${resolved ? 'done' : ''}" id="resolve">
        ${resolved ? icon('reset') + 'Rouvrir le dossier' : icon('check') + 'Marquer comme traité'}
      </button>` : ''}`;
  if (!issue) return;
  const editor = $('#draft');
  editor.value = drafts.get(id) ?? issue.draft;
  editor.oninput = () => drafts.set(id, editor.value);
  const copy = $('#copy-draft');
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(editor.value);
      copy.innerHTML = `${icon('check')} Copié`;
    } catch {
      editor.focus();
      editor.select();
      copy.textContent = 'Texte sélectionné';
    }
    setTimeout(() => { copy.innerHTML = `${icon('copy')} Copier`; }, 2200);
  };
  $('#resolve').onclick = () => {
    if (resolved) done.delete(id);
    else done.add(id);
    $('#feedback').textContent = `Dossier ${order.number} ${resolved ? 'rouvert' : 'traité'}.`;
    render();
    if (mobile()) $('.board').scrollIntoView();
    else (rows.querySelector('[aria-pressed=true]') || $('#filters [aria-pressed=true]')).focus({preventScroll: true});
  };
}

function orderButton(order) {
  const issue = order.alerts[0];
  const resolved = completed(order);
  const code = resolved ? 'done' : issue?.code || 'ok';
  const label = resolved ? 'Traitée' : issue?.label || 'Sans alerte';
  const button = document.createElement('button');
  button.className = 'row';
  button.setAttribute('aria-pressed', String(order.number === active));
  button.innerHTML = `
    <img src="/static/${order.image}.webp" alt="">
    <span><strong>${order.number}</strong><small>${order.product}</small></span>
    <span class="badge ${code}">${icon(symbols[code])}${label}</span>
    <span class="count" aria-label="${order.requests} demandes">${icon('message')} ${order.requests}</span>
    ${icon('chevron')}`;
  button.onclick = () => {
    active = order.number;
    for (const row of rows.children) row.setAttribute('aria-pressed', String(row === button));
    showOrder(order);
    if (mobile()) details.scrollIntoView({block: 'nearest'});
  };
  return button;
}

function render() {
  const visible = orders.filter(filters[filter]);
  if (!visible.some(order => order.number === active)) active = visible[0]?.number;
  for (const tab of document.querySelectorAll('[data-filter]')) {
    const name = tab.dataset.filter;
    tab.setAttribute('aria-pressed', String(filter === name));
    tab.querySelector('span').textContent = orders.filter(filters[name]).length;
  }
  rows.replaceChildren(...visible.map(orderButton));
  if (!visible.length) {
    const line = filter === 'open' ? 'Tous les dossiers sont à jour.' : 'Aucune commande traitée pour le moment.';
    rows.innerHTML = `<div class="empty">${icon('box')}${line}<br><button>Afficher toutes les commandes</button></div>`;
    rows.querySelector('button').onclick = () => { filter = 'all'; render(); };
  }
  showOrder(visible.find(order => order.number === active));
}
for (const tab of document.querySelectorAll('[data-filter]')) {
  tab.onclick = () => { filter = tab.dataset.filter; render(); };
}

async function load(next, reset = false) {
  const apply = settings.querySelector('button[type=submit]');
  const resetButton = $('#reset-demo');
  apply.disabled = resetButton.disabled = true;
  try {
    const response = await fetch('/api/demo?' + new URLSearchParams(next));
    if (!response.ok) throw new Error();
    orders = await response.json();
    delays = next;
    if (reset) {
      drafts.clear();
      done.clear();
      active = '#1048';
    }
    filter = 'all';
    render();
    settingsPanel.close();
    $('#feedback').textContent = reset ? 'Démo réinitialisée.' : 'Seuils mis à jour.';
  } catch {
    if (settingsPanel.open) return showError(settings, 'Impossible de recalculer les alertes. Vérifiez les délais.');
    rows.innerHTML = '<div class="empty">Chargement impossible.<br><button>Réessayer</button></div>';
    rows.querySelector('button').onclick = () => load(next, reset);
  } finally {
    apply.disabled = resetButton.disabled = false;
  }
}
$('#adjust').onclick = () => {
  for (const [name, value] of delays) settings.elements[name].value = value;
  showError(settings, '');
  settingsPanel.showModal();
};
settings.onsubmit = event => {
  event.preventDefault();
  load(new FormData(settings));
};
$('#reset-demo').onclick = () => {
  settings.reset();
  load(new FormData(settings), true);
};
load(delays);
