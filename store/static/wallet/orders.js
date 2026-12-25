// Orders from this wallet's shops: collected from the gateways (locked), opened here, and matched with the payments that came in.
import * as W from './core.js';
import * as V from './vault.js';
import * as Shop from './shop.js';

const $ = (s) => document.querySelector(s);
const el = (tag, text, cls) => { const e = document.createElement(tag); if (text != null) e.textContent = text; if (cls) e.className = cls; return e; };
const STORE = 'dsw.orders.v1';                                                  // kept locked on this phone too: they hold customers' addresses

let app = null, shopKeys = null, current = null, list = [], unreadable = 0;
function all() { try { return JSON.parse(localStorage.getItem(STORE) || '{}'); } catch { return {}; } }
const book = () => ({ list: [], after: {}, ...(all()[app.keys().spend.address] || {}) });
function keep(fn) {
  const a = all(), k = app.keys().spend.address, b = book(); fn(b); a[k] = b;
  try { localStorage.setItem(STORE, JSON.stringify(a)); } catch { throw new Error('This browser has no room for more orders. Mark old ones as done.'); }
}

// app: the same as site.js, plus gateways: every gateway to collect from
export function setup(a) {
  app = a;
  if (!$('#h-orders')) return;
  $('#h-orders-go').addEventListener('click', (e) => app.busy(e.target, async () => { await refresh(true); }));
  $('#or-back').addEventListener('click', () => { app.show('home'); app.home(); });
  $('#or-done').addEventListener('click', (e) => app.busy(e.target, done));
}

async function ask(gw, path, body) {
  const c = new AbortController(), t = setTimeout(() => c.abort(), 12_000);
  try { const r = await fetch(`${gw}${path}`, { method: 'POST', body: JSON.stringify(body), signal: c.signal, credentials: 'omit' }), j = await r.json(); if (!r.ok || !j.ok) throw new Error(j.error); return j; }
  finally { clearTimeout(t); }
}
async function myKeys() { const k = app.keys(); if (shopKeys?.for !== k) shopKeys = { for: k, ...(await Shop.shopKeys(k.spend)) }; return shopKeys; }

async function collect() {
  const k = await myKeys(); let reached = 0;
  await Promise.all(app.gateways.map(async (gw) => {
    try {
      for (let i = 0; i < 20; i++) {
        const r = await ask(gw, '/.dweb/orders', { secret: k.secret, after: book().after[gw] || '' });
        if (app.keys() !== k.for) return;
        if (r.orders.length) keep((b) => {
          for (const o of r.orders) if (/^[0-9a-f]{32}$/.test(o.id) && o.order && !b.list.some((x) => x.id === o.id)) b.list.push({ id: o.id, order: o.order });
          b.after[gw] = String(r.orders.at(-1).at);
          const old = b.list.filter((x) => x.done); if (old.length > 500) b.list = b.list.filter((x) => !x.done || old.indexOf(x) >= old.length - 500);
        });
        reached += i === 0; if (!r.more) return;
      }
    } catch { /* another gateway may have them; the note below says so when none answered */ }
  }));
  return reached;
}

export async function refresh(asked = false) {
  if (!$('#h-orders')) return;
  const shops = app.sites().filter((s) => s.shop);
  if (!asked && !shops.length && !book().list.length) { $('#h-orders-note').textContent = ''; $('#h-orders-list').textContent = ''; return; }
  const k = app.keys(), reached = app.gateways.length ? await collect() : 0; if (app.keys() !== k) return;
  const keys = await myKeys(), open = [];
  unreadable = 0;
  for (const x of book().list.filter((y) => !y.done)) {
    try { const o = await Shop.openOrder(keys, x.order); open.push({ ...o, id: x.id, paid: x.paid, seen: x.seen }); } catch { unreadable++; }
  }
  if (open.some((o) => !o.paid)) {
    try {
      const h = (await V.history([k.spend.address])).items, got = Shop.payments(open, h);
      if (Object.keys(got).length && app.keys() === k) keep((b) => { for (const x of b.list) if (got[x.id]) x.paid = got[x.id].txid; });
      for (const o of open) if (got[o.id]) { o.paid = got[o.id].txid; o.conf = got[o.id].confirmations; }
    } catch { /* payments can't be checked right now: they show as not paid yet */ }
  }
  if (app.keys() !== k) return;
  for (const o of open) { o.shop = shops.find((s) => s.id === o.site)?.shop || null; o.wrong = Shop.judge(o, o.shop); }
  list = open.sort((a, b) => !!b.paid - !!a.paid || b.at - a.at);
  $('#h-orders-note').textContent = app.gateways.length && !reached ? 'No gateway answered, so newer orders may be missing. They’re kept for 60 days.' : !list.length ? 'No open orders.' : '';
  const ul = $('#h-orders-list'); ul.textContent = '';
  for (const o of list.slice(0, 50)) {
    const li = el('li'), box = el('div'), b = el('button', 'Open', 'btn sm ghost'); b.type = 'button'; b.setAttribute('aria-label', `Open order ${o.code}`); b.addEventListener('click', () => one(o));
    box.append(el('b', `${o.name || 'Someone'} · ${o.code}`), el('div', `${W.fromKoinu(o.amount)} DOGE · ${o.wrong ? 'Check this one' : state(o)}`, 'small muted')); li.append(box, b); ul.append(li);
  }
}
const state = (o) => (!o.paid ? 'Not paid yet' : o.conf === 0 ? 'Paid, waiting for a block' : 'Paid');

function one(o) {
  current = o; app.show('order'); $('#or-h').textContent = `Order ${o.code}`; $('#or-state').textContent = state(o) + (o.paid ? '' : '. Don’t send anything until it’s paid.');
  $('#or-warn').textContent = o.wrong; $('#or-warn').classList.toggle('hidden', !o.wrong);
  const dl = $('#or-sum'), row = (k, v) => { if (v) dl.append(el('dt', k), el('dd', v)); }; dl.textContent = '';
  for (const [id, n] of o.items) row(`${n} ×`, o.shop?.items.find((x) => x.id === id)?.name || `Product ${id}`);
  row('Amount', `${W.fromKoinu(o.amount)} DOGE`); row('Name', o.name); row('Contact', o.contact); row('Deliver to', o.address); row('Note', o.note); row('Ordered', o.at ? new Date(o.at).toLocaleString() : ''); row('Payment', o.paid || '');
}
async function done() {
  const o = current; if (!o.paid && !confirm('This order isn’t paid. Put it away anyway?')) return;
  keep((b) => { const x = b.list.find((y) => y.id === o.id); if (x) { x.done = Date.now(); delete x.order; } });
  const k = await myKeys(); await Promise.all(app.gateways.map((gw) => ask(gw, '/.dweb/orders/done', { secret: k.secret, ids: [o.id] }).catch(() => {})));
  app.show('home'); app.home();
}
