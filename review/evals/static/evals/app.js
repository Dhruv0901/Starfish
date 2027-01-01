// Polling, the lease clock and shortcuts. Every action also works without this file. Nothing is kept in browser storage.
'use strict';
const $ = (id) => document.getElementById(id);
const typing = (el) => el && el.matches('textarea, select, input:not([type=radio]):not([type=checkbox])');

addEventListener('offline', () => { $('offline').hidden = false; });
addEventListener('online', () => { $('offline').hidden = true; });

for (const form of document.querySelectorAll('form[data-confirm]')) {
  form.addEventListener('submit', (e) => { if (!confirm(form.dataset.confirm)) e.preventDefault(); });
}

// Unsaved choices, and one submission per click. The server also refuses a second copy.
let unsaved = false;
for (const form of [$('score'), $('draft')].filter(Boolean)) {
  form.addEventListener('input', () => { unsaved = true; });
  form.addEventListener('submit', (e) => {
    if (!navigator.onLine) { e.preventDefault(); $('offline').hidden = false; return; }
    if (form.dataset.sent) { e.preventDefault(); return; }
    form.dataset.sent = '1';
    unsaved = false;
  });
}
addEventListener('pageshow', () => { for (const f of document.querySelectorAll('form[data-sent]')) delete f.dataset.sent; });
addEventListener('beforeunload', (e) => { if (unsaved) e.preventDefault(); });
if ($('error')) { $('error').focus(); unsaved = true; }

const lease = $('lease');
if (lease) {
  let ends = Date.now() + Number(lease.dataset.left) * 1000;
  const warn = (text) => { $('lease-warning').textContent = text; $('lease-warning').hidden = !text; };
  const tick = () => {
    const left = Math.max(0, Math.round((ends - Date.now()) / 1000));
    $('left').textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')} left`;
    if (!left) warn('Your time on this case has run out, so it cannot be submitted. Someone else may take it.');
    else if (left <= 120 && $('lease-warning').hidden) warn('Less than two minutes left. Choose More time to keep this case.');
  };
  tick();
  setInterval(tick, 1000);
  $('renew').addEventListener('click', async () => {
    const body = new FormData();
    body.set('revision', lease.dataset.revision);
    body.set('csrfmiddlewaretoken', document.querySelector('[name=csrfmiddlewaretoken]').value);
    try {
      const reply = await fetch(lease.dataset.renew, { method: 'POST', body, redirect: 'error' });
      const answer = await reply.json();
      if (!reply.ok) return warn(answer.error);
      ends = Date.now() + answer.left * 1000;
      warn('');
      tick();
    } catch {
      warn('More time could not be added. You may be offline or signed out. Your choices are still on this page.');
    }
  });

  const products = [...document.querySelectorAll('.product')];
  let at = -1;
  const go = (to) => {
    if (!products.length) return;
    at = Math.min(products.length - 1, Math.max(0, to));
    products.forEach((p, i) => p.classList.toggle('current', i === at));
    products[at].focus({ preventScroll: true });
    products[at].scrollIntoView({ block: 'nearest' });
  };
  const choose = (name, value) => {
    const input = document.querySelector(`#score input[name="${name}"][value="${value}"]`);
    if (input) input.click();
  };
  $('help-open').addEventListener('click', () => $('help').showModal());
  addEventListener('keydown', (e) => {
    if (typing(e.target) || $('help').open || e.altKey) return;
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') return void document.querySelector('#score button.primary').click();
    if (e.ctrlKey || e.metaKey) return;
    const rank = at >= 0 && products[at].dataset.rank;
    const overall = { P: 'pass', A: 'partial', F: 'fail', J: 'unjudgeable' }[e.key];
    const relevance = { 2: '2', 1: '1', 0: '0', u: 'unknown' }[e.key];
    const hard = { m: 'met', v: 'violated', n: 'none' }[e.key];
    if (e.key === '?') $('help').showModal();
    else if (e.key === 'j') go(at + 1);
    else if (e.key === 'k') go(at - 1);
    else if (overall) choose('overall', overall);
    else if (rank && relevance) choose(`relevance_${rank}`, relevance);
    else if (rank && hard) choose(`hard_${rank}`, hard);
    else if (rank && e.key === 'b') choose('best_rank', rank);
    else return;
    e.preventDefault();
  });
}

const live = $('live');
if (live) {
  let paused = false;
  let waiting = null;
  const rows = $('rows');
  const ids = (el) => [...el.querySelectorAll('[data-row]')].map((r) => r.dataset.row).join();
  const show = () => { if (waiting) rows.replaceChildren(...waiting); waiting = null; $('show-new').hidden = true; };
  $('show-new').addEventListener('click', () => { show(); scrollTo(0, 0); });
  $('pause').addEventListener('click', () => {
    paused = !paused;
    $('pause').setAttribute('aria-pressed', paused);
    $('pause').textContent = paused ? 'Resume updates' : 'Pause updates';
    $('live-state').textContent = paused ? 'Paused' : 'Checking every 10 seconds';
  });
  setInterval(async () => {
    if (paused || document.hidden) return;
    try {
      const reply = await fetch(live.dataset.refresh, { redirect: 'error' });
      if (!reply.ok) throw new Error();
      const page = new DOMParser().parseFromString(`<table><tbody>${await reply.text()}</tbody></table>`, 'text/html');
      const fresh = page.querySelector('tbody');
      $('live-state').textContent = `Checked at ${new Date().toLocaleTimeString()}`;
      const added = ids(fresh).split(',')[0] !== ids(rows).split(',')[0];
      waiting = [...fresh.children].map((r) => document.importNode(r, true));
      // Someone reading further down, or on a row, keeps their place until they ask for the new rows.
      const reading = scrollY > 200 || rows.contains(document.activeElement) || rows.matches(':hover');
      if (!reading) show();
      else $('show-new').hidden = !added;
    } catch {
      $('live-state').textContent = 'Could not update. You may be offline or signed out.';
    }
  }, 10000);
}
