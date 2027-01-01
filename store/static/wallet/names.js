// .doge and .dogecoin names in ÐWallet: search, get one, pay one, and point it at a website.
//
// Getting a name takes two transactions. The first is locked with a key made only for this, and its lock already fixes every
// letter without showing them. Once it's in a block the name has its place in line, and only then is the second one, with the
// name in plain sight, sent. So nobody can see a name on its way and be faster. What a name points at is written the same way,
// locked with the key that holds the name: that's how everyone knows it was the holder.
import * as W from './core.js';
import * as V from './vault.js';

const $ = (s) => document.querySelector(s);
const el = (tag, text, cls) => { const e = document.createElement(tag); if (text != null) e.textContent = text; if (cls) e.className = cls; return e; };
const enc = new TextEncoder();
const LATE = 28;                                                               // blocks; at 30 the first transaction no longer counts

export function normal(s) {
  if (/\uff0e/.test(s)) return null;
  s = String(s || '').trim().replace(/[\uff01-\uff5e]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0xfee0)).replace(/[A-Z]/g, (c) => c.toLowerCase());
  return /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.(doge|dogecoin)$/.test(s) ? s : null;
}

// Both transactions, signed and read back. price(bytes): what the store asks for an inscription of that size. holder: the key of the address the name is (or will be) on.
export async function build({ spend, holder, utxos, name, record = null, price = () => null }) {
  if (normal(name) !== name) throw new Error('A name is letters, numbers and dashes, then .doge or .dogecoin.');
  const text = record ? JSON.stringify({ p: 'dns', op: 'config', name, ...record }) : name, type = record ? 'application/json' : 'text/plain', data = enc.encode(text);
  const r = await W.buildInscription({ key: spend, utxos, to: holder.address, contentType: type, data, storeFee: price(data.length), lockKey: record ? holder : await W.generateKey() });
  const back = W.readInscription(r.hexes);
  if (r.hexes.length !== 2 || back.contentType !== type || new TextDecoder().decode(back.data) !== text) throw new Error('Self-check failed. Nothing was sent.');
  return r;
}

// Who to pay for a name. Throws unless it's certain; warns about anything a careful person would want to know.
export function payTo(info, last = null) {
  if (info.free) throw new Error(`Nobody has ${info.name} yet, so there’s no one to pay. Check the spelling.`);
  if (!info.pay) throw new Error(`${info.name} is somewhere it can’t be paid. Ask them for their address.`);
  const changed = last && last !== info.pay;
  const warn = changed ? `Careful: ${info.name} pays a different address than last time you paid it. Ask them whether that’s right before you send.`
    : !info.final ? `${info.name} was registered less than an hour ago and could still go to someone else. Wait a little, or ask for the address.`
    : info.held < 1440 ? info.age - info.held <= 30 ? `${info.name} was only registered in the last day. Make sure it’s who you think it is.` : `${info.name} went to a new holder in the last day. Make sure it’s still who you think it is.`
    : !last ? 'You haven’t paid this name before. Check the spelling, letter by letter.' : '';
  return { address: info.pay, warn, bad: !!(changed || !info.final || info.held < 1440) };
}
export async function resolve(text) {
  const name = normal(text); if (!name) return null;
  const info = await V.nameInfo(name);
  if (info.name !== name || (info.pay && !(await W.isAddress(info.pay)))) throw new Error('That name can’t be checked right now.');
  return { name, ...payTo(info, (V.notes().paidNames || {})[name]) };
}
export function paid(name, address) { V.note((n) => { n.paidNames = { ...(n.paidNames || {}), [name]: address }; }); }

// ---------- the screen ----------
let app = null, found = null, open = null, mine = [], working = false;
export const nameOf = (id) => mine.find((x) => x.inscription === id)?.name || null;

// app: the same as site.js, plus sites(): the websites this wallet published
export function setup(a) {
  app = a;
  if (!$('#h-names')) return;
  $('#h-names-new').addEventListener('click', () => { app.show('names'); $('#nm-q').value = ''; clear(); $('#nm-q').focus(); });
  $('#nm-back').addEventListener('click', () => { app.show('home'); app.home(); });
  $('#nm-one-back').addEventListener('click', () => { app.show('home'); app.home(); });
  $('#nm-q').addEventListener('input', clear);
  $('#nm-q').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('#nm-look').click(); });
  $('#nm-look').addEventListener('click', (e) => app.busy(e.target, search));
  $('#nm-get').addEventListener('click', (e) => app.busy(e.target, () => begin(found.name)));
  $('#nm-site-go').addEventListener('click', (e) => app.busy(e.target, () => { const id = $('#nm-site').value; if (id === (open.site || '')) throw new Error('It already opens that.'); return begin(open.name, { site: id }); }));
  $('#nm-pay-go').addEventListener('click', (e) => app.busy(e.target, async () => {
    const to = $('#nm-pay').value.trim();
    if (to && !(await W.isAddress(to))) throw new Error('That isn’t a Dogecoin address.');
    if (to === (open.own_address ? open.pay : '')) throw new Error('Nothing changed.');
    await begin(open.name, { address: to });
  }));
  $('#nm-amt').addEventListener('input', tag);
  setInterval(() => { if (app.keys() && jobs().some((j) => !j.revealed)) step().catch(() => {}); }, 30_000);
}
const jobs = () => V.nameJobs().filter((j) => j.from === app.keys()?.spend.address);
function clear() { found = null; app.askAgain(); $('#nm-found').classList.add('hidden'); }

