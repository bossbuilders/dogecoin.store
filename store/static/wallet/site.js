// "My website" in ÐWallet: pick files, see problems and the exact price, publish, and carry on after a pause.
import * as W from './core.js';
import * as V from './vault.js';
import * as D from './dweb.js';
import * as Shop from './shop.js';

const $ = (s) => document.querySelector(s);
const el = (tag, text, cls) => { const e = document.createElement(tag); if (text != null) e.textContent = text; if (cls) e.className = cls; return e; };
const kb = (n) => (n < 1000 ? `${n} bytes` : `${(n / 1000).toFixed(n < 10_000 ? 1 : 0)} KB`);
const nap = (ms) => new Promise((ok) => setTimeout(ok, ms));

let app = null, checked = null, made = null, updating = null, running = false, goods = [], shop = null, oldPhoto = null, shown = null;
// app: { keys(), show(view), home(), msg(text, isError), doge(koinu), busy(button, fn), insPrice(bytes), agreed(), askAgain(), own(), gateway }
export function setup(a) {
  app = a;
  if (!$('#h-site')) return;
  $('#h-site-new').addEventListener('click', () => open());
  $('#st-back').addEventListener('click', () => { app.show('home'); app.home(); });
  $('#st-files').addEventListener('change', () => pick([...$('#st-files').files].map((f) => [f.name, f])));
  $('#st-folder').addEventListener('change', () => pick([...$('#st-folder').files].map((f) => [f.webkitRelativePath || f.name, f])));
  if (!('webkitdirectory' in document.createElement('input')) || /iPhone|iPad|Android/.test(navigator.userAgent)) $('#st-folder-box').classList.add('hidden');
  $('#st-quick').addEventListener('click', (e) => app.busy(e.target, quick));
  $('#ai-go')?.addEventListener('click', (e) => app.busy(e.target, draft));
  $('#q-add').addEventListener('click', () => { goods.push({}); drawGoods(); $(`#g-n${goods.length - 1}`).focus(); });
  $('#st-look').addEventListener('click', look);
  $('#st-price').addEventListener('click', (e) => app.busy(e.target, price));
  $('#st-go').addEventListener('click', (e) => app.busy(e.target, publish));
  $('#h-site-resume').addEventListener('click', (e) => app.busy(e.target, resume));
  $('#h-site-drop').addEventListener('click', giveUp);
}
const mine = (j) => j && j.from === app.keys()?.spend.address;
export const sites = () => (V.notes().sites || []).filter(mine);

function open(from = null) {
  updating = from; checked = made = null; app.show('site');
  $('#st-h').textContent = from ? `Update “${from.title}”` : 'Put a website on Dogecoin';
  $('#st-updating').classList.toggle('hidden', !from);
  for (const i of ['#st-files', '#st-folder', '#q-photo', '#q-name', '#q-line', '#q-about', '#q-l1', '#q-u1', '#q-l2', '#q-u2', '#q-ship']) $(i).value = '';
  $('#q-deliver').checked = $('#q-shop').open = false; goods = []; shop = oldPhoto = shown = null; drawGoods();
  if ($('#ai-say')) { $('#ai-say').value = $('#ai-photos').value = ''; $('#ai-note').textContent = ''; }
  $('#st-title').value = from?.title || '';
  draw();
  if (from?.shop) bringBack(from).catch((e) => app.msg(e.message, true));
}

