// ÐWallet app (wallet.dogecoin.store/wallet/). Keys stay in memory only while unlocked.
import * as W from './core.js';
import * as V from './vault.js';

const $ = (s) => document.querySelector(s);
const main = $('#main');
const views = ['insecure', 'closed', 'setup', 'backup', 'unlock', 'home', 'send', 'confirm', 'done'];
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
$('#b-done').addEventListener('click', () => { show('home'); home(); });

// ---------- unlock / lock ----------
$('#u-go').addEventListener('click', (e) => busy(e.target, async () => { keys = await V.unlock($('#u-pass').value); $('#u-pass').value = ''; show('home'); home(); }));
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

start();