async function search() {
  let q = $('#nm-q').value.trim(); if (q && !/[.\uff0e]/.test(q)) q += '.doge';
  const name = normal(q); if (!name) throw new Error('Use letters, numbers and dashes, such as maria.doge or maria.dogecoin. No other signs.');
  $('#nm-q').value = name; clear();
  const info = await V.nameInfo(name); if (info.name !== name) throw new Error('That name can’t be checked right now.');
  found = info; const here = [app.keys().spend.address, app.keys().vault?.address].includes(info.holder);
  $('#nm-found').classList.remove('hidden'); $('#nm-get').classList.toggle('hidden', !info.free);
  $('#nm-h').textContent = info.free ? `${name} is free` : here ? `${name} is yours` : `${name} is taken`;
  $('#nm-t').textContent = info.free ? 'Get it once and it’s yours for good: no yearly fee, and nobody can take it back. It lands in your vault.'
    : here ? 'You’ll find it on the home screen.' : `It belongs to ${info.holder || 'an address nobody can pay'}. Only its holder can sell it or give it away.`;
  const dl = $('#nm-sum'); dl.textContent = '';
  if (!info.free) return;
  const k = app.keys(), r = await build({ spend: k.spend, holder: k.vault || k.spend, utxos: (await V.coins(k.spend.address)).coins, name, price: app.insPrice });
  for (const [a, b] of rows(r)) dl.append(el('dt', a), el('dd', b));
}
const rows = (r) => [...(r.platformFee ? [['To Dogecoin.Store', app.doge(r.platformFee)]] : []), ['Network fees', app.doge(r.fee)], ['Stays with it', app.doge(r.total - r.fee - r.platformFee)], ['Total', app.doge(r.total)], ['Time', 'A few minutes']];

// Step 1. record: null to get the name, or what to write about one you hold.
async function begin(name, record = null) {
  const notice = app.agreed();
  if (jobs().some((j) => j.name === name && !j.revealed)) throw new Error(`${name} already has something on its way. Wait for that first.`);
  const k = app.keys(), info = await V.nameInfo(name);
  if (info.name !== name) throw new Error('That name can’t be checked right now.');
  let holder = k.vault || k.spend;
  if (record) {
    holder = [k.spend, k.vault].find((x) => x && x.address === info.holder);
    if (!holder) throw new Error(`${name} isn’t in this wallet any more.`);
  } else if (!info.free) { clear(); throw new Error(`${name} was just taken.`); }
  const r = await build({ spend: k.spend, holder, utxos: (await V.coins(k.spend.address)).coins, name, record, price: app.insPrice });
  const what = record ? ('site' in record ? (record.site ? `Point ${name} at that website` : `Stop ${name} from opening a website`) : record.address ? `Send payments for ${name} to ${record.address}` : `Send payments for ${name} to whoever holds it`) : `Get ${name}`;
  if (!confirm(`${what}? It costs ${app.doge(r.total)} in all. It’s public and permanent, and can’t be refunded.`)) return;
  const job = { from: k.spend.address, name, record, id: r.id, commit: r.txids[0], hexes: r.hexes, notice, at: Date.now() };
  V.saveNameJobs((l) => [...l, job]);                                          // kept first, so nothing can be lost in between
  try { await V.send(r.hexes[0], app.own(), record ? `${name}: a change (1 of 2)` : 'A name (1 of 2)'); } catch (e) { V.saveNameJobs((l) => l.filter((j) => j.id !== r.id)); throw e; }
  app.show('home'); app.home();
  app.msg(record ? `Step 1 of 2 is sent. Keep ÐWallet open for a minute or two: step 2 goes out by itself after the next block.` : `Step 1 of 2 is sent, without showing the name to anyone. Keep ÐWallet open for a minute or two: step 2 goes out by itself after the next block.`);
}

// Step 2, once step 1 is in a block.
export async function step() {
  if (working) return;
  working = true;
  try {
    const k = app.keys(), todo = jobs().filter((j) => !j.revealed); if (!todo.length) return;
    const coins = (await V.coins(k.spend.address)).coins;
    const set = (j, x) => V.saveNameJobs((l) => l.map((y) => (y.id === j.id ? { ...y, ...x } : y)));
    for (const j of todo) {
      const c = coins.find((x) => x.txid === j.commit && x.vout === 1);
      if (!c || !(c.confirmations > 0)) continue;
      const info = await V.nameInfo(j.name).catch(() => null);
      if (j.record && c.confirmations > LATE) { set(j, { revealed: true, failed: 'This took longer than half an hour, so it wouldn’t count any more. Do it again, and keep ÐWallet open.' }); continue; }
      if (!j.record && info && !info.free && info.age > c.confirmations - 1) { set(j, { revealed: true, failed: 'Someone else got it just before you. The name was not sent.' }); continue; }
      if (!j.record && !info && c.confirmations < LATE - 8) continue;            // can't check right now, and there's time to wait
      if (app.keys() !== k) return;
      const r = await V.inscribe(j.hexes, app.own(), 1, { notice: j.notice });
      set(j, { revealed: true, hexes: null });
      V.labelTx(r.txids[1], j.record ? `${j.name}: a change` : `Name ${j.name}`);
      app.msg(j.record ? `${j.name}: sent. It counts from the next block.` : `${j.name} is on its way to your vault. It shows here after the next block.`);
    }
  } finally { working = false; }
  await refresh();
}