// ---------- 1: the files ----------
async function pick(files) {
  try {
    if (files.length > 1000) throw new Error('That’s too many files.');
    if (files.reduce((a, [, f]) => a + f.size, 0) > 40_000_000) throw new Error('That’s far too big for a site.');
    let list = [];
    for (const [path, f] of files) {
      const data = new Uint8Array(await f.arrayBuffer());
      if (/\.zip$/i.test(path)) list = list.concat(await D.unzip(data)); else list.push({ path, data });
    }
    shop = shown = null; await take(list);
  } catch (e) { checked = made = null; draw(); app.msg(e.message, true); }
}
async function photoOf(f, name) {
  const ext = (f.name.split('.').pop() || '').toLowerCase();
  if (!['png', 'jpg', 'jpeg', 'gif', 'webp'].includes(ext)) throw new Error('Pick a JPG, PNG, GIF or WebP photo.');
  const p = await smaller(f, ext); return { ...p, path: p.path.replace('photo', name) };
}
async function quick() {
  const f = $('#q-photo').files[0], photo = f ? await photoOf(f, 'photo') : oldPhoto;
  const page = { name: $('#q-name').value, line: $('#q-line').value, about: $('#q-about').value, photo, links: [{ label: $('#q-l1').value.trim(), url: $('#q-u1').value.trim() }, { label: $('#q-l2').value.trim(), url: $('#q-u2').value.trim() }] };
  let files = D.quickPage(page); shop = null;                                   // also checks the name and the links
  const items = goods.filter((g) => g.name || g.price || g.photo);
  if (items.length) {
    if (!app.gateway) throw new Error('A shop needs a gateway to take its orders, and none is set up yet.');
    const s = Shop.shopFiles({ ...page, links: D.goodLinks(page.links), products: items, ship: $('#q-ship').value, deliver: $('#q-deliver').checked, pay: app.keys().spend.address, keys: await Shop.shopKeys(app.keys().spend), wallet: location.origin + location.pathname });
    files = s.files; shop = { items: s.shop.items.map(({ id, name, price }) => ({ id, name, price })), ship: s.shop.ship || '' };
  }
  shown = { ...page, items, ship: shop?.ship || '' };
  await take(files);
  if (!$('#st-title').value) $('#st-title').value = $('#q-name').value.trim().slice(0, 100);
}
// Phone photos are several MB and carry the place they were taken. Redrawing makes them small and drops all of that.
async function smaller(f, ext) {
  if (ext === 'gif') return { path: 'photo.gif', data: new Uint8Array(await f.arrayBuffer()) };
  let img; try { img = await createImageBitmap(f); } catch { throw new Error('That photo can’t be opened. Try a JPG or PNG.'); }
  for (const [side, q] of [[1200, 0.8], [1000, 0.72], [800, 0.65]]) {
    const k = Math.min(1, side / Math.max(img.width, img.height)), c = document.createElement('canvas');
    c.width = Math.max(1, Math.round(img.width * k)); c.height = Math.max(1, Math.round(img.height * k));
    const g = c.getContext('2d'); g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height); g.drawImage(img, 0, 0, c.width, c.height);
    const b = await new Promise((ok) => c.toBlob(ok, 'image/jpeg', q));
    if (b && (b.size < 120_000 || side === 800)) return { path: 'photo.jpg', data: new Uint8Array(await b.arrayBuffer()) };
  }
  throw new Error('That photo can’t be made small enough.');
}
async function take(list) { checked = await D.check(list); made = null; draw(); $('#st-found').scrollIntoView({ block: 'nearest' }); }

