// ÐWallet app (wallet.dogecoin.store/wallet/). Keys stay in memory only while unlocked.
import * as W from './core.js';
import * as V from './vault.js';

const $ = (s) => document.querySelector(s);
const main = $('#main');
const views = ['insecure', 'closed', 'setup', 'backup', 'unlock', 'home', 'send', 'confirm', 'done', 'doginal', 'buy'];
let keys = null, idle = 0, pending = null;

function show(v) { for (const x of views) $('#v-' + x).classList.toggle('hidden', x !== v); msg(''); window.scrollTo(0, 0); }
function msg(t, err = false) { const m = $('#msg'); m.textContent = t; m.classList.toggle('err', err); }
const doge = (k) => `Ð ${Number(W.fromKoinu(k)).toLocaleString(undefined, { maximumFractionDigits: 8 })}`;
async function busy(btn, fn) {
  btn.disabled = true; const t = btn.textContent; btn.textContent = 'Working…';
  try { await fn(); } catch (e) { msg(e.message || String(e), true); } finally { btn.disabled = false; btn.textContent = t; }
}

const insecure = location.protocol === 'http:' && !/^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname);
const secureUrl = () => 'https://' + location.host + location.pathname;

function start() {
  if (insecure) {                     // keys are never opened on an unencrypted page
    if (!V.saved()) { location.replace(secureUrl()); return; }
    return show('insecure');
  }
  if (main.dataset.open !== '1') return show('closed');
  const v = V.saved();
  if (!v) return show('setup');
  $('#u-addr').textContent = `Address ${v.spend.address}`;
  show('unlock'); $('#u-pass').focus();
}

// ---------- create / import ----------
$('#c-go').addEventListener('click', (e) => busy(e.target, async () => {
  const p = $('#c-pass').value;
  if (p.length < 10) throw new Error('Use a passphrase of at least 10 characters.');
  if (p !== $('#c-pass2').value) throw new Error('The passphrases don’t match.');
  keys = (await V.create(p)).keys; $('#c-pass').value = $('#c-pass2').value = '';
  show('backup');
}));
$('#i-file').addEventListener('change', async (e) => { const f = e.target.files[0]; if (f) $('#i-text').value = await f.text(); });
$('#i-go').addEventListener('click', (e) => busy(e.target, async () => {
  const parsed = V.parseKeyFile($('#i-text').value), p = $('#i-pass').value;
  const spend = await W.decryptKey(parsed.spend, p);
  if (parsed.vault) { const vault = await W.decryptKey(parsed.vault, p); V.save({ v: 1, created: Date.now(), spend: parsed.spend, vault: parsed.vault }); keys = { spend, vault }; }
  else keys = (await V.create(p, spend)).keys;
  $('#i-pass').value = $('#i-text').value = '';
  show(parsed.vault ? 'home' : 'backup'); if (parsed.vault) home();
}));
$('#w-go').addEventListener('click', (e) => busy(e.target, async () => {
  const spend = await W.keyFromWIF($('#w-wif').value);
  keys = (await V.create($('#w-pass').value, spend)).keys; $('#w-wif').value = $('#w-pass').value = '';
  show('backup');
}));

// ---------- backup ----------
function download() {
  const b = V.backupFile(); if (!b) return;
  const a = document.createElement('a'); a.href = URL.createObjectURL(b);
  a.download = `dogecoin-store-wallet-${(V.saved().spend.address || '').slice(0, 8)}.json`; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}
$('#b-dl').addEventListener('click', download);
$('#x-dl').addEventListener('click', download);
$('#x-go').addEventListener('click', () => location.replace(secureUrl()));
$('#h-backup').addEventListener('click', download);
$('#b-ok').addEventListener('change', (e) => { $('#b-done').disabled = !e.target.checked; });
$('#b-done').addEventListener('click', () => afterUnlock());