export async function refresh() {
  if (!$('#h-names')) return;
  const k = app.keys(), ul = $('#h-names-list');
  let list = null;
  try { list = (await Promise.all([k.vault, k.spend].filter(Boolean).map((x) => V.namesOn(x.address)))).flatMap((r) => r.names); } catch { /* shown below */ }
  if (app.keys() !== k) return;
  if (list) {
    mine = list;
    // A job is over once the names list shows what it did.
    for (const j of jobs().filter((x) => x.revealed && !x.failed)) {
      const n = list.find((x) => x.name === j.name), done = !j.record ? n?.inscription === j.id : n && (!('site' in j.record) || (n.site || '') === j.record.site) && (!('address' in j.record) || (n.own_address ? n.pay : '') === j.record.address);
      if (done) V.saveNameJobs((l) => l.filter((x) => x.id !== j.id));
      else if (Date.now() - j.at > 3 * 3600_000) V.saveNameJobs((l) => l.map((x) => (x.id === j.id ? { ...x, failed: j.record ? 'This change didn’t come through. Try it again.' : 'This name didn’t come through. Look it up: someone may have been first.' } : x)));
    }
  }
  ul.textContent = '';
  for (const j of jobs()) {
    const li = el('li'), box = el('div'); box.append(el('b', j.name), el('div', j.failed || (j.revealed ? 'Step 2 sent. Waiting for a block.' : 'Step 1 sent. Step 2 follows after the next block: keep ÐWallet open.'), 'small muted')); li.append(box);
    if (j.failed) { const b = el('button', 'OK', 'btn sm ghost'); b.type = 'button'; b.addEventListener('click', () => { V.saveNameJobs((l) => l.filter((x) => x.id !== j.id)); refresh(); }); li.append(b); }
    ul.append(li);
  }
  for (const n of mine) {
    const li = el('li'), box = el('div'), b = el('button', 'Open', 'btn sm ghost');
    box.append(el('b', n.name), el('div', !n.final ? 'Yours for certain within half an hour' : n.site ? 'Opens a website' : 'No website yet', 'small muted'));
    b.type = 'button'; b.setAttribute('aria-label', `Open ${n.name}`); b.addEventListener('click', () => one(n)); li.append(box, b); ul.append(li);
  }
  $('#h-names-note').textContent = list ? '' : 'Your names can’t be checked right now. They’re safe; try again in a few minutes.';
}

// ---------- one of my names ----------
function one(n) {
  open = n; app.show('name'); $('#nm-one').textContent = n.name;
  const sel = $('#nm-site'), list = app.sites(); sel.textContent = '';
  const add = (v, t) => { const o = el('option', t); o.value = v; sel.append(o); };
  add('', 'No website');
  for (const s of list) add(s.id, `${s.title} (${new Date(s.at).toLocaleDateString()})`);
  if (n.site && !list.some((s) => s.id === n.site)) add(n.site, `The site it opens now (${n.site.slice(0, 8)}…)`);
  sel.value = n.site || '';
  $('#nm-pay').value = n.own_address ? n.pay : ''; $('#nm-pay').placeholder = `Empty: ${n.holder}`;
  const a = $('#nm-link'); a.classList.toggle('hidden', !(app.gateway && n.site)); a.href = `${address(n.name)}`; a.textContent = a.href.replace(/^https?:\/\//, '');
  $('#nm-amt').value = ''; tag();
}
export function address(name, gateway = app.gateway) { const u = new URL(gateway); return `${u.protocol}//${name}.${u.host}/`; }
export function tagLink(name, amount, { gateway, wallet }) {
  const amt = amount ? `?amount=${amount}` : '';
  return gateway ? `${address(name, gateway)}.dweb/pay${amt}` : `${wallet}#pay=${name}${amt}`;
}
function tag() {
  let amt = $('#nm-amt').value.trim(); try { amt = amt ? W.fromKoinu(W.toKoinu(amt)) : ''; $('#nm-tag-note').textContent = ''; } catch { amt = ''; $('#nm-tag-note').textContent = 'That amount can’t be read, so it’s left out.'; }
  const link = tagLink(open.name, amt, { gateway: app.gateway, wallet: location.origin + location.pathname });
  $('#nm-tag').textContent = link;
  try { const q = window.qrcode(0, 'M'); q.addData(link); q.make(); $('#nm-qr').src = q.createDataURL(6, 2); } catch { /* the link still works */ }
}