// ---------- products ----------
function drawGoods() {
  const box = $('#q-items'); box.textContent = '';
  goods.forEach((g, i) => {
    const d = el('div', null, 'dsw-good'), field = (id, label, key, more = {}) => {
      const f = el('div', null, 'field'), l = el('label', label), n = el(more.area ? 'textarea' : 'input'); n.id = `g-${id}${i}`; l.htmlFor = n.id; n.maxLength = more.max || 80; n.autocomplete = 'off'; if (more.mode) n.inputMode = more.mode; if (more.area) n.rows = 2;
      n.value = g[key] || ''; n.addEventListener('input', () => { g[key] = n.value; }); f.append(l, n); return f;
    };
    const pf = el('div', null, 'field'), pl = el('label', g.photo ? 'Photo (you have one; pick another to change it)' : 'Photo (optional)'), pi = el('input'), rm = el('button', `Remove product ${i + 1}`, 'btn sm ghost');
    pi.type = 'file'; pi.id = `g-f${i}`; pi.accept = 'image/png,image/jpeg,image/gif,image/webp'; pl.htmlFor = pi.id; pf.append(pl, pi);
    pi.addEventListener('change', async () => { try { if (pi.files[0]) g.photo = await photoOf(pi.files[0], `p${i + 1}-${Math.random().toString(36).slice(2, 6)}`); } catch (e) { pi.value = ''; app.msg(e.message, true); } });
    rm.type = 'button'; rm.addEventListener('click', () => { goods.splice(i, 1); drawGoods(); });
    d.append(field('n', `Product ${i + 1}`, 'name'), field('p', 'Price (DOGE)', 'price', { mode: 'decimal', max: 20 }), field('a', 'About it (optional)', 'about', { max: 300, area: true }), pf, rm); box.append(d);
  });
}
// How the page will read, drawn here from the same words and photos.
let urls = [];
function preview() {
  const box = $('#st-prev'), pic = (p) => { const i = el('img'), u = URL.createObjectURL(new Blob([p.data])); urls.push(u); i.src = u; i.alt = ''; return i; };
  urls.forEach((u) => URL.revokeObjectURL(u)); urls = []; box.textContent = '';
  if (shown.photo) box.append(pic(shown.photo));
  box.append(el('h2', shown.name.trim())); if (shown.line) box.append(el('p', shown.line)); if (shown.about) box.append(el('p', shown.about, 'pre'));
  for (const g of shown.items) { const d = el('div', null, 'g'); if (g.photo) d.append(pic(g.photo)); d.append(el('b', g.name), el('div', `${g.price} DOGE`)); if (g.about) d.append(el('p', g.about, 'small')); box.append(d); }
  if (shown.ship) box.append(el('p', `Delivery: ${shown.ship} DOGE`, 'small'));
}

// ---------- DogeAI fills in the form ----------
async function draft() {
  const now = { name: $('#q-name').value, line: $('#q-line').value, about: $('#q-about').value, products: goods.map((g) => ({ name: g.name || '', price: g.price || '', about: g.about || '' })), ship: $('#q-ship').value, deliver: $('#q-deliver').checked,
    links: [{ label: $('#q-l1').value, url: $('#q-u1').value }, { label: $('#q-l2').value, url: $('#q-u2').value }].filter((l) => l.url) };
  const empty = !now.name && !now.about && !now.products.length, was = goods, photos = {}, picked = [...$('#ai-photos').files].slice(0, Shop.LIMITS.items);
  const r = await V.siteDraft({ say: $('#ai-say').value, now: empty ? null : now }), p = r.page;
  p.items.forEach((x, i) => { photos[i] = was.find((g) => g.photo && (g.name || '').trim().toLowerCase() === x.name.toLowerCase())?.photo || null; });
  let n = 0;
  for (const f of picked) {                                                       // each photo goes to the next product without one; a page without products gets the first
    const i = p.items.findIndex((_, k) => !photos[k]);
    if (i >= 0) photos[i] = await photoOf(f, `p${i + 1}-${Math.random().toString(36).slice(2, 6)}`); else if (!p.items.length && !n) oldPhoto = await photoOf(f, 'photo'); else break;
    n++;
  }
  fill(p, photos); $('#ai-photos').value = ''; $('#ai-say').value = ''; checked = made = shown = null; draw();
  const no = p.items.filter((x) => !x.price).map((x) => x.name);
  $('#ai-note').textContent = [`It’s filled in below. Read it through: once published it can’t be taken back.`, no.length ? `Still needs a price: ${no.join(', ')}.` : '', r.left_out.length ? `Left out, because you didn’t say it: ${r.left_out.join(', ')}.` : '', n < picked.length ? `${picked.length - n} photo${picked.length - n === 1 ? '' : 's'} had no product to go with.` : '', 'Want a change? Tell DogeAI again, or change it yourself.'].filter(Boolean).join(' ');
  $('#q-name').scrollIntoView({ block: 'center' });
}