// ---------- unlock / lock ----------
$('#u-go').addEventListener('click', (e) => busy(e.target, async () => { keys = await V.unlock($('#u-pass').value); $('#u-pass').value = ''; afterUnlock(); }));
$('#u-pass').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('#u-go').click(); });
$('#u-forget').addEventListener('click', () => {
  if (!confirm('Remove this wallet from this device? You can only get it back with your key file and passphrase.')) return;
  if (!confirm('Have you downloaded your key file? Without it, any DOGE in this wallet is lost.')) return;
  V.forget(); keys = null; show('setup');
});
function lock() { keys = null; start(); }
$('#h-lock').addEventListener('click', lock);
for (const ev of ['pointerdown', 'keydown']) addEventListener(ev, () => { idle = Date.now(); });
setInterval(() => { if (keys && Date.now() - idle > 10 * 60 * 1000) lock(); }, 15000);
idle = Date.now();

// ---------- home ----------
async function home() {
  if (!keys) return start();
  $('#h-addr').textContent = keys.spend.address;
  $('#v-addr').textContent = keys.vault?.address || '—';
  $('#h-bal').textContent = $('#v-bal').textContent = '…'; $('#h-prot').textContent = $('#v-ins').textContent = '';
  const max = BigInt(main.dataset.max || 0), daily = BigInt(main.dataset.daily || 0);
  $('#h-limits').textContent = [max ? `Up to ${doge(max)} per payment` : '', daily ? `${doge(daily)} per day` : ''].filter(Boolean).join(' · ')
    + (main.dataset.indexer === '1' ? '' : ' · Doginal check is in safe mode: coins under Ð 1 are kept aside.');
  try {
    const s = V.summarize((await V.coins(keys.spend.address)).coins);
    $('#h-bal').textContent = doge(s.free);
    $('#h-prot').textContent = s.prot ? `${doge(s.prot)} kept aside because ${s.ins ? 'it holds Doginals' : 'it may hold Doginals'}` : '';
    if (keys.vault) {
      const sv = V.summarize((await V.coins(keys.vault.address)).coins);
      $('#v-bal').textContent = doge(sv.total);
      $('#v-ins').textContent = sv.ins ? `${sv.ins} Doginal${sv.ins > 1 ? 's' : ''} in your vault` : 'No Doginals found yet.';
    }
  } catch (e) { msg(e.message, true); }
  loadDoginals();
}
$('#h-refresh').addEventListener('click', home);
$('#h-recv').addEventListener('click', () => {
  const box = $('#h-qr-box'); box.classList.toggle('hidden');
  try { const q = qrcode(0, 'M'); q.addData(`dogecoin:${keys.spend.address}`); q.make(); $('#h-qr').src = q.createDataURL(6, 2); } catch { /* QR optional */ }
});
for (const b of document.querySelectorAll('[data-copy]')) b.addEventListener('click', async () => {
  try { await navigator.clipboard.writeText($('#' + b.dataset.copy).textContent); msg('Copied.'); } catch { msg('Copy didn’t work: select the address instead.', true); }
});

// ---------- send ----------
$('#h-send').addEventListener('click', () => { show('send'); $('#s-to').focus(); });
$('#s-cancel').addEventListener('click', () => { show('home'); });
$('#s-review').addEventListener('click', (e) => busy(e.target, async () => {
  const to = $('#s-to').value.trim();
  if (!(await W.isAddress(to))) throw new Error('That isn’t a Dogecoin address.');
  if (to === keys.spend.address) throw new Error('That’s this wallet’s own address.');
  const koinu = W.toKoinu($('#s-amt').value);
  const p = await V.pay(keys, { to, koinu });
  const max = BigInt(p.limits.max_send_koinu || 0), daily = BigInt(p.limits.daily_koinu || 0);
  if (max && koinu > max) throw new Error(`Payments are limited to ${doge(max)} for now.`);
  if (daily && BigInt(p.sentToday) + koinu > daily) throw new Error(`Daily limit: ${doge(daily)}.`);
  pending = p;
  $('#cf-sum').innerHTML = '';
  for (const [k, v] of [['To', to], ['Amount', doge(koinu)], ['Network fee', doge(p.built.fee)], ['Total', doge(koinu + p.built.fee)]]) {
    const dt = document.createElement('dt'); dt.textContent = k; const dd = document.createElement('dd'); dd.textContent = v; $('#cf-sum').append(dt, dd);
  }
  show('confirm');
}));
$('#cf-back').addEventListener('click', () => { pending = null; show('send'); });
$('#cf-go').addEventListener('click', (e) => busy(e.target, async () => {
  if (!pending) return;
  const r = await V.send(pending.built.hex, pending.own);
  pending = null; $('#s-to').value = $('#s-amt').value = '';
  $('#d-txid').textContent = r.txid; $('#d-link').href = V.explorer(r.txid);
  show('done');
}));
$('#d-home').addEventListener('click', () => { show('home'); home(); });