// Fills the form in: from an earlier version of a shop, or from a draft. photos: product number -> { path, data }.
export function fill(s, photos = {}) {
  for (const [id, v] of [['#q-name', s.name], ['#q-line', s.line], ['#q-about', s.about], ['#q-ship', s.ship], ['#q-l1', s.links?.[0]?.label], ['#q-u1', s.links?.[0]?.url], ['#q-l2', s.links?.[1]?.label], ['#q-u2', s.links?.[1]?.url]]) $(id).value = v || '';
  goods = (s.items || []).map((x, i) => ({ name: x.name, price: x.price, about: x.about || '', photo: photos[i] || null }));
  $('#q-deliver').checked = !!s.deliver; $('#q-shop').open = goods.length > 0; drawGoods();
}
// Reads an earlier version back from the gateway. Every file must match the hash in the site's own list.
async function bringBack(from) {
  if (!app.gateway) return;
  app.msg('Bringing back your shop…');
  const sorry = 'Your shop can’t be read back right now. Try again in a few minutes.';
  const at = `${app.gateway}/s/${D.toCode(from.id)}`, get = async (p) => { const r = await fetch(at + p, { credentials: 'omit' }).catch(() => null); if (!r?.ok) throw new Error(sorry); return new Uint8Array(await r.arrayBuffer()); };
  const list = D.readSite(await get('/.dweb/site.json')); if (list.id !== from.id) throw new Error(sorry);
  const file = async (p) => { const b = await get(p); if (W.hex(await W.sha256(b)) !== list.sha256[p]) throw new Error('That gateway sent something else than what’s on Dogecoin.'); return b; };
  const s = Shop.readShop(await file('/shop.json')), photo = async (p) => (p ? { path: p.slice(1), data: await file(p) } : null), photos = {};
  for (const [i, x] of s.items.entries()) photos[i] = await photo(x.photo);
  const main = await photo(s.photo);
  if (updating !== from) return;
  fill(s, photos); oldPhoto = main; app.msg('Here’s your shop as it is now. Change what you like, then press “Make the page”.');
}

function rowsInto(dl, rows) { dl.textContent = ''; for (const [k, v] of rows) dl.append(el('dt', k), el('dd', v)); }
function draw() {
  $('#st-prev').classList.toggle('hidden', !shown || !checked); if (shown && checked) preview();
  $('#st-found').classList.toggle('hidden', !checked); $('#st-pay').classList.toggle('hidden', !made);
  if (!checked) return;
  const bad = $('#st-bad'), warn = $('#st-warn'), ul = $('#st-list');
  bad.textContent = warn.textContent = ul.textContent = '';
  for (const p of checked.problems.slice(0, 12)) bad.append(el('li', p));
  for (const p of checked.warnings.slice(0, 12)) warn.append(el('li', p));
  $('#st-bad-box').classList.toggle('hidden', !checked.problems.length); $('#st-warn-box').classList.toggle('hidden', !checked.warnings.length);
  $('#st-count').textContent = `${checked.files.length} file${checked.files.length === 1 ? '' : 's'}, ${kb(checked.total)}`;
  for (const f of checked.files) { const li = el('li'); li.append(el('span', f.path), el('span', kb(f.data.length), 'small muted')); ul.append(li); }
  $('#st-price').disabled = !!checked.problems.length; $('#st-look').classList.toggle('hidden', !!shown || !checked.files.some((f) => f.path === '/index.html'));
}
// A copy of the first page to look at. It's opened as a file, never inside the wallet.
function look() {
  const f = checked.files.find((x) => x.path === '/index.html'), a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([f.data], { type: 'application/octet-stream' })); a.download = 'index.html'; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

// ---------- 2: the exact price ----------
// Files this wallet already put on Dogecoin are used again, but only if their coin is confirmed and still here.
async function known() {
  const to = app.keys().vault || app.keys().spend, n = V.notes().siteFiles || {}, here = new Set((await V.coins(to.address)).coins.filter((c) => c.confirmations > 0 && c.vout === 0).map((c) => `${c.txid}i0`));
  return Object.fromEntries(Object.entries(n).filter(([, id]) => here.has(id)));
}
async function price() {
  if (!checked || checked.problems.length) throw new Error('Fix the problems first.');
  if (V.siteJob()) throw new Error('Finish the last website first (on the home screen).');
  if (V.notes().inscribing) throw new Error('Finish the last inscription first (on the home screen).');
  const k = app.keys(), c = await V.coins(k.spend.address), to = (k.vault || k.spend).address, have = await known();
  try {
    made = await D.plan({ key: k.spend, utxos: c.coins, to, title: $('#st-title').value, files: checked.files, prev: updating?.id || null, have, price: app.insPrice,
      progress: (i, n) => app.msg(`Preparing ${i + 1} of ${n}…`) });
  } catch (e) {
    if (!/not enough/i.test(e.message)) throw e;
    const left = [...new Map(checked.files.map((f) => [`${f.sha} ${f.type}`, f])).values()].filter((f) => !have[`${f.sha} ${f.type}`]), list = { type: 'application/json', data: new Uint8Array(300 + checked.files.length * 200) };
    const about = [...left, list].reduce((a, f) => a + W.inscriptionQuote({ contentType: f.type, data: f.data, storeFee: app.insPrice(f.data.length) }).total, 1_000_000n);
    throw new Error(`You need about ${app.doge(about)} in your spending address. You have ${app.doge(V.summarize(c.coins).free)} free.`);
  }
  app.msg('');
  const again = new Set(checked.files.map((f) => `${f.sha} ${f.type}`)).size - made.fresh;
  rowsInto($('#st-sum'), [['New files', `${made.fresh}, and the list of files`], ...(again ? [['Already on Dogecoin', `${again}, used again for free`]] : []),
    ['Network fees', app.doge(made.fee)], ...(made.platformFee ? [['To Dogecoin.Store', app.doge(made.platformFee)]] : []),
    ['Stays with your files', app.doge(made.total - made.fee - made.platformFee)], ['Total', app.doge(made.total)], ['Transactions', String(made.txs)], ['Time', `About ${made.minutes} minutes`],
    ['Address', app.gateway ? D.addressOf(app.gateway, made.id) : `Code ${made.code}`]]);
  app.askAgain(); $('#st-pay').classList.remove('hidden'); $('#st-pay').scrollIntoView({ block: 'nearest' });
}

// ---------- 3: sending ----------
async function publish() {
  if (!made) throw new Error('See the price first.');
  const notice = app.agreed();
  const k = app.keys(), title = $('#st-title').value.trim() || 'My website';
  if (!confirm(`Publish “${title}” for ${app.doge(made.total)}? It’s public and permanent, and can’t be undone or refunded once it starts.`)) return;
  const job = { v: 1, from: k.spend.address, id: made.id, code: made.code, title, files: checked.files.length, bytes: checked.total, prev: updating?.id || null, at: Date.now(), ids: made.ids, shop, notice,
    chains: made.chains.map((c) => ({ name: c.name, id: c.id, hexes: c.hexes, sent: 0 })) };
  V.saveSiteJob(job, made.chains.flatMap((c) => c.used));                       // throws when the phone has no room: then nothing was sent
  made = null; app.show('home');
  await send(job);
}