// ---------- Doginals ----------
const storeOrigin = main.dataset.store || '';
const marketOpen = main.dataset.market === '1';
let dgItems = [], current = null, buying = null;
const art = (it) => (it.content_type || '').startsWith('image/')
  ? `<img src="${storeOrigin}/doginals/content/${encodeURIComponent(it.inscription || it.id)}" alt="Doginal" loading="lazy">`
  : `<span>${(it.content_type || 'file').replace(/[<>&"]/g, '')}</span>`;

function afterUnlock() {
  const m = location.hash.match(/^#buy=([\w-]{6,40})$/);
  if (m) return openBuy(m[1]);
  show('home'); home();
}

async function loadDoginals() {
  const grid = $('#dg-grid'); grid.innerHTML = ''; $('#dg-status').textContent = 'Looking…';
  dgItems = [];
  try {
    for (const [where, k] of [['Spending', keys.spend], ['Vault', keys.vault]]) {
      if (!k) continue;
      const r = await V.doginals(k.address);
      for (const d of r.doginals) dgItems.push({ ...d, where, key: k });
      if (!r.indexer) { $('#dg-status').textContent = 'Shown once the Doginals indexer is running'; return; }
    }
  } catch (e) { $('#dg-status').textContent = e.message; return; }
  $('#dg-status').textContent = dgItems.length ? `${dgItems.length}` : 'None yet: send Doginals to your vault address';
  for (const it of dgItems) {
    const b = document.createElement('button'); b.type = 'button';
    b.innerHTML = art(it) + (it.listing ? '<span class="tag">Listed</span>' : it.where === 'Spending' ? '<span class="tag">Spending</span>' : '');
    b.setAttribute('aria-label', `Doginal ${it.number ?? it.id.slice(0, 8)}`);
    b.addEventListener('click', () => openDoginal(it));
    grid.appendChild(b);
  }
}

function openDoginal(it) {
  current = it; show('doginal');
  $('#dd-art').innerHTML = art(it);
  $('#dd-where').textContent = `${it.where}${it.number != null ? ` · #${it.number}` : ''}`;
  $('#dd-id').textContent = it.id.slice(0, 16) + '…';
  $('#dd-shared').classList.toggle('hidden', !it.shared);
  $('#dd-move-box').classList.toggle('hidden', it.where !== 'Spending' || !keys.vault);
  $('#dd-sell-box').classList.toggle('hidden', !marketOpen);
  $('#dd-listed').textContent = it.listing ? 'Listed for sale.' : '';
  $('#dd-hide').classList.toggle('hidden', !it.listing);
}
$('#dd-back').addEventListener('click', () => { show('home'); home(); });

async function sendDoginal(to, btn) {
  const c = await V.coins(keys.spend.address);
  const p = await W.buildDoginalSend({ insKey: current.key, ins: current, payKey: keys.spend, payUtxos: c.coins, to });
  if (!confirm(`Send this Doginal to ${to}? Network fee ${doge(p.fee)}. This can't be undone.`)) return;
  const r = await V.send(p.hex, [keys.spend.address, keys.vault?.address].filter(Boolean));
  $('#d-txid').textContent = r.txid; $('#d-link').href = V.explorer(r.txid); show('done');
}
$('#dd-move').addEventListener('click', (e) => busy(e.target, () => sendDoginal(keys.vault.address)));
$('#dd-send').addEventListener('click', (e) => busy(e.target, async () => {
  const to = $('#dd-to').value.trim();
  if (!(await W.isAddress(to))) throw new Error('That isn’t a Dogecoin address.');
  await sendDoginal(to);
}));
$('#dd-sell').addEventListener('click', (e) => busy(e.target, async () => {
  const price = W.toKoinu($('#dd-price').value);
  const outpoint = `${current.txid}:${current.vout}`, ts = Math.floor(Date.now() / 1000);
  const script_sig = await W.signListing({ key: current.key, ins: current, price });
  const message_sig = await W.signMessage(current.key, V.action({ action: 'market.doginal.list', inscription: current.id, outpoint,
    price_koinu: Number(price), seller: current.key.address, ts }));
  const r = await V.publishListing({ inscription: current.id, outpoint, price_koinu: Number(price), seller: current.key.address, ts,
    value_koinu: Number(current.koinu), script_sig, message_sig });
  current.listing = r.id; openDoginal(current); msg(`Listed for ${doge(price)}.`);
}));
$('#dd-hide').addEventListener('click', (e) => busy(e.target, async () => {
  const ts = Math.floor(Date.now() / 1000);
  const sig = await W.signMessage(current.key, V.action({ action: 'market.doginal.hide', listing: current.listing, ts }));
  await V.hideListing(current.listing, { seller: current.key.address, ts, sig });
  current.listing = null; openDoginal(current); msg('Listing hidden.');
}));

// ---------- buying ----------
async function openBuy(id) {
  show('buy'); $('#by-sum').innerHTML = ''; $('#by-go').classList.add('hidden'); $('#by-prep').classList.add('hidden');
  try {
    const l = (await V.listing(id)).listing;
    buying = l;
    $('#by-art').innerHTML = art(l);
    if (l.status !== 'active') { msg('This Doginal isn’t for sale any more.', true); return; }
    if (l.seller === keys.spend.address || l.seller === keys.vault?.address) { msg('That’s your own listing.', true); return; }
    if (!(await W.verifyListing(l))) { msg('The seller’s signature doesn’t check out. Don’t buy this.', true); return; }
    const total = BigInt(l.price_koinu) + BigInt(l.fee_koinu || 0);
    for (const [k, v] of [['Price', doge(BigInt(l.price_koinu))], ['Marketplace fee', doge(BigInt(l.fee_koinu || 0))], ['Total (plus network fee)', doge(total)], ['Seller', l.seller]]) {
      const dt = document.createElement('dt'); dt.textContent = k; const dd = document.createElement('dd'); dd.textContent = v; $('#by-sum').append(dt, dd);
    }
    const c = await V.coins(keys.spend.address);
    const prep = V.prepFind(c.coins);
    $('#by-prep').classList.toggle('hidden', !!prep);
    $('#by-go').classList.toggle('hidden', !prep);
    if (!prep) msg('First time buying: one small setup payment to yourself (two 0.01 DOGE coins) makes sure the Doginal lands in your wallet.');
  } catch (e) { msg(e.message, true); }
}
$('#by-prep').addEventListener('click', (e) => busy(e.target, async () => {
  const c = await V.coins(keys.spend.address);
  const p = await W.buildPrep({ key: keys.spend, utxos: c.coins });
  await V.send(p.hex, [keys.spend.address, keys.vault?.address].filter(Boolean));
  V.prepAdd(p.prep);
  msg('Ready. You can buy now.'); $('#by-prep').classList.add('hidden'); $('#by-go').classList.remove('hidden');
}));
$('#by-go').addEventListener('click', (e) => busy(e.target, async () => {
  const c = await V.coins(keys.spend.address);
  let prep = V.prepFind(c.coins);
  if (!prep) {                                   // just made: not visible to the network API yet
    const id = V.prepList().slice(-1)[0];
    if (!id) throw new Error('Do the one-time setup first.');
    const [txid, vout] = id.split(':'); prep = { txid, vout: Number(vout), koinu: String(W.PREP) };
  }
  const p = await W.buildPurchase({ key: keys.spend, utxos: c.coins, listing: buying, prep, deliverTo: keys.vault?.address || keys.spend.address });
  if (!confirm(`Buy for ${doge(p.total)} plus ${doge(p.fee)} network fee?`)) return;
  const r = await V.send(p.hex, [keys.spend.address, keys.vault?.address].filter(Boolean));
  V.prepAdd([`${r.txid}:${BigInt(buying.fee_koinu || 0) > 0n ? 3 : 2}`]);
  history.replaceState(null, '', location.pathname);
  $('#d-txid').textContent = r.txid; $('#d-link').href = V.explorer(r.txid); show('done');
}));
$('#by-back').addEventListener('click', () => { history.replaceState(null, '', location.pathname); show('home'); home(); });

start();