async function send(job) {
  if (running) throw new Error('It’s already being sent.');
  running = true;
  try {
    for (const [i, c] of job.chains.entries()) {
      while (c.sent < c.hexes.length) {
        app.msg(`Website: ${i + 1} of ${job.chains.length} (${c.name})… keep this page open.`);
        try {
          const r = await V.inscribe(c.hexes, app.own(), c.sent, { notice: job.notice });
          (r.txids || []).forEach((t, n) => V.labelTx(t, n === r.txids.length - 1 ? `Website “${job.title}”: ${c.name}` : 'Website (part)'));
          c.sent = c.hexes.length;
        } catch (e) {
          c.sent = e.sent ?? c.sent; V.saveSiteJob(job);
          if (!e.waiting) throw e;
          app.msg(`Website: waiting for the next block (about a minute). ${i} of ${job.chains.length} done. Keep this page open, or carry on later from the home screen.`);
          await nap(60_000);
          continue;
        }
        V.saveSiteJob(job);
      }
    }
  } finally { running = false; }
  V.note((n) => {
    n.siteFiles = Object.fromEntries(Object.entries({ ...(n.siteFiles || {}), ...job.ids }).slice(-1000));
    n.sites = [{ from: job.from, id: job.id, code: job.code, title: job.title, files: job.files, bytes: job.bytes, prev: job.prev, at: job.at, ...(job.shop ? { shop: job.shop } : {}) }, ...(n.sites || [])].slice(0, 100);
  });
  V.saveSiteJob(null);
  app.msg('Every part is sent. Your site opens once it’s in a block, usually a few minutes.');
  app.home();
}
async function resume() { const j = V.siteJob(); if (!mine(j)) return; await send(j); }
function giveUp() {
  const j = V.siteJob(); if (!mine(j) || running) return;
  const done = j.chains.filter((c) => c.sent === c.hexes.length).length;
  if (!confirm(`Stop publishing “${j.title}”? ${done} of ${j.chains.length} parts are already sent and paid for. If you publish the same files again later, those are used again for free.`)) return;
  const ids = new Set(j.chains.filter((c) => c.sent === c.hexes.length).map((c) => c.id));
  V.note((n) => { n.siteFiles = { ...(n.siteFiles || {}), ...Object.fromEntries(Object.entries(j.ids).filter(([, id]) => ids.has(id))) }; });
  V.saveSiteJob(null); app.home();
}

// ---------- on the home screen ----------
export async function refresh() {
  if (!$('#h-site')) return;
  const j = V.siteJob(), ul = $('#h-site-list'), keys = app.keys(), list = sites();
  $('#h-site-pending').classList.toggle('hidden', !mine(j) || running);
  if (mine(j)) $('#h-site-left').textContent = `“${j.title}” isn’t finished: ${j.chains.filter((c) => c.sent === c.hexes.length).length} of ${j.chains.length} parts sent.`;
  ul.textContent = '';
  if (!list.length) return;
  const to = keys.vault || keys.spend, coins = (await V.coins(to.address).catch(() => ({ coins: [] }))).coins;
  if (app.keys() !== keys) return;
  for (const s of list) {
    const li = el('li'), box = el('div', null, 'dsw-site'), old = list.some((x) => x.prev === s.id), c = coins.find((x) => `${x.txid}i0` === s.id);
    const state = s.confirmed || c?.confirmations > 0 ? (old ? 'Earlier version, still online' : 'On Dogecoin') : 'Waiting for a block';
    if (c?.confirmations > 0 && !s.confirmed) V.note((n) => { const x = (n.sites || []).find((y) => y.id === s.id); if (x) x.confirmed = true; });
    box.append(el('b', s.title), el('div', `${state} · ${s.files} file${s.files === 1 ? '' : 's'} · ${kb(s.bytes)}`, 'small muted'));
    if (app.gateway) { const a = el('a', D.addressOf(app.gateway, s.id).replace(/^https?:\/\//, ''), 'small'); a.href = D.addressOf(app.gateway, s.id); a.target = '_blank'; a.rel = 'noopener noreferrer'; box.append(a); } else box.append(el('code', s.code));
    li.append(box);
    if (!old) { const b = el('button', 'Update', 'btn sm ghost'); b.type = 'button'; b.addEventListener('click', () => open(s)); li.append(b); }
    ul.append(li);
  }
}
