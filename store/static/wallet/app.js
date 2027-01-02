// ÐWallet app (wallet.dogecoin.store/wallet/). Keys stay in memory only while unlocked.
import * as W from './core.js';
import * as V from './vault.js';
import * as A from './asset.js';
import * as T from './tokens.js';
import * as S from './site.js';
import * as N from './names.js';
import * as O from './orders.js';
import * as WO from './world.js';

const $ = (s) => document.querySelector(s);
const main = $('#main');
const views = ['insecure', 'closed', 'setup', 'backup', 'unlock', 'home', 'send', 'confirm', 'done', 'doginal', 'buy', 'bids', 'trade', 'inscribe', 'drop', 'history', 'sign', 'sites', 'recover', 'move', 'tnew', 'tinvite', 'treasury', 'token', 'site', 'names', 'name', 'order', 'world'];
let keys = null, idle = 0, pending = null, adding = false;

// The warning before an inscription is one card. It moves to whichever screen is about to make one, and is ticked there again.
const NOTICE_AT = { inscribe: '#in-notice-at', site: '#st-notice-at', names: '#nm-notice-at', name: '#nm-one-notice-at' };
function show(v) {
  const at = NOTICE_AT[v] && $(NOTICE_AT[v]);
  if (at) { at.append($('#in-notice')); askAgain(); }
  for (const x of views) $('#v-' + x)?.classList.toggle('hidden', x !== v);
  msg(''); window.scrollTo(0, 0);
}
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
  if (!v) { adding = false; return showSetup(); }
  const list = V.accounts(), acct = V.account();
  $('#u-acct').textContent = '';
  for (const a of list) { const o = document.createElement('option'); o.value = a.id; o.textContent = a.name; $('#u-acct').appendChild(o); }
  $('#u-acct').value = acct.id;
  $('#u-acct-f').classList.toggle('hidden', list.length < 2);
  $('#u-addr').textContent = `Address ${v.spend.address}`;
  $('#u-pk').classList.toggle('hidden', !acct.passkey);
  show('unlock'); $('#u-pass').focus();
}
function showSetup() {
  $('#c-adding').classList.toggle('hidden', !adding);
  show('setup');
}
$('#u-acct').addEventListener('change', (e) => { V.useAccount(e.target.value); start(); });
$('#u-add').addEventListener('click', () => { adding = true; $('#c-name').value = ''; showSetup(); });
$('#c-cancel').addEventListener('click', () => { adding = false; start(); });
$('#u-pk').addEventListener('click', (e) => busy(e.target, async () => { keys = await V.unlockWithPasskey(); afterUnlock(); }));
const addOpts = () => (adding ? { asNew: true, name: $('#c-name').value.trim() } : {});

// ---------- create / import ----------
$('#c-go').addEventListener('click', (e) => busy(e.target, async () => {
  const p = $('#c-pass').value;
  if (p.length < 10) throw new Error('Use a passphrase of at least 10 characters.');
  if (p !== $('#c-pass2').value) throw new Error('The passphrases don’t match.');
  keys = (await V.create(p, null, addOpts())).keys; $('#c-pass').value = $('#c-pass2').value = ''; adding = false;
  show('backup');
}));
$('#i-file').addEventListener('change', async (e) => { const f = e.target.files[0]; if (f) $('#i-text').value = await f.text(); });
$('#i-go').addEventListener('click', (e) => busy(e.target, async () => {
  const parsed = V.parseKeyFile($('#i-text').value), p = $('#i-pass').value;
  const spend = await W.decryptKey(parsed.spend, p);
  const dup = V.accounts().find((a) => a.address === spend.address);
  if (dup && adding) throw new Error(`That wallet is already here as “${dup.name}”.`);
  if (parsed.vault) { const vault = await W.decryptKey(parsed.vault, p); V.save({ v: 1, created: Date.now(), spend: parsed.spend, vault: parsed.vault }, addOpts()); keys = { spend, vault }; }
  else keys = (await V.create(p, spend, addOpts())).keys;
  adding = false;
  $('#i-pass').value = $('#i-text').value = '';
  show(parsed.vault ? 'home' : 'backup'); if (parsed.vault) home();
}));
$('#w-go').addEventListener('click', (e) => busy(e.target, async () => {
  const spend = await W.keyFromWIF($('#w-wif').value);
  keys = (await V.create($('#w-pass').value, spend, addOpts())).keys; $('#w-wif').value = $('#w-pass').value = ''; adding = false;
  show('backup');
}));

// ---------- backup ----------
function download() {
  const b = V.backupFile(); if (!b) return;
  const a = document.createElement('a'); a.href = URL.createObjectURL(b);
  a.download = `dogecoin-store-wallet-${(V.saved().spend.address || '').slice(0, 8)}.json`; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  V.updateAccount((x) => { x.backedUp = Date.now(); });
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
  if (!confirm(`Remove “${V.account().name}” from this device? You can only get it back with its key file and passphrase.`)) return;
  if (!confirm('Have you downloaded your key file? Without it, any DOGE in this wallet is lost.')) return;
  V.forget(); keys = null; start();
});
function lock() { keys = null; start(); }
$('#h-lock').addEventListener('click', lock);
for (const ev of ['pointerdown', 'keydown']) addEventListener(ev, () => { idle = Date.now(); });
setInterval(() => { if (keys && Date.now() - idle > 10 * 60 * 1000) lock(); }, 15000);
// Phones: lock when ÐWallet has been in the background for a minute (another app, or the screen turned off).
let hiddenAt = 0;
document.addEventListener('visibilitychange', () => {
  if (document.hidden) hiddenAt = Date.now();
  else if (keys && hiddenAt && Date.now() - hiddenAt > 60 * 1000) lock();
});
idle = Date.now();

// ---------- home ----------
async function home() {
  if (!keys) return start();
  $('#h-addr').textContent = keys.spend.address;
  homeExtras();
  listTrades();
  loadActivity(5).catch(() => {});
  listDrops().catch(() => {});
  $('#h-ins-pending').classList.toggle('hidden', !V.notes().inscribing);
  $('#v-addr').textContent = keys.vault?.address || '—';
  $('#h-bal').textContent = $('#v-bal').textContent = '…'; $('#h-status').textContent = ''; $('#h-prot').textContent = $('#v-ins').textContent = '';
  const max = BigInt(main.dataset.max || 0), daily = BigInt(main.dataset.daily || 0);
  $('#h-limits').textContent = [max ? `Up to ${doge(max)} per payment` : '', daily ? `${doge(daily)} per day` : ''].filter(Boolean).join(' · ');
  try {
    const s = V.summarize((await V.coins(keys.spend.address)).coins);
    $('#h-bal').textContent = doge(s.free);
    showFiat('#h-fiat', s.total);
    $('#h-prot').textContent = s.prot ? `${doge(s.prot)} kept aside because it ${s.ins && s.dunes ? 'holds Doginals and Dunes' : s.ins ? 'holds Doginals' : s.dunes ? 'holds Dunes' : 'may hold Doginals or tokens'}` : '';
    if (keys.vault) {
      const sv = V.summarize((await V.coins(keys.vault.address)).coins);
      $('#v-bal').textContent = doge(sv.total);
      $('#v-ins').textContent = sv.ins ? `${sv.ins} Doginal${sv.ins > 1 ? 's' : ''} in your vault` : 'No Doginals found yet.';
    }
  } catch (e) { msg(e.message, true); }
  S.refresh().catch(() => {});
  O.refresh().catch((e) => { $('#h-orders-note').textContent = e.message; });
  N.refresh().then(() => N.step()).catch(() => {});
  T.refresh().catch(() => {});                                                // after the coins: that's when a disagreement would show
  WO.refresh().catch(() => {});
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
async function checkAddress(to) {
  if (!(await W.isAddress(to))) throw new Error('That isn’t a Dogecoin address.');
  const look = V.lookalike(to);
  return { bad: !!look, text: look ? `Careful: this address looks like your contact “${look.name}” but it is NOT the same. Scammers send tiny amounts from look-alike addresses hoping you copy the wrong one.`
    : !V.contacts().some((c) => c.address === to) && !V.sentBefore(to) ? 'You haven’t sent to this address before. Check every character.' : '' };
}
$('#h-send').addEventListener('click', () => { show('send'); $('#s-to').focus(); });
$('#s-cancel').addEventListener('click', () => { show('home'); });
$('#s-review').addEventListener('click', (e) => busy(e.target, async () => {
  const link = V.parsePayUri($('#s-to').value); if (link) { $('#s-to').value = link.address; if (link.amount && !$('#s-amt').value) $('#s-amt').value = link.amount; }
  const name = await N.resolve($('#s-to').value), to = name ? name.address : await payee($('#s-to').value.trim());
  if (to === keys.spend.address) throw new Error('That’s this wallet’s own address.');
  const koinu = W.toKoinu($('#s-amt').value);
  const p = await V.pay(keys, { to, koinu, feePerKb: BigInt($('#s-fee').value) });
  const max = BigInt(p.limits.max_send_koinu || 0), daily = BigInt(p.limits.daily_koinu || 0);
  if (max && koinu > max) throw new Error(`Payments are limited to ${doge(max)} for now.`);
  if (daily && BigInt(p.sentToday) + koinu > daily) throw new Error(`Daily limit: ${doge(daily)}.`);
  pending = p; p.to = to; p.name = name?.name || null;
  $('#cf-sum').innerHTML = '';
  const who = V.contacts().find((c) => c.address === to), warn = name ? { text: name.warn, bad: name.bad } : await checkAddress(to);
  $('#cf-warn').textContent = warn.text; $('#cf-warn').classList.toggle('hidden', !warn.text); $('#cf-warn').classList.toggle('bad', warn.bad);
  for (const [k, v] of [['To', name ? `${name.name} (${to})` : who ? `${who.name} (${to})` : to], ['Amount', doge(koinu) + fiatText(koinu, ' ≈ ')], ['Network fee', doge(p.built.fee) + fiatText(p.built.fee, ' ≈ ')], ['Total', doge(koinu + p.built.fee) + fiatText(koinu + p.built.fee, ' ≈ ')]]) {
    const dt = document.createElement('dt'); dt.textContent = k; const dd = document.createElement('dd'); dd.textContent = v; $('#cf-sum').append(dt, dd);
  }
  show('confirm');
}));
$('#cf-back').addEventListener('click', () => { pending = null; show('send'); });
$('#cf-go').addEventListener('click', (e) => busy(e.target, async () => {
  if (!pending) return;
  const r = await V.send(pending.built.hex, pending.own, 'Sent DOGE');
  const { to, name } = pending;
  V.markSent(to); if (name) N.paid(name, to);
  pending = null; $('#s-to').value = $('#s-amt').value = '';
  if (!name && !V.contacts().some((c) => c.address === to)) { const name = prompt('Save this address as a contact? Type a name, or leave empty.'); if (name && name.trim()) V.saveContact(name.trim(), to); }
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
  const st = location.hash.match(/^#studio=([\w-]{6,40})\.([\w-]{10,60})$/);
  if (st) return openStudio(st[1], st[2]);
  const t = location.hash.match(/^#trade=(new|[\w-]{6,40})$/);
  if (t) return openTrade(t[1] === 'new' ? null : t[1]);
  const j = location.hash.match(/^#join=([\w-]{10,30})$/);
  if (j) return openInvite(j[1]).catch((e) => { msg(e.message, true); show('home'); home(); });
  show('home'); home();
  openPayLink();
}

async function loadDoginals() {
  const grid = $('#dg-grid'); grid.innerHTML = ''; $('#dg-status').textContent = 'Looking…';
  dgItems = [];
  try {
    for (const [where, k] of [['Spending', keys.spend], ['Vault', keys.vault]]) {
      if (!k) continue;
      const r = await V.doginals(k.address);
      for (const d of r.doginals) dgItems.push({ ...d, where, key: k });
      if (!r.indexer) { $('#dg-status').textContent = 'Shown once the indexer is back online'; return; }
    }
  } catch (e) { $('#dg-status').textContent = e.message; return; }
  $('#dg-status').textContent = dgItems.length ? `${dgItems.length}` : 'None yet: send Doginals to your vault address';
  for (const it of dgItems) {
    const b = document.createElement('button'); b.type = 'button';
    b.innerHTML = art(it) + (it.listing ? '<span class="tag">Listed</span>' : it.where === 'Spending' ? '<span class="tag">Spending</span>' : '');
    b.setAttribute('aria-label', `Doginal ${it.number ?? it.id.slice(0, 8)}${it.transfer ? `, moves ${amountOf(it)}` : ''}`);
    if (it.transfer) { const t = document.createElement('span'); t.className = 'tag top'; t.textContent = amountOf(it); b.append(t); }
    b.addEventListener('click', () => openDoginal(it));
    grid.appendChild(b);
  }
}

const amountOf = (it) => `${it.transfer.amount} ${it.transfer.ticker}`;
const carries = (it) => [N.nameOf(it.id) ? `This is the name ${N.nameOf(it.id)}. Whoever has it owns the name, and what it points at is forgotten when it goes to someone else.` : '', it.transfer ? `Sending this moves ${amountOf(it)}.` : '', it.dunes?.length ? `This coin also holds Dunes (${it.dunes.join(', ')}). They go with it.` : ''].filter(Boolean).join(' ');
function openDoginal(it) {
  current = it; show('doginal');
  $('#dd-art').innerHTML = art(it);
  $('#dd-where').textContent = `${it.where}${it.number != null ? ` · #${it.number}` : ''}`;
  $('#dd-id').textContent = it.id.slice(0, 16) + '…';
  $('#dd-shared').classList.toggle('hidden', !it.shared);
  $('#dd-carries').textContent = carries(it) + (it.transfer ? ' That includes selling it.' : ''); $('#dd-carries').classList.toggle('hidden', !carries(it));
  $('#dd-move-box').classList.toggle('hidden', it.where !== 'Spending' || !keys.vault);
  $('#dd-sell-box').classList.toggle('hidden', !marketOpen);
  $('#dd-listed').textContent = it.listing ? 'Listed for sale.' : '';
  $('#dd-hide').classList.toggle('hidden', !it.listing);
  $('#dd-bids').classList.add('hidden');
  if (it.listing) V.listing(it.listing).then((r) => {
    const l = r.listing; if (current !== it) return;
    it.listingKind = l.kind;
    if (l.kind === 'english') {
      $('#dd-listed').textContent = `Auction: ${l.bids} bid${l.bids === 1 ? '' : 's'}${l.top_bid_koinu ? `, top ${doge(BigInt(l.top_bid_koinu))}` : ''}. ${l.ended ? 'Bidding has ended.' : `Ends ${new Date(l.ends_at * 1000).toLocaleString()}.`}`;
      $('#dd-bids').classList.remove('hidden');
    } else if (l.kind === 'dutch') {
      $('#dd-listed').textContent = `Falling price: now ${doge(BigInt(l.price_koinu))}${l.next ? `, ${doge(BigInt(l.next.price_koinu))} at ${new Date(l.next.at * 1000).toLocaleTimeString()}` : ' (lowest)'}.`;
    }
  }).catch(() => {});
  const world = $('#dd-world');
  world.classList.toggle('hidden', !storeOrigin); if (storeOrigin) world.href = storeOrigin + '/dogeworld/';
}
$('#dd-back').addEventListener('click', () => { show('home'); home(); });

async function sendDoginal(to, btn) {
  const c = await V.coins(keys.spend.address);
  const p = await W.buildDoginalSend({ insKey: current.key, ins: current, payKey: keys.spend, payUtxos: c.coins, to });
  if (!confirm(`${carries(current) ? `${carries(current)}\n\n` : ''}Send this Doginal to ${to}? Network fee ${doge(p.fee)}. This can't be undone.`)) return;
  const r = await V.send(p.hex, [keys.spend.address, keys.vault?.address].filter(Boolean), to === keys.vault?.address ? 'Moved a Doginal to the vault' : current.transfer ? `Sent ${amountOf(current)}` : 'Sent a Doginal', { dunes: !!current.dunes?.length });
  $('#d-txid').textContent = r.txid; $('#d-link').href = V.explorer(r.txid); show('done');
}
$('#dd-move').addEventListener('click', (e) => busy(e.target, () => sendDoginal(keys.vault.address)));
$('#dd-send').addEventListener('click', (e) => busy(e.target, async () => {
  const to = $('#dd-to').value.trim();
  if (!(await W.isAddress(to))) throw new Error('That isn’t a Dogecoin address.');
  await sendDoginal(to);
}));
const sellKind = () => document.querySelector('input[name=dd-kind]:checked').value;
for (const r of document.querySelectorAll('input[name=dd-kind]')) r.addEventListener('change', () => {
  const k = sellKind();
  $('#dd-price-l').textContent = { fixed: 'Price (DOGE): you receive exactly this', dutch: 'Starting price (DOGE)', english: 'Lowest bid you’ll take (DOGE)' }[k];
  $('#dd-floor-f').classList.toggle('hidden', k !== 'dutch');
  $('#dd-steps-f').classList.toggle('hidden', k !== 'dutch');
  $('#dd-hours-f').classList.toggle('hidden', k === 'fixed');
  $('#dd-hours-l').textContent = k === 'dutch' ? 'Falls over (hours)' : 'Bidding ends in (hours)';
  $('#dd-sell').textContent = k === 'english' ? 'Start the auction' : 'List for sale';
});
$('#dd-sell').addEventListener('click', (e) => busy(e.target, async () => {
  const kind = sellKind();
  if (kind !== 'fixed') return listAuction(kind);
  const price = W.toKoinu($('#dd-price').value);
  const outpoint = `${current.txid}:${current.vout}`, ts = Math.floor(Date.now() / 1000);
  const script_sig = await W.signListing({ key: current.key, ins: current, price });
  const message_sig = await W.signMessage(current.key, V.action({ action: 'market.doginal.list', inscription: current.id, outpoint,
    price_koinu: Number(price), seller: current.key.address, ts }));
  const r = await V.publishListing({ inscription: current.id, outpoint, price_koinu: Number(price), seller: current.key.address, ts,
    value_koinu: Number(current.koinu), script_sig, message_sig });
  current.listing = r.id; openDoginal(current); msg(`Listed for ${doge(price)}.`);
}));
async function listAuction(kind) {
  const price = W.toKoinu($('#dd-price').value), hours = Number($('#dd-hours').value);
  if (!(hours > 0 && hours <= 336)) throw new Error('Pick up to 336 hours (14 days).');
  const outpoint = `${current.txid}:${current.vout}`, ts = Math.floor(Date.now() / 1000);
  const body = { kind, inscription: current.id, outpoint, price_koinu: Number(price), seller: current.key.address, ts, value_koinu: Number(current.koinu) };
  const msgObj = { action: 'market.doginal.list', inscription: current.id, outpoint, price_koinu: Number(price), seller: current.key.address, ts, kind };
  let say;
  if (kind === 'dutch') {
    const floor = W.toKoinu($('#dd-floor').value), count = Math.round(Number($('#dd-steps').value));
    body.steps = await W.signSteps({ key: current.key, ins: current, start: price, floor, hours, count });
    msgObj.steps = body.steps.map((s) => [s.price_koinu, s.starts_at]);
    say = `Listed: from ${doge(price)} down to ${doge(floor)} over ${hours} h.`;
  } else {
    if (hours < 0.17) throw new Error('Bidding runs at least 10 minutes.');
    body.ends_at = ts + Math.round(hours * 3600); msgObj.ends_at = body.ends_at;
    say = `Auction started. Bids of ${doge(price)} or more; it ends in ${hours} h (late bids add 5 minutes).`;
  }
  body.message_sig = await W.signMessage(current.key, W.actionMessage(msgObj));
  const r = await V.publishListing(body);
  current.listing = r.id; current.listingKind = kind; openDoginal(current); msg(say);
}
$('#dd-hide').addEventListener('click', (e) => busy(e.target, async () => {
  const ts = Math.floor(Date.now() / 1000);
  const sig = await W.signMessage(current.key, V.action({ action: 'market.doginal.hide', listing: current.listing, ts }));
  await V.hideListing(current.listing, { seller: current.key.address, ts, sig });
  current.listing = null; openDoginal(current); msg('Listing hidden. Someone may have saved your signed price. To cancel it for certain, send the Doginal to yourself.');
}));

// ---------- buying ----------
async function openBuy(id) {
  show('buy'); $('#by-sum').innerHTML = ''; $('#by-go').classList.add('hidden'); $('#by-prep').classList.add('hidden');
  $('#by-bid-f').classList.add('hidden'); $('#by-withdraw').classList.add('hidden'); $('#by-go').textContent = 'Buy now';
  try {
    const l = (await V.listing(id)).listing;
    buying = l;
    $('#by-art').innerHTML = art(l);
    if (l.status !== 'active') { msg('This Doginal isn’t for sale any more.', true); return; }
    if (l.seller === keys.spend.address || l.seller === keys.vault?.address) { msg('That’s your own listing.', true); return; }
    const rows = [];
    if (l.kind === 'english') {
      const mine = V.notes().bids[l.id];
      $('#by-withdraw').classList.toggle('hidden', !mine);
      if (l.ended) { msg('Bidding has ended. The seller picks a bid.', !mine); }
      rows.push(['Lowest bid', doge(BigInt(l.reserve_koinu))], ['Top bid', l.top_bid_koinu ? doge(BigInt(l.top_bid_koinu)) : 'None yet'],
        ['Bids', String(l.bids)], ['Ends', new Date(l.ends_at * 1000).toLocaleString()], ['Seller', l.seller]);
      for (const [k, v] of rows) { const dt = document.createElement('dt'); dt.textContent = k; const dd = document.createElement('dd'); dd.textContent = v; $('#by-sum').append(dt, dd); }
      if (l.ended) return;
      $('#by-bid-f').classList.remove('hidden'); $('#by-bid').value = W.fromKoinu(l.min_bid_koinu);
      $('#by-go').textContent = 'Place bid';
      $('#by-note').textContent = 'Your bid is a signed purchase the seller can complete until it ends. Keep the DOGE in your wallet: if you spend it, the bid fails. Marketplace fee is added on top.';
    } else {
      if (!(await W.verifyListing(l))) { msg('The seller’s signature doesn’t check out. Don’t buy this.', true); return; }
      if (l.kind === 'dutch') {
        rows.push(['Falling price', l.next ? `${doge(BigInt(l.next.price_koinu))} at ${new Date(l.next.at * 1000).toLocaleTimeString()}` : 'At its lowest']);
      }
    }
    if (l.kind === 'english') { /* summary already shown */ } else {
    const total = BigInt(l.price_koinu) + BigInt(l.fee_koinu || 0);
    for (const [k, v] of [['Price now', doge(BigInt(l.price_koinu))], ...rows, ['Marketplace fee', doge(BigInt(l.fee_koinu || 0))], ['Total (plus network fee)', doge(total)], ['Seller', l.seller]]) {
      const dt = document.createElement('dt'); dt.textContent = k; const dd = document.createElement('dd'); dd.textContent = v; $('#by-sum').append(dt, dd);
    }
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
  await V.send(p.hex, [keys.spend.address, keys.vault?.address].filter(Boolean), 'Got ready to buy');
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
  if (buying.kind === 'english') {
    const amount = W.toKoinu($('#by-bid').value);
    if (amount < BigInt(buying.min_bid_koinu)) throw new Error(`Bid at least ${doge(BigInt(buying.min_bid_koinu))}.`);
    const b = await W.buildPurchase({ key: keys.spend, utxos: c.coins, listing: buying, prep, deliverTo: keys.vault?.address || keys.spend.address, amount, bid: true });
    if (!confirm(`Bid ${doge(amount)}? If you win, ${doge(b.total)} plus ${doge(b.fee)} network fee leaves your wallet.`)) return;
    const r = await V.placeBid(buying.id, b.hex);
    V.note((n) => { n.bids[buying.id] = r.bid; });
    await openBuy(buying.id); msg(`Bid placed: ${doge(amount)}. The seller can accept it until the auction ends.`); return;
  }
  if (buying.kind === 'dutch') buying = (await V.listing(buying.id)).listing;   // the price may have dropped since
  const p = await W.buildPurchase({ key: keys.spend, utxos: c.coins, listing: buying, prep, deliverTo: keys.vault?.address || keys.spend.address });
  if (!confirm(`Buy for ${doge(p.total)} plus ${doge(p.fee)} network fee?`)) return;
  const r = await V.send(p.hex, [keys.spend.address, keys.vault?.address].filter(Boolean), 'Bought a Doginal');
  V.prepAdd([`${r.txid}:${BigInt(buying.fee_koinu || 0) > 0n ? 3 : 2}`]);
  history.replaceState(null, '', location.pathname);
  $('#d-txid').textContent = r.txid; $('#d-link').href = V.explorer(r.txid); show('done');
}));
$('#by-withdraw').addEventListener('click', (e) => busy(e.target, async () => {
  const bid = V.notes().bids[buying.id]; if (!bid) return;
  const ts = Math.floor(Date.now() / 1000);
  const sig = await W.signMessage(keys.spend, W.actionMessage({ action: 'market.bid.withdraw', bid: Number(bid), ts }));
  await V.withdrawBid(bid, { bidder: keys.spend.address, ts, sig });
  V.note((n) => { delete n.bids[buying.id]; });
  msg('Bid withdrawn. To be completely sure it can’t be used, spend those coins (for example, send DOGE to yourself).'); openBuy(buying.id);
}));
$('#by-back').addEventListener('click', () => { history.replaceState(null, '', location.pathname); show('home'); home(); });

// ---------- bids on my auction ----------
let bidsFor = null;
$('#dd-bids').addEventListener('click', (e) => busy(e.target, () => openBids(current)));
async function openBids(it) {
  bidsFor = it; show('bids'); $('#bd-list').innerHTML = '';
  const l = (await V.listing(it.listing)).listing;
  const ts = Math.floor(Date.now() / 1000);
  const sig = await W.signMessage(it.key, W.actionMessage({ action: 'market.auction.bids', listing: l.id, ts }));
  const { bids } = await V.sellerBids(l.id, { seller: it.key.address, ts, sig });
  $('#bd-info').textContent = `${bids.length ? `${bids.length} live bid${bids.length === 1 ? '' : 's'}` : 'No bids yet'}. ${l.ended ? 'Bidding has ended.' : `Bidding ends ${new Date(l.ends_at * 1000).toLocaleString()}.`}`;
  for (const b of bids) {
    const li = document.createElement('li');
    const t = document.createElement('div'); t.innerHTML = `<b></b><br><code></code>`;
    t.querySelector('b').textContent = doge(BigInt(b.amount_koinu)); t.querySelector('code').textContent = b.bidder;
    const go = document.createElement('button'); go.type = 'button'; go.className = 'btn sm'; go.textContent = 'Accept';
    go.addEventListener('click', (ev) => busy(ev.target, async () => {
      if (!confirm(`Sell for ${doge(BigInt(b.amount_koinu))}? This completes the sale now and can't be undone.`)) return;
      const a = await W.acceptBid({ key: it.key, bidHex: b.tx_hex, outpoint: l.outpoint, amount: b.amount_koinu });
      const r = await V.send(a.hex, [keys.spend.address, keys.vault?.address].filter(Boolean), 'Sold at auction');
      $('#d-txid').textContent = r.txid; $('#d-link').href = V.explorer(r.txid); show('done');
    }));
    li.append(t, go); $('#bd-list').appendChild(li);
  }
}
$('#bd-back').addEventListener('click', () => openDoginal(bidsFor));

// ---------- trade rooms ----------
// Each wallet rebuilds the swap from the two offers and checks it before signing; the store only passes messages.
let room = null, picked = new Set(), roomTimer = null;
const myAddrs = () => [keys.spend.address, keys.vault?.address].filter(Boolean);
const signAct = (obj) => W.signAction(keys.spend, obj);
$('#dd-trade').addEventListener('click', () => { picked = new Set([current.id]); openTrade(null); });

function listTrades() {
  const list = V.notes().trades.slice(-10).reverse();
  $('#h-trades').classList.toggle('hidden', !list.length);
  const ul = $('#h-trade-list'); ul.innerHTML = '';
  for (const t of list) {
    const li = document.createElement('li'); const c = document.createElement('code'); c.textContent = t.with;
    const b = document.createElement('button'); b.type = 'button'; b.className = 'btn sm ghost'; b.textContent = 'Open';
    b.addEventListener('click', () => openTrade(t.id)); li.append(c, b); ul.appendChild(li);
  }
}

async function openTrade(id) {
  show('trade'); clearInterval(roomTimer); room = null;
  $('#tr-new').classList.toggle('hidden', !!id); $('#tr-room').classList.toggle('hidden', !id);
  if (!id) { history.replaceState(null, '', '#trade=new'); return; }
  history.replaceState(null, '', '#trade=' + id);
  if (!dgItems.length) await loadDoginals().catch(() => {});
  await refreshRoom(id);
  roomTimer = setInterval(() => { if (!$('#v-trade').classList.contains('hidden')) refreshRoom(id).catch(() => {}); else clearInterval(roomTimer); }, 5000);
}
$('#tr-open').addEventListener('click', (e) => busy(e.target, async () => {
  const b = $('#tr-with').value.trim();
  if (!(await W.isAddress(b)) || myAddrs().includes(b)) throw new Error('Enter the other person’s Dogecoin address.');
  const { ts, sig } = await signAct({ action: 'trade.open', with: b });
  const r = await V.tradeNew({ a: keys.spend.address, b, ts, sig });
  V.note((n) => { n.trades = [...n.trades.filter((t) => t.id !== r.id), { id: r.id, with: b }].slice(-30); });
  await openTrade(r.id);
  msg('Room open. Send them the link, then pick what you give.');
}));

const sideOf = (r) => (r.a === keys.spend.address ? 'a' : r.b === keys.spend.address ? 'b' : null);
function dgTiles(host, list, pickable) {
  host.innerHTML = '';
  for (const it of list) {
    const b = document.createElement('button'); b.type = 'button'; b.innerHTML = art(it);
    b.setAttribute('aria-label', `Doginal ${it.id.slice(0, 8)}`);
    if (pickable) {
      b.classList.toggle('picked', picked.has(it.id)); b.setAttribute('aria-pressed', String(picked.has(it.id)));
      b.addEventListener('click', () => { picked.has(it.id) ? picked.delete(it.id) : picked.add(it.id); dgTiles(host, list, true); });
    }
    host.appendChild(b);
  }
}

async function refreshRoom(id) {
  const r = (await V.tradeGet(id)).room; room = r;
  const me = sideOf(r);
  if (!me) { msg('This trade room is for two other addresses.', true); $('#tr-room').classList.add('hidden'); return; }
  const them = me === 'a' ? 'b' : 'a';
  V.note((n) => { if (!n.trades.some((t) => t.id === id)) n.trades = [...n.trades, { id, with: r[them] }].slice(-30); });
  $('#tr-link').textContent = location.origin + location.pathname + '#trade=' + id;
  const mine = r[me + '_offer'], theirs = r[them + '_offer'];
  // The store's copy of my offer must be exactly what I signed on this device.
  const saved = V.notes().offers[id];
  const mineOk = !mine || (saved && W.canon(saved) === W.canon(mine));
  dgTiles($('#tr-their-dg'), theirs?.doginals || [], false);
  $('#tr-their-doge').textContent = theirs ? (theirs.doge_koinu ? `+ ${doge(BigInt(theirs.doge_koinu))}` : (theirs.doginals.length ? '' : 'Nothing yet')) : 'No offer yet';
  dgTiles($('#tr-my-dg'), mine?.doginals || [], false);
  $('#tr-my-doge').textContent = mine ? (mine.doge_koinu ? `+ ${doge(BigInt(mine.doge_koinu))}` : '') : 'No offer yet';
  const done = r.status !== 'open';
  $('#tr-edit').classList.toggle('hidden', done || !!r[me + '_locked']);
  if (!$('#tr-edit').classList.contains('hidden') && !$('#tr-pick').dataset.room) {
    $('#tr-pick').dataset.room = id;
    if (mine) picked = new Set(mine.doginals.map((d) => d.id));
    dgTiles($('#tr-pick'), dgItems.filter((d) => !d.listing), true);
    $('#tr-doge').value = mine?.doge_koinu ? W.fromKoinu(mine.doge_koinu) : '';
  }
  const both = r.a_locked && r.b_locked;
  $('#tr-agree').classList.toggle('hidden', done || both || !!r[me + '_locked'] || !mine || !theirs);
  $('#tr-sign').classList.toggle('hidden', done || !both || iSigned(r, me));
  $('#tr-close').classList.toggle('hidden', done);
  $('#tr-status').textContent = !mineOk ? 'Your offer on the store doesn’t match what you signed here. Don’t agree; save your offer again.'
    : r.status === 'done' ? `Done. Transaction ${r.txid}` : r.status === 'closed' ? 'This room was closed.'
    : both ? (r.tx_hex ? (iSigned(r, me) ? 'Waiting for them to sign and send.' : 'They signed. Check and sign to complete.') : 'Both agreed. Either of you can sign first.')
    : r[me + '_locked'] ? 'You agreed. Waiting for them.' : r[them + '_locked'] ? 'They agreed. Look it over, then agree.' : 'Set your offer, then agree.';
  if (!mineOk) $('#tr-agree').classList.add('hidden');
}
function iSigned(r, me) {
  if (!r.tx_hex || !r[me + '_offer']) return false;
  const t = W.parseTx(r.tx_hex), o = r[me + '_offer'];
  const coins = new Set([...o.doginals, ...o.funding].map((c) => `${c.txid}:${c.vout}`));
  return t.vin.some((v) => coins.has(`${v.txid}:${v.vout}`) && v.script.length);
}

$('#tr-offer').addEventListener('click', (e) => busy(e.target, async () => {
  const give = dgItems.filter((d) => picked.has(d.id) && !d.listing);
  const dogeK = $('#tr-doge').value.trim() ? W.toKoinu($('#tr-doge').value) : 0n;
  if (dogeK && dogeK < W.DUST) throw new Error('Give at least 0.01 DOGE, or leave it empty.');
  const c = await V.coins(keys.spend.address);
  const avoid = new Set(give.map((d) => `${d.txid}:${d.vout}`));
  const coins = c.coins.filter((u) => W.spendable(u) && !avoid.has(`${u.txid}:${u.vout}`)).sort((x, y) => (BigInt(y.koinu) > BigInt(x.koinu) ? 1 : -1));
  const need = dogeK + 15n * W.KOINU / 100n;                                // what I give plus room for my half of the network fee
  const funding = []; let have = 0n;
  for (const u of coins) { if (have >= need || funding.length >= 20) break; funding.push({ txid: u.txid, vout: u.vout, koinu: Number(u.koinu), address: keys.spend.address }); have += BigInt(u.koinu); }
  if (have < need) throw new Error(`You need about ${doge(need)} of spendable DOGE for this offer.`);
  const offer = { doginals: give.map((d) => ({ id: d.id, txid: d.txid, vout: d.vout, koinu: Number(d.koinu), address: d.key.address, content_type: d.content_type || '' })),
    funding, doge_koinu: Number(dogeK), vault: keys.vault?.address || keys.spend.address, change: keys.spend.address };
  const { ts, sig } = await signAct({ action: 'trade.offer', room: room.id, offer: await W.offerHash(offer) });
  V.note((n) => { n.offers[room.id] = offer; });
  await V.tradeDo(room.id, 'offer', { address: keys.spend.address, offer, ts, sig });
  $('#tr-pick').dataset.room = ''; await refreshRoom(room.id); msg('Offer saved.');
}));

$('#tr-agree').addEventListener('click', (e) => busy(e.target, async () => {
  const r = room, me = sideOf(r), them = me === 'a' ? 'b' : 'a';
  const ah = await W.offerHash(r.a_offer), bh = await W.offerHash(r.b_offer);
  if (ah !== r.a_hash || bh !== r.b_hash) throw new Error('The offers don’t match their fingerprints. Refresh and look again.');
  W.checkTheirOffer(r[them + '_offer'], myAddrs());
  await W.buildTrade(r.a_offer, r.b_offer);                          // throws if either side can't cover it
  const t = r[them + '_offer'];
  const what = [`${t.doginals.length} Doginal${t.doginals.length === 1 ? '' : 's'}`, t.doge_koinu ? doge(BigInt(t.doge_koinu)) : ''].filter(Boolean).join(' + ');
  if (!confirm(`Agree? You receive ${what}.`)) return;
  const { ts, sig } = await signAct({ action: 'trade.agree', room: r.id, a: ah, b: bh });
  await V.tradeDo(r.id, 'agree', { address: keys.spend.address, a_hash: ah, b_hash: bh, ts, sig });
  await refreshRoom(r.id);
}));

$('#tr-sign').addEventListener('click', (e) => busy(e.target, async () => {
  const r = (await V.tradeGet(room.id)).room; room = r;
  const me = sideOf(r), keyList = [keys.spend, keys.vault].filter(Boolean);
  const mine = r[me + '_offer'], saved = V.notes().offers[r.id];
  if (!saved || W.canon(saved) !== W.canon(mine)) throw new Error('Your offer changed on the store. Don’t sign.');
  W.checkTheirOffer(r[me === 'a' ? 'b_offer' : 'a_offer'], myAddrs());
  const tx = await W.buildTrade(r.a_offer, r.b_offer);               // my own copy of what we agreed
  if (r.tx_hex) {
    if (W.stripScripts(r.tx_hex) !== W.hex(W.serialize(tx))) throw new Error('Their signed transaction isn’t the agreed trade. Don’t sign.');
    const t = W.parseTx(r.tx_hex); t.vin.forEach((v, i) => { v.address = tx.vin[i].address; });
    const full = await W.signTrade(t, keyList, saved);
    if (!confirm('Sign and send the trade? This can’t be undone.')) return;
    const s = await V.send(full, myAddrs(), 'Trade');
    $('#d-txid').textContent = s.txid; $('#d-link').href = V.explorer(s.txid); show('done'); return;
  }
  const half = await W.signTrade(tx, keyList, saved);
  const { ts, sig } = await signAct({ action: 'trade.sign', room: r.id, tx: await W.sha256hex(W.unhex(half)) });
  await V.tradeDo(r.id, 'signed', { address: keys.spend.address, tx_hex: half, ts, sig });
  await refreshRoom(r.id); msg('Signed. When they sign, the trade is sent.');
}));

$('#tr-close').addEventListener('click', (e) => busy(e.target, async () => {
  if (!confirm('Close this trade room?')) return;
  const { ts, sig } = await signAct({ action: 'trade.close', room: room.id });
  await V.tradeDo(room.id, 'close', { address: keys.spend.address, ts, sig });
  await refreshRoom(room.id);
}));
$('#tr-back').addEventListener('click', () => { clearInterval(roomTimer); $('#tr-pick').dataset.room = ''; history.replaceState(null, '', location.pathname); show('home'); home(); });

// ---------- inscribing ----------
const INS_TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp', 'image/svg+xml', 'text/plain', 'application/json', 'model/gltf-binary', 'application/pdf', 'application/zip', 'application/x-zip-compressed'];
const canInscribe = (type) => INS_TYPES.includes(type) || /^(audio|video)\/[\w.+-]{1,60}$/.test(type);
let insJobs = [];
const insFee = () => { const k = BigInt(main.dataset.insFee || '0'); return k > 0n && main.dataset.insFeeTo ? { address: main.dataset.insFeeTo, koinu: k } : null; };      // each part of a bigger or private file
const insPrice = (size) => {                                    // everything else: one price by size, network cost included
  const flat = W.flatPrice(JSON.parse(main.dataset.insPrices || '[]'), size);
  return flat && main.dataset.insTo ? { address: main.dataset.insTo, flat } : null;
};
// ---------- the warning before every inscription, and the box to tick ----------
let noticeLang = /^fr\b/i.test(navigator.language || '') ? 'fr' : 'en';
const gate = () => { $('#in-go').disabled = !$('#in-agree').checked; };
function showNotice() {
  for (const l of ['fr', 'en']) $(`#in-notice-${l}`).classList.toggle('hidden', l !== noticeLang);
  for (const b of document.querySelectorAll('[data-in-lang]')) b.setAttribute('aria-pressed', String(b.dataset.inLang === noticeLang));
  for (const l of document.querySelectorAll('[data-in-private]')) l.classList.toggle('hidden', !$('#in-private').checked || !$('#v-inscribe').contains(l));
  $('#in-agree-t').textContent = $('#in-agree-t').dataset[noticeLang]; $('#in-agree-t').lang = noticeLang;
}
function askAgain() { $('#in-agree').checked = false; showNotice(); gate(); }      // a new choice of files needs a new tick
for (const b of document.querySelectorAll('[data-in-lang]')) b.addEventListener('click', () => { noticeLang = b.dataset.inLang; askAgain(); });
$('#in-agree').addEventListener('change', gate);
const agreed = () => { if (!$('#in-agree').checked) throw new Error('Read the warning and tick the box first.'); return { version: main.dataset.insNotice, lang: noticeLang }; };
askAgain();
const mins = (n) => `About ${n} minute${n === 1 ? '' : 's'}`;
// Where new Doginals land: your vault, or a shared wallet you chose with "Mint into this wallet".
let insDest = null;
const insTo = () => insDest?.address || keys.vault?.address || keys.spend.address;
$('#h-inscribe').addEventListener('click', () => { insDest = null; $('#in-dest').textContent = ''; insJobs = []; asset = null; $('#in-private').checked = false; askAgain(); $('#in-code-box').classList.add('hidden'); $('#in-files').value = ''; $('#in-text').value = ''; $('#in-sum').innerHTML = ''; $('#in-preview').innerHTML = ''; $('#in-done').innerHTML = ''; show('inscribe'); });
$('#in-back').addEventListener('click', () => { show('home'); home(); });
const cents = (k) => `Ð ${Number(W.fromKoinu(k)).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const split = (net, store) => `About ${cents(net)} to the Dogecoin network${store ? `, ${cents(store)} to Dogecoin.Store` : ''}. ${doge(W.INSCRIBE.coin)} stays with each asset`;
function insSummary() {
  $('#in-sum').innerHTML = ''; $('#in-preview').innerHTML = ''; askAgain();
  if (!insJobs.length) return;
  const bytes = insJobs.reduce((a, j) => a + j.data.length, 0);
  const quotes = insJobs.map((j) => W.inscriptionQuote({ contentType: j.type, data: j.data, storeFee: insPrice(j.data.length) }));
  const sum = (k) => quotes.reduce((a, q) => a + q[k], 0n), pf = sum('platformFee'), total = sum('total');
  const rows = [['Dogecoin assets', String(insJobs.length)], ['Size', `${(bytes / 1000).toFixed(1)} KB`]];
  rows.push([insJobs.length > 1 ? 'Total price' : 'Price', `${doge(total)}, network fee included`], ['Of which', split(sum('fee'), pf)], ['Goes to', keys.vault ? 'Your vault' : 'Your spending address']);
  const n = W.inscribeMinutes(quotes.map((q) => q.txCount));
  rows.push(['Time', `${mins(n)}, depending on Dogecoin's blocks${n > 1 ? '. Keep this page open' : ''}`]);
  for (const [k, v] of rows) {
    const dt = document.createElement('dt'); dt.textContent = k; const dd = document.createElement('dd'); dd.textContent = v; $('#in-sum').append(dt, dd);
  }
  for (const j of insJobs.slice(0, 60)) {
    const b = document.createElement('button'); b.type = 'button';
    if (j.type.startsWith('image/') && j.type !== 'image/svg+xml') b.append(Object.assign(document.createElement('img'), { src: URL.createObjectURL(new Blob([j.data], { type: j.type })), alt: j.name }));
    else b.append(Object.assign(document.createElement('span'), { textContent: j.name }));
    $('#in-preview').appendChild(b);
  }
}
// ---------- one big or private file: inscribed in parts, then a manifest that lists them ----------
let asset = null;                                     // { file, blob (what's inscribed), plan, encrypted }
const assetNote = () => V.notes().asset || null;      // what's already inscribed, so it can carry on after a pause
async function pickAsset(f) {
  if (f.size > A.ASSET.maxBytes) throw new Error(`${f.name} is over ${A.ASSET.maxBytes / 1e6} MB, the most we inscribe in full for now.`);
  const data = new Uint8Array(await f.arrayBuffer()), priv = $('#in-private').checked;
  const src = await A.sha256(data), old = assetNote();
  if (old && old.src === src && !!old.encrypted === priv && !priv) { asset = { file: f, src, plan: await A.plan(data), encrypted: false, ids: old.ids }; }
  else {
    let blob = data;
    if (priv) { const code = A.newCode(); $('#in-code').textContent = code; blob = await A.encrypt(data, { name: f.name, mime: f.type, code }); }
    asset = { file: f, src, plan: await A.plan(blob), encrypted: priv, ids: [] };
  }
  $('#in-code-box').classList.toggle('hidden', !priv); $('#in-code-ok').checked = false;
  const n = asset.plan.parts.length, quotes = [...asset.plan.parts.slice(asset.ids.length).map((p) => W.inscriptionQuote({ contentType: 'application/octet-stream', data: p.data, storeFee: insFee() })),
    W.inscriptionQuote({ contentType: 'application/json', data: new Uint8Array(500 + n * 180), storeFee: insFee() })];      // the manifest's size, nearly
  asset.cost = quotes.reduce((a, q) => a + q.total, 0n);
  asset.minutes = quotes.map((q) => W.inscribeMinutes([q.txCount]) + 1);                                                    // each waits for the last one's change
  $('#in-sum').innerHTML = ''; $('#in-preview').innerHTML = ''; askAgain();
  for (const [k, v] of [['File', f.name], ['Size', `${(asset.plan.size / 1000).toFixed(0)} KB in ${n} part${n === 1 ? '' : 's'} and a manifest`], ['Already sent', `${asset.ids.length} of ${n} parts`],
    [asset.ids.length ? 'Still to pay (about)' : 'Price (about)', `${doge(asset.cost)}, network fee included`], ['Of which', split(quotes.reduce((a, q) => a + q.fee, 0n), quotes.reduce((a, q) => a + q.platformFee, 0n))],
    ['Time', `${mins(asset.minutes.reduce((a, b) => a + b, 0))}. Keep this page open; public files can also carry on later`]]) {
    const dt = document.createElement('dt'); dt.textContent = k; const dd = document.createElement('dd'); dd.textContent = v; $('#in-sum').append(dt, dd);
  }
}
async function buildWhenFunded(data, contentType) {      // each part is paid from the last one's change, once that has confirmed
  for (let tries = 0; ; tries++) {
    try {
      const c = await V.coins(keys.spend.address);
      const r = await W.buildInscription({ key: keys.spend, utxos: c.coins.filter((u) => !asset.used?.has(`${u.txid}:${u.vout}`)), to: insTo(), contentType, data, storeFee: insFee() });
      if (W.hex(W.readInscription(r.hexes).data) !== W.hex(data)) throw new Error('Self-check failed. This part wasn’t sent.');
      // the explorer can still list coins the last part spent: never pick them twice
      asset.used = new Set([...(asset.used || []), ...r.hexes.flatMap((h) => W.parseTx(h).vin.map((v) => `${v.txid}:${v.vout}`))]);
      return r;
    } catch (e) {
      if (!/enough/i.test(e.message) || tries >= 15 || !asset.ids.length) throw e;
      msg('Waiting for your change to confirm (about a minute)… keep this page open.');
      await new Promise((ok) => setTimeout(ok, 60_000));
    }
  }
}
async function sendAsset() {
  if (asset.encrypted && !$('#in-code-ok').checked) throw new Error('Save the recovery code first, then tick the box.');
  const notice = agreed(), { plan: p, file, encrypted, minutes } = asset, n = p.parts.length, first = asset.ids.length;
  const after = (i) => minutes.slice(i - first + 1).reduce((a, b) => a + b, 0);                   // minutes for what comes after part i
  if (!confirm(`Inscribe ${file.name} in ${n} part${n === 1 ? '' : 's'}${encrypted ? ', encrypted' : ''}, for about ${doge(asset.cost)}? This is permanent and public, and can’t be undone or refunded once it starts.`)) return;
  V.note((x) => { x.asset = { src: asset.src, encrypted, name: encrypted ? '' : file.name, ids: asset.ids }; });
  for (let i = asset.ids.length; i < n; i++) {
    msg(`Part ${i + 1} of ${n}…`);
    const r = await buildWhenFunded(p.parts[i].data, 'application/octet-stream');
    const job = { hexes: r.hexes, sent: 0, id: r.id, name: `${encrypted ? 'Private file' : file.name} part ${i + 1}`, part: i, notice, after: after(i) };
    V.note((x) => { x.inscribing = job; });
    asset.ids.push(await sendChain(job));
  }
  msg('Every part is sent. Writing the manifest…');
  const data = await A.manifest({ name: file.name, mime: file.type, plan: p, ids: asset.ids, encrypted });
  const r = await buildWhenFunded(data, 'application/json');
  const job = { hexes: r.hexes, sent: 0, id: r.id, name: `${encrypted ? 'Private file' : file.name} manifest`, notice };
  V.note((x) => { x.inscribing = job; });
  const id = await sendChain(job);
  V.note((x) => { delete x.asset; });
  asset = null;
  const li = document.createElement('li'); li.textContent = `Asset id: ${id}`; $('#in-done').appendChild(li);
  msg('Sent. It counts as published once every part is confirmed on Dogecoin and the file has been rebuilt and checked. Keep the asset id.');
}
$('#in-private').addEventListener('change', () => { askAgain(); $('#in-files').value = ''; $('#in-sum').innerHTML = ''; $('#in-code-box').classList.add('hidden'); asset = null; insJobs = []; });
$('#in-files').addEventListener('change', async (e) => {
  insJobs = []; asset = null;
  const one = e.target.files.length === 1 ? e.target.files[0] : null;
  if ($('#in-private').checked && !one) { if (e.target.files.length) msg('Pick one private file at a time.', true); return; }
  if (one && ($('#in-private').checked || one.size > W.INSCRIBE.maxBytes)) {
    try { await pickAsset(one); } catch (err) { asset = null; msg(err.message, true); }
    return;
  }
  for (const f of [...e.target.files].slice(0, 20)) {
    const type = f.type || (f.name.endsWith('.glb') ? 'model/gltf-binary' : '');
    if (!canInscribe(type)) { msg(`${f.name}: that file type can't be inscribed here.`, true); continue; }
    if (f.size > W.INSCRIBE.maxBytes) { msg(`${f.name} is over ${W.INSCRIBE.maxBytes / 1000} KB. Make it smaller first.`, true); continue; }
    insJobs.push({ name: f.name, type, data: new Uint8Array(await f.arrayBuffer()) });
  }
  insSummary();
});
$('#in-text').addEventListener('input', () => {
  const t = $('#in-text').value;
  asset = null;
  insJobs = t.trim() ? [{ name: 'text', type: $('#in-type').value, data: new TextEncoder().encode(t) }] : [];
  insSummary();
});
async function sendChain(job) {
  for (;;) {
    try {
      const r = await V.inscribe(job.hexes, myAddrs(), job.sent || 0, job.notice ? { notice: job.notice } : (job.token || job.world) ? {} : { began_before: true });
      (r.txids || []).forEach((t, i) => V.labelTx(t, i === r.txids.length - 1 ? `Inscribed ${job.name || 'a Dogecoin asset'}` : 'Inscription (part)'));
      V.note((n) => { delete n.inscribing; if (job.part != null && n.asset && n.asset.ids.length === job.part) n.asset.ids.push(r.id); });
      return r.id;
    } catch (e) {
      if (e.refused && !job.sent) { V.note((n) => { delete n.inscribing; }); throw e; }      // nothing went out, so there's nothing to finish
      job.sent = e.sent ?? job.sent; V.note((n) => { n.inscribing = job; });   // "Finish the last inscription" resumes here
      if (!e.waiting) throw e;
      // Big file: nodes only relay ~25 unconfirmed parts in a row, so wait for a block and send the next batch.
      msg(`${job.name || 'Asset'}: ${job.sent} of ${job.hexes.length} steps sent. Waiting for the next block. ${mins(W.inscribeMinutes([job.hexes.length - job.sent + W.INSCRIBE.perBlock, ...(job.later || [])]) + (job.after || 0))} left. Keep this page open.`);
      await new Promise((ok) => setTimeout(ok, 60_000));
    }
  }
}
$('#in-go').addEventListener('click', (e) => busy(e.target, async () => {
  const notice = agreed();
  if (asset) return sendAsset();
  if (!insJobs.length) throw new Error('Pick a file or write some text first.');
  if (insJobs.some((j) => j.type === 'application/json')) for (const j of insJobs.filter((x) => x.type === 'application/json')) JSON.parse(new TextDecoder().decode(j.data));
  const c = await V.coins(keys.spend.address);
  let coins = c.coins;
  const built = [];
  for (const j of insJobs) {                    // each Doginal is paid from different coins, so the chains don't stack up
    const r = await W.buildInscription({ key: keys.spend, utxos: coins, to: insTo(), contentType: j.type, data: j.data, storeFee: insPrice(j.data.length) });
    const check = W.readInscription(r.hexes);
    if (W.hex(check.data) !== W.hex(j.data)) throw new Error('Self-check failed. Nothing was sent.');
    const used = new Set(r.hexes.map((h) => W.parseTx(h)).flatMap((t) => t.vin.map((v) => `${v.txid}:${v.vout}`)));
    coins = coins.filter((u) => !used.has(`${u.txid}:${u.vout}`));
    built.push({ ...j, ...r });
  }
  const total = built.reduce((a, b) => a + b.total, 0n);
  const pfTotal = built.reduce((a, b) => a + (b.platformFee || 0n), 0n);
  if (!confirm(`Inscribe ${built.length} Dogecoin asset${built.length === 1 ? '' : 's'} (Doginal${built.length === 1 ? '' : 's'}) for ${doge(total)} in total, network fee included? About ${cents(built.reduce((a, b) => a + b.fee, 0n))} goes to the Dogecoin network${pfTotal ? ` and ${cents(pfTotal)} to Dogecoin.Store` : ''}. This is permanent and public.`)) return;
  for (const [i, b] of built.entries()) {
    const job = { hexes: b.hexes, sent: 0, id: b.id, name: b.name, notice, later: built.slice(i + 1).map((x) => x.txCount) };
    V.note((n) => { n.inscribing = job; });
    const id = await sendChain(job);
    if (b.studio) await V.studioInscribed(b.studio.pid, b.studio.t, b.studio.n, id).catch(() => {});
    const li = document.createElement('li'); li.textContent = `${b.name}: ${id.slice(0, 12)}…`;
    $('#in-done').appendChild(li);
  }
  insJobs = []; $('#in-files').value = ''; $('#in-text').value = ''; $('#in-sum').innerHTML = ''; $('#in-preview').innerHTML = '';
  $('#in-agree').checked = false;
  msg('Done. Your new Dogecoin assets show in your vault once the indexer sees them (usually a minute or two).');
}).then(gate));
$('#h-ins-resume').addEventListener('click', (e) => busy(e.target, async () => {
  const job = V.notes().inscribing; if (!job) return;
  const id = await sendChain(job);
  msg(`Finished: ${id.slice(0, 12)}…`); home();
}));

// ---------- land parcels and coin splitting (inscribe view) ----------
$('#in-land').addEventListener('click', () => {
  const w = Math.round(+$('#in-w').value), h = Math.round(+$('#in-h').value), city = $('#in-city').value.trim().toLowerCase().replace(/[^a-z0-9-]/g, '-');
  if (!(w > 0 && h > 0 && w * h <= 1000) || !city) { msg('Pick a city name and a grid of up to 1,000 parcels. Use a city you founded in DogeWorld (Travel → Found a city).', true); return; }
  insJobs = W.landParcels({ city, w, h }).map((p) => ({ name: `${city} (${p.x},${p.y})`, type: 'application/json', data: new TextEncoder().encode(W.canon(p)) }));
  insSummary(); $('#in-preview').innerHTML = '';
  msg(`${insJobs.length} parcels ready. Each needs its own coin: use “Prepare coins” first if you haven't.`);
});
$('#in-split').addEventListener('click', (e) => busy(e.target, async () => {
  const n = Math.round(+$('#in-split-n').value), each = W.toKoinu($('#in-split-v').value);
  const c = await V.coins(keys.spend.address);
  const s = await W.buildSplit({ key: keys.spend, utxos: c.coins, count: n, each });
  if (!confirm(`Split into ${n} coins of ${doge(each)} (network fee ${doge(s.fee)})? The DOGE stays in your wallet.`)) return;
  await V.send(s.hex, myAddrs(), 'Split coins');
  msg('Done. Wait about a minute for the coins to confirm, then inscribe.');
}));

// ---------- drops (creator) ----------
let editing = null, dropPicked = new Set();
const creatorKey = () => keys.vault || keys.spend;
async function listDrops() {
  $('#h-drops-card').classList.toggle('hidden', !marketOpen);
  if (!marketOpen) return;
  const ul = $('#h-drops'); ul.innerHTML = '';
  const k = creatorKey();
  const { drops } = await V.myDrops({ creator: k.address, ...(await W.signAction(k, { action: 'drop.list', creator: k.address })) });
  ul.textContent = '';
  for (const d of drops) {
    const li = document.createElement('li'); const t = document.createElement('span');
    t.textContent = `${d.name} · ${d.phase} · ${d.sold}/${d.supply}`;
    const b = document.createElement('button'); b.type = 'button'; b.className = 'btn sm ghost'; b.textContent = 'Open';
    b.addEventListener('click', () => openDrop(d.slug, d.preview)); li.append(t, b); ul.appendChild(li);
  }
}
$('#h-drop-new').addEventListener('click', () => openDrop(null));
$('#dr-back').addEventListener('click', () => { show('home'); home(); });
for (const r of document.querySelectorAll('input[name=dr-kind]')) r.addEventListener('change', dropKindUi);
function dropKindUi() {
  const k = document.querySelector('input[name=dr-kind]:checked').value;
  $('#dr-draw-f').classList.toggle('hidden', k !== 'fixed'); $('#dr-hours-f').classList.toggle('hidden', k !== 'english');
  $('#dr-price-l').textContent = k === 'english' ? 'Starting bid (DOGE)' : 'Price (DOGE)';
}
const localInput = (t) => { const d = new Date(t * 1000); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 16); };
function dropTiles() {
  const mine = dgItems.filter((d) => d.key.address === creatorKey().address && (!d.listing || (editing && editing.items.some((i) => i.inscription === d.id))));
  const host = $('#dr-pick'); host.innerHTML = '';
  const locked = editing && editing.status !== 'draft';
  for (const it of mine) {
    const b = document.createElement('button'); b.type = 'button'; b.innerHTML = art(it);
    b.classList.toggle('picked', dropPicked.has(it.id)); b.disabled = locked;
    b.addEventListener('click', () => { dropPicked.has(it.id) ? dropPicked.delete(it.id) : dropPicked.add(it.id); dropTiles(); });
    host.appendChild(b);
  }
  $('#dr-count').textContent = `${dropPicked.size} selected`;
}
$('#dr-all').addEventListener('click', () => {
  for (const d of dgItems) if (d.key.address === creatorKey().address && !d.listing) dropPicked.add(d.id);
  dropTiles();
});
async function openDrop(slug, code = '') {
  show('drop'); editing = null; dropPicked = new Set();
  if (!dgItems.length) await loadDoginals().catch(() => {});
  if (slug) {
    editing = { ...(await V.getDrop(slug, code)).drop, preview: code };
    for (const i of editing.items) dropPicked.add(i.inscription);
  }
  const d = editing || { name: '', description: '', utility: 'art', kind: 'fixed', draw: 'random', price_koinu: null, duration_secs: 172800, per_wallet: 0, starts_at: Math.floor(Date.now() / 1000) + 3600 };
  $('#dr-name').value = d.name; $('#dr-desc').value = d.description; $('#dr-utility').value = d.utility; $('#dr-draw').value = d.draw;
  document.querySelector(`input[name=dr-kind][value=${d.kind}]`).checked = true; dropKindUi();
  $('#dr-price').value = d.price_koinu ? W.fromKoinu(d.price_koinu) : ''; $('#dr-start').value = localInput(d.starts_at);
  $('#dr-hours').value = d.duration_secs / 3600; $('#dr-per').value = d.per_wallet;
  const live = editing && editing.status !== 'draft';
  for (const id of ['dr-name', 'dr-utility', 'dr-draw', 'dr-price', 'dr-start', 'dr-hours', 'dr-per']) $('#' + id).disabled = live;
  document.querySelectorAll('input[name=dr-kind]').forEach((x) => { x.disabled = live; });
  $('#dr-status').textContent = !editing ? 'New drop. Pick the Doginals and the details, save, then go live.'
    : editing.status === 'draft' ? `Draft · ${editing.supply} Doginals. Change anything, then go live.`
    : `${editing.phase} · ${editing.sold}/${editing.supply} sold. Only the description can change now.`;
  $('#dr-save').textContent = live ? 'Save description' : 'Save draft';
  $('#dr-live').classList.toggle('hidden', !editing || editing.status !== 'draft');
  $('#dr-cancel').classList.toggle('hidden', !editing || editing.phase === 'live' || editing.phase === 'ended' || editing.status === 'cancelled');
  const v = $('#dr-view'); v.classList.toggle('hidden', !editing); if (editing) v.href = `${storeOrigin}/drops/${editing.slug}${editing.private ? `?preview=${editing.preview}` : ''}`;
  dropTiles();
}
function dropSpec() {
  const kind = document.querySelector('input[name=dr-kind]:checked').value;
  const start = Math.floor(new Date($('#dr-start').value).getTime() / 1000);
  if (!start) throw new Error('Pick a start time.');
  return { name: $('#dr-name').value.trim(), description: $('#dr-desc').value.trim(), kind, draw: kind === 'fixed' ? $('#dr-draw').value : 'pick',
    price_koinu: Number(W.toKoinu($('#dr-price').value || '0')), duration_secs: Math.round(+$('#dr-hours').value * 3600) || 172800,
    per_wallet: Math.round(+$('#dr-per').value) || 0, starts_at: start, utility: $('#dr-utility').value, cover: editing?.cover || '' };
}
async function specHash(spec, items) { return W.sha256hex(W.canon({ spec, items: items.map((i) => i.inscription) })); }
$('#dr-save').addEventListener('click', (e) => busy(e.target, async () => {
  let spec = dropSpec(), items;
  if (editing && editing.status !== 'draft') {
    spec = { name: editing.name, description: spec.description, kind: editing.kind, draw: editing.draw, price_koinu: editing.price_koinu,
      duration_secs: editing.duration_secs, per_wallet: editing.per_wallet, starts_at: editing.starts_at, utility: editing.utility, cover: editing.cover || '' };
    items = editing.items.map((i) => ({ inscription: i.inscription, outpoint: '' }));
  } else {
    const chosen = dgItems.filter((d) => dropPicked.has(d.id));
    if (!chosen.length) throw new Error('Pick the Doginals for this drop.');
    items = chosen.map((d) => ({ inscription: d.id, outpoint: `${d.txid}:${d.vout}` }));
    if (!spec.cover) spec.cover = chosen.find((d) => (d.content_type || '').startsWith('image/'))?.id || '';
  }
  const k = creatorKey(), slug = editing?.slug || '';
  const { ts, sig } = await W.signAction(k, { action: 'drop.save', creator: k.address, slug, hash: await specHash(spec, items) });
  const r = await V.saveDrop({ creator: k.address, spec, items, slug, ts, sig });
  await openDrop(r.drop.slug, r.drop.preview); msg('Saved.');
}));
$('#dr-live').addEventListener('click', (e) => busy(e.target, async () => {
  const code = editing.preview, d = (await V.getDrop(editing.slug, code)).drop;
  if (!confirm(`Sign ${d.supply} listings and put “${d.name}” live? It opens ${new Date(d.starts_at * 1000).toLocaleString()}. After this only the description can change.`)) return;
  const k = creatorKey(), byId = new Map(dgItems.map((x) => [x.id, x]));
  const todo = d.items.filter((i) => !i.listing);
  const ends = d.starts_at + d.duration_secs;
  for (let i = 0; i < todo.length; i += 100) {
    const batch = [];
    for (const it of todo.slice(i, i + 100)) {
      const coin = byId.get(it.inscription);
      if (!coin) throw new Error('A Doginal in this drop has moved. Refresh and save the drop again.');
      const ts = Math.floor(Date.now() / 1000), outpoint = `${coin.txid}:${coin.vout}`;
      const m = { action: 'market.doginal.list', inscription: it.inscription, outpoint, price_koinu: d.price_koinu, seller: k.address, ts };
      const body = { kind: d.kind, inscription: it.inscription, outpoint, price_koinu: d.price_koinu, seller: k.address, ts, value_koinu: Number(coin.koinu) };
      if (d.kind === 'english') { m.kind = 'english'; m.ends_at = ends; body.ends_at = ends; }
      else body.script_sig = await W.signListing({ key: k, ins: coin, price: BigInt(d.price_koinu) });
      body.message_sig = await W.signMessage(k, W.actionMessage(m));
      batch.push(body);
    }
    const r = await V.dropListings(d.slug, batch);
    msg(`Signed ${Math.min(i + 100, todo.length)} of ${todo.length}…`);
    if (!r.left) break;
  }
  await openDrop(d.slug, code); msg('Live. Share the drop page.');
}));
$('#dr-cancel').addEventListener('click', (e) => busy(e.target, async () => {
  if (!confirm('Cancel this drop? Its listings are taken down; your Doginals stay in your wallet.')) return;
  const k = creatorKey();
  const { ts, sig } = await W.signAction(k, { action: 'drop.cancel', slug: editing.slug });
  await V.cancelDrop(editing.slug, { creator: k.address, ts, sig });
  await openDrop(editing.slug, editing.preview);
}));

// ---------- from the Studio ----------
async function openStudio(pid, t) {
  history.replaceState(null, '', location.pathname);
  $('#h-inscribe').click();
  try {
    const r = await V.studioItems(pid, t);
    const todo = r.items.filter((i) => !i.inscription);
    insJobs = todo.map((i) => ({ name: `${r.name} #${i.n}`, type: 'image/png', data: W.unhex(Array.from(atob(i.png), (c) => c.charCodeAt(0).toString(16).padStart(2, '0')).join('')), studio: { pid, t, n: i.n } }));
    insSummary();
    msg(todo.length ? `${todo.length} pieces from “${r.name}” are ready to inscribe${todo.length > 1 ? ': each needs its own coin, so use “Prepare coins” first' : ''}.`
      : `Every piece of “${r.name}” is already inscribed. Create a drop from the Drops card.`);
  } catch (e) { msg(e.message, true); }
}

// ---------- activity ----------
function txRow(t, labels) {
  const li = document.createElement('li');
  const d = BigInt(t.delta_koinu);
  const own = t.addresses.length > 1 && d <= 0n && d > -W.KOINU;             // only a fee left your wallet: a move between your addresses
  const label = labels[t.txid] || (own ? 'Between your addresses' : d > 0n ? 'Received' : 'Sent');
  const when = t.confirmations === 0 ? 'Pending' : t.time ? new Date(t.time).toLocaleString() : `${t.confirmations} confirmations`;
  const a = document.createElement('a'); a.href = V.explorer(t.txid); a.target = '_blank'; a.rel = 'noopener';
  const left = document.createElement('span'); left.className = 'dsw-tx-l';
  const b = document.createElement('b'); b.textContent = label; const s = document.createElement('span'); s.className = 'small muted'; s.textContent = when;
  left.append(b, s);
  const amt = document.createElement('span'); amt.className = 'dsw-tx-a ' + (d > 0n ? 'in' : 'out');
  amt.textContent = (d > 0n ? '+' : d < 0n ? '−' : '') + doge(d < 0n ? -d : d);
  const fv = fiatText(d < 0n ? -d : d); if (fv) { const f = document.createElement('span'); f.className = 'small muted'; f.textContent = fv; amt.append(document.createElement('br'), f); }
  a.append(left, amt); li.appendChild(a);
  return li;
}
async function loadActivity(n, host = $('#h-tx')) {
  const r = await V.history(myAddrs());
  const labels = V.notes().labels || {};
  host.textContent = '';
  const list = r.items.slice(0, n);
  if (!list.length) { const li = document.createElement('li'); li.className = 'small muted'; li.textContent = 'No transactions yet.'; host.appendChild(li); }
  for (const t of list) host.appendChild(txRow(t, labels));
}
$('#h-history').addEventListener('click', (e) => busy(e.target, async () => { show('history'); $('#hs-list').textContent = ''; await loadActivity(60, $('#hs-list')); }));
$('#hs-back').addEventListener('click', () => { show('home'); home(); });

// ---------- sign / verify ----------
$('#h-sign').addEventListener('click', () => {
  const sel = $('#sg-addr'); sel.textContent = '';
  for (const [k, name] of [[keys.spend, 'Spending'], [keys.vault, 'Vault']]) if (k) { const o = document.createElement('option'); o.value = k.address; o.textContent = `${name}: ${k.address}`; sel.appendChild(o); }
  $('#sg-out-f').classList.add('hidden'); $('#vf-out').textContent = '';
  show('sign');
});
for (const r of document.querySelectorAll('input[name=sg-mode]')) r.addEventListener('change', () => {
  const v = document.querySelector('input[name=sg-mode]:checked').value === 'verify';
  $('#sg-sign').classList.toggle('hidden', v); $('#sg-verify').classList.toggle('hidden', !v);
});
$('#sg-go').addEventListener('click', (e) => busy(e.target, async () => {
  const m = $('#sg-msg').value; if (!m.trim()) throw new Error('Write the message first.');
  const k = [keys.spend, keys.vault].find((x) => x && x.address === $('#sg-addr').value);
  if (/DOGE-ACTION|market\.|trade\.|drop\./.test(m) && !confirm('This looks like a Dogecoin.Store action (a listing, trade or drop). Signing it outside the store can let someone use it. Sign anyway?')) return;
  $('#sg-out').value = await W.signMessage(k, m); $('#sg-out-f').classList.remove('hidden');
}));
$('#vf-go').addEventListener('click', (e) => busy(e.target, async () => {
  const ok = await W.verifyMessage($('#vf-addr').value.trim(), $('#vf-msg').value, $('#vf-sig').value.trim()).catch(() => false);
  $('#vf-out').textContent = ok ? '✓ Valid: this address signed exactly this message.' : '✗ Not valid for this address and message.';
}));
$('#sg-back').addEventListener('click', () => { show('home'); home(); });

// ---------- value in CAD / USD ----------
let rates = {};
V.rates().then((r) => { rates = r.rates || {}; if (keys) home(); }).catch(() => {});
function fiatText(koinu, prefix = '') {
  const cur = V.prefs().fiat, r = rates[cur]; if (!cur || !r) return '';
  const v = Number(BigInt(koinu) * BigInt(r.micro) / 1000000n) / 1e8;
  return `${prefix}${v.toLocaleString(undefined, { style: 'currency', currency: cur, maximumFractionDigits: v < 1 ? 4 : 2 })}`;
}
function showFiat(sel, koinu) { $(sel).textContent = fiatText(koinu); }
$('#s-amt').addEventListener('input', () => { try { $('#s-fiat').textContent = fiatText(W.toKoinu($('#s-amt').value || '0'), '≈ '); } catch { $('#s-fiat').textContent = ''; } });
$('#h-fiat-sel').value = V.prefs().fiat;
$('#h-fiat-sel').addEventListener('change', (e) => { V.setPref('fiat', e.target.value); home(); });

// ---------- hide balances ----------
function applyHide() {
  const on = V.prefs().hide; document.body.classList.toggle('dsw-hidden', on);
  $('#h-eye').textContent = on ? 'Show' : 'Hide'; $('#h-eye').setAttribute('aria-pressed', String(on));
}
$('#h-eye').addEventListener('click', () => { V.setPref('hide', !V.prefs().hide); applyHide(); });
applyHide();

// ---------- contacts, payment links, QR ----------
function fillContacts() {
  const sel = $('#s-contacts'); sel.length = 1;
  for (const c of V.contacts().sort((a, b) => a.name.localeCompare(b.name))) { const o = document.createElement('option'); o.value = c.address; o.textContent = c.name; sel.appendChild(o); }
  sel.classList.toggle('hidden', sel.length < 2);
}
$('#h-send').addEventListener('click', () => { fillContacts(); $('#s-to-note').textContent = ''; });
$('#s-contacts').addEventListener('change', (e) => { if (e.target.value) { $('#s-to').value = e.target.value; $('#s-to').dispatchEvent(new Event('input')); } });
$('#s-to').addEventListener('input', () => {
  const link = V.parsePayUri($('#s-to').value), a = link?.address || '';
  const who = V.contacts().find((c) => c.address === a), look = a && V.lookalike(a);
  $('#s-to-note').textContent = who ? `Contact: ${who.name}` : look ? `⚠ Looks like “${look.name}” but isn’t the same address.` : link?.label ? `Payment request: ${link.label}` : '';
  if (link && link.amount && !$('#s-amt').value) { $('#s-amt').value = link.amount; $('#s-amt').dispatchEvent(new Event('input')); }
  if (link && $('#s-to').value.trim() !== a) $('#s-to').value = a;   // keep just the address in the box
});
let scanStream = null;
async function stopScan() { scanStream?.getTracks().forEach((t) => t.stop()); scanStream = null; $('#s-video').classList.add('hidden'); }
if ('BarcodeDetector' in window && navigator.mediaDevices?.getUserMedia) $('#s-scan').classList.remove('hidden');
$('#s-scan').addEventListener('click', async () => {
  if (scanStream) return stopScan();
  try {
    const det = new window.BarcodeDetector({ formats: ['qr_code'] });
    scanStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });
    const v = $('#s-video'); v.srcObject = scanStream; v.classList.remove('hidden'); await v.play();
    const tick = async () => {
      if (!scanStream) return;
      const found = await det.detect(v).catch(() => []);
      const link = found.length ? V.parsePayUri(found[0].rawValue) : null;
      if (link) { $('#s-to').value = found[0].rawValue; $('#s-to').dispatchEvent(new Event('input')); stopScan(); return; }
      setTimeout(tick, 250);
    };
    tick();
  } catch { msg('The camera isn’t available. Paste the address instead.', true); stopScan(); }
});
$('#s-cancel').addEventListener('click', stopScan);
// A payment link opened as …/wallet/#pay=dogecoin:ADDRESS?amount=…  (from a shop, a QR on a phone, a chat)
let payLink = null;
function readPayHash() { const m = location.hash.match(/^#pay=(.+)$/); if (m) { payLink = V.parsePayUri(decodeURIComponent(m[1])); history.replaceState(null, '', location.pathname); } }
readPayHash();
window.addEventListener('hashchange', () => { readPayHash(); if (keys) openPayLink(); });
function openPayLink() {
  if (!payLink) return false;
  show('send'); fillContacts(); $('#s-to').value = payLink.address; if (payLink.amount) $('#s-amt').value = payLink.amount;
  $('#s-to').dispatchEvent(new Event('input')); $('#s-amt').dispatchEvent(new Event('input')); payLink = null; return true;
}


// ---------- accounts, install, passkey, recovery reminder ----------
const DAY = 86400000;
function homeExtras() {
  const acct = V.account();
  $('#h-acct').textContent = `${acct.name} ▾`;
  const due = !acct.tested || Date.now() - acct.tested > 90 * DAY;
  const snoozed = (acct.remindAfter || 0) > Date.now();
  $('#h-remind').classList.toggle('hidden', !due || snoozed);
  $('#h-remind-t').textContent = acct.tested ? `Your last backup test was ${Math.floor((Date.now() - acct.tested) / DAY)} days ago. Test it again so you know it still works.`
    : 'Make sure your key file and passphrase really open this wallet. It takes a minute and needs no internet.';
  $('#h-pk').textContent = acct.passkey ? 'Turn off passkey unlock' : 'Passkey / Face ID unlock';
  $('#h-pk').classList.toggle('hidden', !V.passkeySupported());
  $('#h-tkey-v').textContent = W.hex(keys.spend.pub);
  listTreasuries().catch(() => {});
}
$('#h-acct').addEventListener('click', () => { lock(); });
$('#h-rename').addEventListener('click', () => {
  const n = prompt('Name for this account', V.account().name); if (!n || !n.trim()) return;
  V.updateAccount((a) => { a.name = n.trim().slice(0, 30); }); homeExtras();
});
$('#h-remind-go').addEventListener('click', () => openRecover());
$('#h-remind-later').addEventListener('click', () => { V.updateAccount((a) => { a.remindAfter = Date.now() + 7 * DAY; }); homeExtras(); });
$('#h-pk').addEventListener('click', (e) => busy(e.target, async () => {
  if (V.account().passkey) { if (confirm('Turn off passkey unlock for this account? You’ll unlock with your passphrase.')) V.disablePasskey(); return homeExtras(); }
  const pass = prompt('Type your passphrase once more. Your passkey (Face ID, fingerprint or phone PIN) will unlock with it from now on.');
  if (!pass) return;
  await V.enablePasskey(pass);
  homeExtras(); msg('Passkey unlock is on for this account on this device.');
}).then(() => keys && homeExtras()));
// Add to Home Screen
let installEvt = null;
addEventListener('beforeinstallprompt', (e) => { e.preventDefault(); installEvt = e; $('#h-install').classList.remove('hidden'); });
$('#h-install').addEventListener('click', async () => { if (!installEvt) return; installEvt.prompt(); await installEvt.userChoice.catch(() => {}); installEvt = null; $('#h-install').classList.add('hidden'); });
const standalone = matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
if (!standalone && /iPhone|iPad|iPod/.test(navigator.userAgent)) $('#h-install-ios').classList.remove('hidden');
if ('serviceWorker' in navigator && !insecure) navigator.serviceWorker.register(main.dataset.sw || '/wallet/sw.js', { scope: '/wallet/' }).catch(() => {});

// ---------- connected sites ----------
const KIND_NAMES = { address: 'saw your address', sign: 'signed messages', link: 'linked your Doginals', pay: 'payments' };
function listSites() {
  const ul = $('#st-list'); ul.textContent = '';
  const list = V.sites();
  if (!list.length) { const li = document.createElement('li'); li.className = 'small muted'; li.textContent = 'No sites have used this wallet yet.'; ul.appendChild(li); }
  for (const s of list) {
    const li = document.createElement('li'); li.className = 'dsw-row';
    const l = document.createElement('span');
    const b = document.createElement('b'); b.textContent = s.origin.replace(/^https?:\/\//, '');
    const d = document.createElement('span'); d.className = 'small muted';
    d.textContent = ' ' + Object.entries(s.kinds).map(([k, n]) => `${KIND_NAMES[k] || k} ×${n}`).join(', ') + ` · last ${new Date(s.last).toLocaleDateString()}`;
    l.append(b, document.createElement('br'), d);
    const x = document.createElement('button'); x.className = 'btn sm ghost'; x.type = 'button'; x.textContent = 'Revoke';
    x.addEventListener('click', () => { if (confirm(`Disconnect ${b.textContent}? ÐWallet will refuse its requests until you allow it again.`)) { V.revokeSite(s.origin); listSites(); } });
    li.append(l, x); ul.appendChild(li);
  }
}
$('#h-sites').addEventListener('click', () => { listSites(); show('sites'); });
$('#st-back').addEventListener('click', () => { show('home'); home(); });

// ---------- recovery check ----------
function openRecover() { $('#rc-out').textContent = ''; $('#rc-pass').value = ''; $('#rc-file').value = ''; show('recover'); }
$('#h-recover').addEventListener('click', openRecover);
$('#rc-back').addEventListener('click', () => { show('home'); home(); });
$('#rc-go').addEventListener('click', (e) => busy(e.target, async () => {
  const f = $('#rc-file').files[0]; if (!f) throw new Error('Pick your key file first.');
  const parsed = V.parseKeyFile(await f.text());
  const pass = $('#rc-pass').value; $('#rc-pass').value = '';
  let spend;
  try { spend = await W.decryptKey(parsed.spend, pass); } catch { throw new Error('That passphrase doesn’t open this key file.'); }
  const out = $('#rc-out');
  if (spend.address !== keys.spend.address) { out.className = 'dsw-warn bad'; out.textContent = `This key file opens a different wallet (${spend.address}). Find the file for ${keys.spend.address}, or download a fresh backup.`; return; }
  const vault = parsed.vault ? await W.decryptKey(parsed.vault, pass).catch(() => null) : null;
  if (keys.vault && vault?.address !== keys.vault.address) { out.className = 'dsw-warn'; out.textContent = 'This file opens your spending address but not your vault. Download a fresh backup so the vault (and your Doginals) are covered.'; return; }
  V.updateAccount((a) => { a.tested = Date.now(); delete a.remindAfter; });
  out.className = 'dsw-ok'; out.textContent = '✓ Your backup works. It opens this wallet. Keep it somewhere safe and offline.';
}));

// ---------- move everything to a new key ----------
let moving = null;
$('#h-move').addEventListener('click', () => {
  moving = null; for (const id of ['mv-2', 'mv-3']) $('#' + id).classList.add('hidden'); $('#mv-1').classList.remove('hidden');
  $('#mv-ok').checked = false; $('#mv-review').disabled = true; show('move');
});
$('#mv-back').addEventListener('click', () => { moving = null; show('home'); home(); });
$('#mv-make').addEventListener('click', (e) => busy(e.target, async () => {
  const p = $('#mv-pass').value;
  if (p.length < 10) throw new Error('Use a passphrase of at least 10 characters.');
  if (p !== $('#mv-pass2').value) throw new Error('The passphrases don’t match.');
  const spend = await W.generateKey(), vault = await W.generateKey();
  moving = { keys: { spend, vault }, v: { v: 1, created: Date.now(), spend: await W.encryptKey(spend, p), vault: await W.encryptKey(vault, p) } };
  $('#mv-pass').value = $('#mv-pass2').value = '';
  $('#mv-addrs').textContent = `Spending ${spend.address}\nVault ${vault.address}`;
  $('#mv-1').classList.add('hidden'); $('#mv-2').classList.remove('hidden');
}));
$('#mv-dl').addEventListener('click', () => {
  const b = V.backupFile(moving.v), a = document.createElement('a'); a.href = URL.createObjectURL(b);
  a.download = `dogecoin-store-wallet-${moving.keys.spend.address.slice(0, 8)}.json`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  moving.saved = true;
});
$('#mv-ok').addEventListener('change', (e) => { $('#mv-review').disabled = !(e.target.checked && moving?.saved); });
$('#mv-review').addEventListener('click', (e) => busy(e.target, async () => {
  const from = [keys.spend, keys.vault].filter(Boolean), coins = [];
  const stay = await T.staysBehind();
  if (stay?.length && !confirm(`These DRC-20 balances can’t move this way and stay on the old address: ${stay.join(', ')}. To move them, go back and send them first. Move everything else now?`)) return;
  for (const k of from) for (const c of (await V.coins(k.address)).coins) coins.push({ ...c, address: k.address });
  moving.dunes = coins.some((c) => c.dunes === true);
  moving.built = await W.buildSweep({ coins, keyOf: (a) => from.find((k) => k.address === a), toSpend: moving.keys.spend.address, toVault: moving.keys.vault.address });
  const s = $('#mv-sum'); s.textContent = '';
  for (const [k, v] of [['Coins moved', String(coins.length)], ['Doginal and Dunes coins → new vault', String(moving.built.doginalCoins)],
    ['DOGE → new spending address', doge(moving.built.doge) + fiatText(moving.built.doge, ' ≈ ')], ['Network fee', doge(moving.built.fee)]]) {
    const dt = document.createElement('dt'); dt.textContent = k; const dd = document.createElement('dd'); dd.textContent = v; s.append(dt, dd);
  }
  $('#mv-2').classList.add('hidden'); $('#mv-3').classList.remove('hidden');
}));
$('#mv-go').addEventListener('click', (e) => busy(e.target, async () => {
  if (!moving?.built) return;
  const own = [keys.spend.address, keys.vault?.address, moving.keys.spend.address, moving.keys.vault.address].filter(Boolean);
  const r = await V.send(moving.built.hex, own, 'Moved everything to new keys', { dunes: moving.dunes });
  const old = V.account();
  V.updateAccount((a) => { a.name = `${old.name} (old, moved)`.slice(0, 30); });
  V.save(moving.v, { asNew: true, name: old.name });
  V.updateAccount((a) => { a.backedUp = Date.now(); });
  keys = moving.keys; moving = null;
  $('#d-txid').textContent = r.txid; $('#d-link').href = V.explorer(r.txid);
  show('done'); msg('Done. This wallet now uses the new keys. The old one is kept as “(old, moved)” so you can check it’s empty, then remove it.');
}));

// ---------- shared wallets (multisig) ----------
let tCurrent = null;
// An address, or @ÐTag checked against its owner's own signature (never only the store's word).
async function payee(text) {
  if (/^@/.test(text)) {
    let row; try { row = await V.paytag(text); } catch { throw new Error(`Nobody has the ÐTag ${text}.`); }
    if (!(await W.checkPaytag(row, text))) throw new Error(`The ÐTag ${text} isn't signed by its owner. Don't pay it.`);
    if (!confirm(`${text} is ${row.address}${row.redeem ? ' (a shared wallet)' : ''}, signed by its owner. Use it?`)) throw new Error('Cancelled.');
    return row.address;
  }
  if (!(await W.isAddress(text))) throw new Error('That isn’t a Dogecoin address or a @ÐTag.');
  return text;
}
// Payments and changes in my shared wallets that wait for my signature (or are signed and ready to send).
async function listWaiting(me) {
  let items = [];
  try { items = (await V.waiting(me)).items; } catch { return; }
  const ul = $('#h-wait-list'); ul.textContent = '';
  $('#h-wait').classList.toggle('hidden', !items.length);
  for (const w of items) {
    const li = document.createElement('li'), b = document.createElement('button'); b.type = 'button'; b.className = 'linkbtn';
    const what = w.kind === 'move' ? 'a change (move everything)' : w.kind === 'recover' ? 'a backup-key payment' : `a payment of ${doge(BigInt(w.out_koinu))}${w.memo ? ' “' + w.memo + '”' : ''}`;
    b.textContent = w.ready ? `${w.name}: ${what} is signed and ready to send` : `${w.name}: ${what} needs your signature (${w.signed} of ${w.needs})`;
    b.addEventListener('click', () => openTreasury(w.treasury)); li.appendChild(b); ul.appendChild(li);
  }
  const n = items.filter((w) => !w.ready).length;
  try { if (navigator.setAppBadge) { if (n) navigator.setAppBadge(n); else navigator.clearAppBadge(); } } catch { /* not installed */ }
  document.title = n ? `(${n}) ÐWallet` : 'ÐWallet';
}
async function showMyTags() {
  try { const r = await V.paytagsOf(keys.spend.address); $('#h-tag-now').textContent = r.items.filter((x) => x.active).map((x) => '@' + x.tag).join(', '); } catch { /* optional */ }
}
$('#h-tag-go').addEventListener('click', (e) => busy(e.target, async () => {
  const tag = $('#h-tag').value.trim().replace(/^@/, '').toLowerCase();
  const sig = await W.signMessage(keys.spend, W.paytagClaim(tag, keys.spend.address));
  await V.paytagAct('claim', { tag, address: keys.spend.address, sig });
  $('#h-tag').value = ''; await showMyTags(); msg(`@${tag} is yours. People can pay it from ÐWallet and OG Wallet.`);
}));
$('#tr2-tag-go').addEventListener('click', (e) => busy(e.target, async () => {
  const t = tCurrent, tag = $('#tr2-tag').value.trim().replace(/^@/, '').toLowerCase();
  const sig = await W.signMessage(keys.spend, W.paytagClaim(tag, t.address, t.redeem));
  const r = await V.paytagAct('claim', { tag, address: t.address, redeem: t.redeem, pub: W.hex(keys.spend.pub), sig });
  $('#tr2-tag').value = ''; await openTreasury(t.id);
  msg(r.active ? `@${tag} now points at “${t.name}”.` : `Signed. @${tag} counts once ${t.m} members have signed it (${Object.keys(r.sigs).length} so far).`);
}));
async function listTreasuries() {
  const pub = W.hex(keys.spend.pub), me = { pub, ...(await W.signAction(keys.spend, { action: 'treasury.list', pub })) };
  listWaiting(me); showMyTags();
  const r = await V.treasuries(me), ul = $('#h-tlist'); ul.textContent = '';
  for (const t of r.items) {
    const li = document.createElement('li'); const b = document.createElement('button'); b.type = 'button'; b.className = 'linkbtn';
    b.textContent = `${t.name} · ${t.m} of ${t.n}${t.moved ? ' · moved' : ''}`; b.addEventListener('click', () => openTreasury(t.id)); li.appendChild(b); ul.appendChild(li);
  }
}
// New shared wallet: an invite each person joins from their own wallet. tEditOf = the wallet being changed, if any.
let tEditOf = null, iCurrent = null;
const PURPOSE = { business: 'Business', dao: 'DAO / group fund', executive: 'DOGExecutive', escrow: 'Deal (escrow)', shared: 'Shared wallet', daily: 'Daily wallet' };
function fillSelect(sel, from, to, pick, label = (k) => String(k)) {
  const el = $(sel), cur = Number(el.value) || pick; el.textContent = '';
  for (let k = from; k <= to; k++) { const o = document.createElement('option'); o.value = k; o.textContent = label(k); el.appendChild(o); }
  el.value = String(Math.min(Math.max(cur, from), to));
}
function tnRules() {
  const n = Number($('#tn-n').value) || 1;
  fillSelect('#tn-m', 1, n, Math.min(2, n), (k) => `${k} of ${n}`);
  const m = Number($('#tn-m').value);
  fillSelect('#tn-em', m, n, m, (k) => (k === m ? `${k} of ${n} (same as payments)` : `${k} of ${n}`));
}
function openNewShared(parent = null) {
  if (!keys.spend.compressed) return msg('This wallet’s key is an older (uncompressed) kind that shared wallets can’t use. Make a new account for it.', true);
  tEditOf = parent;
  $('#tn-title').textContent = parent ? `Change “${parent.name}”` : 'New shared wallet';
  $('#tn-edit-note').classList.toggle('hidden', !parent);
  if (parent) $('#tn-edit-note').textContent = `Everyone in the new form joins again by invite, even people who stay. When everyone has joined, ${parent.edit_m} of ${parent.n} current members sign to move everything to it. People who leave don’t need to sign.`;
  $('#tn-name').value = parent ? parent.name : ''; $('#tn-purpose').value = parent ? parent.purpose : 'business';
  $('#tn-bk').value = parent?.recovery?.pub || ''; $('#tn-bd').value = '';
  fillSelect('#tn-n', 1, W.SHARED_MAX, parent ? parent.n : 3);
  tnRules(); if (parent) { $('#tn-m').value = String(parent.m); tnRules(); $('#tn-em').value = String(parent.edit_m); }
  show('tnew');
}
$('#tn-n').addEventListener('change', tnRules); $('#tn-m').addEventListener('change', tnRules);
$('#h-tkey').addEventListener('click', () => $('#h-tkey-box').classList.toggle('hidden'));
$('#h-tnew').addEventListener('click', () => openNewShared());
$('#tn-back').addEventListener('click', () => { if (tEditOf) openTreasury(tEditOf.id); else { show('home'); home(); } });
$('#tn-go').addEventListener('click', (e) => busy(e.target, async () => {
  const n = Number($('#tn-n').value), m = Number($('#tn-m').value), em = Number($('#tn-em').value);
  const bk = $('#tn-bk').value.trim().toLowerCase(), bd = $('#tn-bd').value;
  let recovery = null;
  if (bk || bd) {
    if (!bk || !bd) throw new Error('A backup key needs both the key and the date it becomes usable.');
    const after = Math.floor(new Date(bd + 'T00:00:00Z').getTime() / 1000);
    if (!(after > Date.now() / 1000 + 86400)) throw new Error('Pick a date in the future for the backup key.');
    if (n > W.SHARED_MAX_WITH_RECOVERY) throw new Error(`With a backup key, a shared wallet has at most ${W.SHARED_MAX_WITH_RECOVERY} people.`);
    if (bk === W.hex(keys.spend.pub)) throw new Error('The backup key must be someone else’s, or a key kept apart: not your own member key.');
    W.sharedScript({ m: 1, pubs: [W.hex(keys.spend.pub)], recovery: { pub: bk, after } });   // checks the key
    recovery = { pub: bk, after };
  }
  const terms = { name: $('#tn-name').value.trim() || (tEditOf ? tEditOf.name : 'Shared wallet'), purpose: $('#tn-purpose').value, m, n,
    edit_m: em === m ? null : em, recovery, parent: tEditOf ? tEditOf.id : null };
  const { ts, sig } = await W.signAction(keys.spend, { action: 'treasury.invite', ...terms });
  const r = await V.treasuryInvite({ ...terms, pub: W.hex(keys.spend.pub), ts, sig, member_name: V.account().name });
  location.hash = 'join=' + r.id;
  await openInvite(r.id);
}));

// The invite: who joined, the link to send, and the address every wallet works out for itself.
async function openInvite(id) {
  const inv = await V.invite(id); iCurrent = inv;
  show('tinvite');
  const me = W.hex(keys.spend.pub), mine = inv.members.some((x) => x.pub === me);
  $('#ti-name').textContent = inv.name;
  $('#ti-rule').textContent = `${PURPOSE[inv.purpose] || 'Shared wallet'} · ${inv.n} ${inv.n === 1 ? 'person' : 'people'} · payments need ${inv.m} of ${inv.n}` +
    (inv.edit_m && inv.edit_m !== inv.m ? ` · changes need ${inv.edit_m} of ${inv.n}` : '') +
    (inv.recovery ? ` · backup key usable from ${new Date(inv.recovery.after * 1000).toISOString().slice(0, 10)}` : '') +
    (inv.parent ? ' · this is a change to an existing shared wallet' : '');
  const link = `${location.origin}/wallet/#join=${inv.id}`;
  $('#ti-link').textContent = link;
  $('#ti-link2').textContent = `https://bossbuilders.ca/wallet/shared#join=${inv.id}`;
  try { const q = qrcode(0, 'M'); q.addData(link); q.make(); $('#ti-qr').src = q.createDataURL(5, 2); } catch { /* QR optional */ }
  $('#ti-count').textContent = `Joined: ${inv.members.length} of ${inv.n}`;
  const ul = $('#ti-members'); ul.textContent = '';
  for (const x of inv.members) { const li = document.createElement('li'); li.textContent = `${x.name || 'Member'}${x.pub === me ? ' (you)' : ''} · ${x.pub.slice(0, 10)}…`; ul.appendChild(li); }
  let address = null;
  if (inv.members.length === inv.n) {
    // Never take the server's word for the address: rebuild it from the keys that joined.
    const r = W.sharedScript({ m: inv.m, pubs: inv.members.map((x) => x.pub), recovery: inv.recovery });
    address = await W.multisigAddress(r);
    if (W.hex(r) !== inv.redeem || address !== inv.address) throw new Error('The store’s address for this wallet doesn’t match the keys. Don’t use it, and tell us.');
  }
  $('#ti-addr').textContent = address ? `Address: ${address}` : '';
  const open = !inv.treasury && inv.expires_at > Date.now() / 1000;
  $('#ti-name-box').classList.toggle('hidden', !open || mine);
  $('#ti-join').classList.toggle('hidden', !open || mine || inv.members.length >= inv.n);
  $('#ti-finish').classList.toggle('hidden', !open || !mine || !address);
  $('#ti-leave').classList.toggle('hidden', !open || !mine || inv.created_by === me);
  if (inv.treasury) { $('#ti-addr').textContent += ' · made.'; }
}
$('#ti-join').addEventListener('click', (e) => busy(e.target, async () => {
  if (!keys.spend.compressed) throw new Error('This wallet’s key is an older kind that shared wallets can’t use. Make a new account for it.');
  const pub = W.hex(keys.spend.pub);
  if (!confirm(`Join “${iCurrent.name}” with this wallet’s key? Payments from it will need ${iCurrent.m} of ${iCurrent.n} signatures.`)) return;
  const { ts, sig } = await W.signAction(keys.spend, { action: 'treasury.join', invite: iCurrent.id, pub });
  await V.inviteAct(iCurrent.id, 'join', { pub, ts, sig, name: $('#ti-myname').value.trim() || V.account().name });
  await openInvite(iCurrent.id); msg('Joined.');
}));
$('#ti-leave').addEventListener('click', (e) => busy(e.target, async () => {
  const pub = W.hex(keys.spend.pub);
  const { ts, sig } = await W.signAction(keys.spend, { action: 'treasury.leave', invite: iCurrent.id, pub });
  await V.inviteAct(iCurrent.id, 'leave', { pub, ts, sig }); await openInvite(iCurrent.id);
}));
$('#ti-finish').addEventListener('click', (e) => busy(e.target, async () => {
  const pub = W.hex(keys.spend.pub);
  const { ts, sig } = await W.signAction(keys.spend, { action: 'treasury.finish', invite: iCurrent.id, address: iCurrent.address });
  const r = await V.inviteAct(iCurrent.id, 'finish', { pub, ts, sig });
  history.replaceState(null, '', location.pathname);
  if (iCurrent.parent) { msg('The new form is made. Now the current members sign to move everything to it.'); return openTreasury(iCurrent.parent); }
  openTreasury(r.treasury);
}));
$('#ti-refresh').addEventListener('click', (e) => busy(e.target, () => openInvite(iCurrent.id)));
$('#ti-back').addEventListener('click', () => { history.replaceState(null, '', location.pathname); show('home'); home(); });
$('#tr2-back').addEventListener('click', () => { tCurrent = null; show('home'); home(); });
$('#tr2-refresh').addEventListener('click', (e) => busy(e.target, () => openTreasury(tCurrent.id)));
async function openTreasury(id) {
  const t = await V.treasury(id); tCurrent = t;
  show('treasury');
  $('#tr2-name').textContent = t.name; $('#tr2-addr').textContent = t.address;
  $('#tr2-watch').textContent = `${location.origin}/wallet/shared/${t.id}`;
  // Check the server's description against the script itself before showing it.
  const info = W.readMultisig(t.redeem);
  if (await W.multisigAddress(t.redeem) !== t.address || info.m !== t.m || info.n !== t.n) throw new Error('This shared wallet’s details don’t match its script. Don’t use it, and tell us.');
  t.recovery = info.recovery;
  const me = W.hex(keys.spend.pub), member = info.pubs.includes(me), isBackup = info.recovery?.pub === me;
  $('#tr2-rule').textContent = `${PURPOSE[t.purpose] || 'Shared wallet'} · payments need ${t.m} of ${t.n}` + (t.edit_m !== t.m ? ` · changes need ${t.edit_m} of ${t.n}` : '') + (info.legacy ? ' · made by an older OG Wallet' : '');
  const ml = $('#tr2-members'); ml.textContent = '';
  for (const m of t.members) { const li = document.createElement('li'); li.textContent = `${m.name || 'Member'}${m.pub === me ? ' (you)' : ''} · ${m.pub.slice(0, 10)}…`; ml.appendChild(li); }
  const unlock = info.recovery ? (info.recovery.after >= 500_000_000 ? new Date(info.recovery.after * 1000).toISOString().slice(0, 10) : `block ${info.recovery.after.toLocaleString()}`) : '';
  $('#tr2-backup').textContent = info.recovery ? `Backup key ${info.recovery.pub.slice(0, 10)}…${isBackup ? ' (you)' : ''} can move everything from ${unlock}. Change the wallet before then to push the date back.` : 'No backup key.';
  $('#tr2-moved').classList.toggle('hidden', !t.moved_to);
  $('#tr2-moved').textContent = t.moved_to ? 'This shared wallet has moved to its new form. Anything still sent here can be moved by its old members.' : '';
  $('#tr2-edit').classList.toggle('hidden', !member || !!t.moved_to);
  $('#tr2-pay').classList.toggle('hidden', !member || !!t.moved_to);
  $('#tr2-recover').classList.toggle('hidden', !isBackup);
  $('#tr2-next').classList.toggle('hidden', !t.next || !member);
  if (t.next) $('#tr2-next-text').textContent = `“${t.next.name}”: ${t.next.m} of ${t.next.n}, at ${t.next.address}. Moving everything needs ${t.edit_m} of ${t.n} current members to sign.`;
  const c = await V.coins(t.address); t.coins = c.coins;
  const total = c.coins.reduce((a, x) => a + BigInt(x.koinu), 0n);
  $('#tr2-bal').textContent = doge(total); showFiat('#tr2-fiat', total);
  await renderAssets(t);
  renderPlans(t, member);
  renderDaily(t, member).catch(() => {});
  $('#tr2-shop-card').classList.toggle('hidden', !member || !!t.moved_to || ['escrow', 'daily'].includes(t.purpose));
  $('#tr2-mint').classList.toggle('hidden', !member || !!t.moved_to);
  $('#tr2-tag-card').classList.toggle('hidden', !member || !!t.moved_to);
  V.paytagsOf(t.address).then((r) => { $('#tr2-tag-now').textContent = r.items.map((x) => '@' + x.tag + (x.active ? '' : ` (${Object.keys(x.sigs).length} of ${t.m} signed)`)).join(', '); }).catch(() => {});
  await renderProposals(t);
}
async function renderDaily(t, member) {
  const show2 = member && !t.moved_to && t.purpose !== 'daily';
  $('#tr2-daily-card').classList.toggle('hidden', !show2 && !t.vault);
  $('#tr2-daily-new').classList.toggle('hidden', !show2 || !!t.daily);
  $('#tr2-daily-actions').classList.toggle('hidden', !t.daily);
  if (t.vault) { $('#tr2-daily-text').textContent = `This is a daily wallet: any one member pays from it alone. Its vault tops it up to ${doge(BigInt(t.daily_limit_koinu))}.`; return; }
  if (!t.daily) { $('#tr2-daily-text').textContent = 'None yet.'; return; }
  const c = await V.coins(t.daily.address), bal = c.coins.reduce((a, x) => a + BigInt(x.koinu), 0n);
  t.daily.balance = bal;
  $('#tr2-daily-text').textContent = `“${t.daily.name}”: ${doge(bal)} of ${doge(BigInt(t.daily.limit_koinu))} limit, at ${t.daily.address}.`;
}
$('#tr2-daily-make').addEventListener('click', (e) => busy(e.target, async () => {
  const t = tCurrent, limit = W.toKoinu($('#tr2-daily-limit').value);
  const terms = { name: `${t.name} daily`, purpose: 'daily', m: 1, n: t.n, edit_m: null, recovery: null, parent: null, daily_of: t.id, daily_limit: String(limit) };
  const { ts, sig } = await W.signAction(keys.spend, { action: 'treasury.invite', ...terms });
  const r = await V.treasuryInvite({ ...terms, pub: W.hex(keys.spend.pub), ts, sig, member_name: V.account().name });
  location.hash = 'join=' + r.id; await openInvite(r.id);
  msg('Send this invite to the other members. Only this vault’s members can join it.');
}));
$('#tr2-mint').addEventListener('click', () => {
  const t = tCurrent;
  $('#h-inscribe').click();
  insDest = { address: t.address, name: t.name };
  $('#in-dest').textContent = `Lands in “${t.name}” (${t.address}). You pay for it from your own wallet; you can then propose that “${t.name}” pays you back.`;
});
$('#tr2-shop').addEventListener('click', (e) => busy(e.target, async () => {
  const t = tCurrent;
  if (!confirm(`Customers of your Dogecoin.Store shop will pay into “${t.name}” (${t.address}). Spending from it needs ${t.m} of ${t.n} signatures. Continue?`)) return;
  const { ts, sig } = await W.signAction(keys.spend, { action: 'seller.payout', address: t.address });
  const r = await V.sellerPayout({ pub: W.hex(keys.spend.pub), address: t.address, ts, sig });
  msg(`Done: ${r.shops.join(', ')} now get${r.shops.length === 1 ? 's' : ''} paid into “${t.name}”.`);
}));
$('#tr2-daily-open').addEventListener('click', () => openTreasury(tCurrent.daily.id));
$('#tr2-daily-topup').addEventListener('click', (e) => busy(e.target, async () => {
  const t = tCurrent, need = BigInt(t.daily.limit_koinu) - (t.daily.balance ?? 0n);
  if (need < W.DUST) throw new Error('The daily wallet is already at its limit.');
  const built = await W.buildMultisigPayment({ redeem: t.redeem, utxos: t.coins, to: [{ address: t.daily.address, koinu: need }] });
  const me = W.hex(keys.spend.pub);
  const { ts, sig } = await W.signAction(keys.spend, { action: 'treasury.propose', treasury: t.address, unsigned: built.hex });
  const r = await V.treasuryAct(t.id, 'propose', { unsigned: built.hex, pub: me, ts, sig, fee_koinu: String(built.fee), memo: 'Top up the daily wallet' });
  const pr = r.proposals[0];
  await V.treasuryAct(t.id, 'sign', { proposal: pr.id, pub: me, sigs: await W.signMultisig(pr.unsigned, t.redeem, keys.spend) });
  await openTreasury(t.id); msg(`Top-up of ${doge(need)} proposed and signed.`);
}));
function renderPlans(t, member) {
  $('#tr2-plans-card').classList.toggle('hidden', !member || !!t.moved_to);
  const ul = $('#tr2-plans'); ul.textContent = '';
  if (!t.plans.length) { const li = document.createElement('li'); li.className = 'muted'; li.textContent = 'None.'; ul.appendChild(li); }
  for (const p of t.plans) {
    const li = document.createElement('li');
    li.textContent = `${p.memo || 'Payment'}: ${doge(BigInt(p.koinu))} to ${p.to}, every ${p.every} · ${p.due ? `due for ${p.period}` : p.status === 'open' ? `${p.period} proposed` : `${p.period} paid`}`;
    const row = document.createElement('div'); row.className = 'dsw-actions';
    if (p.due) row.appendChild(btn(`Propose ${p.period}`, () => proposePlan(t, p)));
    row.appendChild(btn('Stop', async () => {
      if (!confirm('Stop this planned payment? Payments already made stay as they are.')) return;
      const { ts, sig } = await W.signAction(keys.spend, { action: 'treasury.unplan', treasury: t.address, plan: p.id });
      await V.treasuryAct(t.id, 'unplan', { plan: p.id, pub: W.hex(keys.spend.pub), ts, sig }); openTreasury(t.id);
    }, true));
    li.appendChild(row); ul.appendChild(li);
  }
}
async function proposePlan(t, p) {
  const built = await W.buildMultisigPayment({ redeem: t.redeem, utxos: t.coins, to: [{ address: p.to, koinu: BigInt(p.koinu) }] });
  const me = W.hex(keys.spend.pub);
  const { ts, sig } = await W.signAction(keys.spend, { action: 'treasury.propose', treasury: t.address, unsigned: built.hex });
  const r = await V.treasuryAct(t.id, 'propose', { unsigned: built.hex, pub: me, ts, sig, fee_koinu: String(built.fee), memo: `${p.memo || 'Planned payment'} · ${p.period}`, plan: p.id });
  const pr = r.proposals[0];
  await V.treasuryAct(t.id, 'sign', { proposal: pr.id, pub: me, sigs: await W.signMultisig(pr.unsigned, t.redeem, keys.spend) });
  await openTreasury(t.id); msg(t.m > 1 ? `Proposed and signed. It needs ${t.m - 1} more signature${t.m > 2 ? 's' : ''}.` : 'Proposed and signed. Send it when ready.');
}
$('#tp-go').addEventListener('click', (e) => busy(e.target, async () => {
  const t = tCurrent, to = await payee($('#tp-to').value.trim()), koinu = W.toKoinu($('#tp-amt').value), every = $('#tp-every').value, memo = $('#tp-memo').value.trim();
  const { ts, sig } = await W.signAction(keys.spend, { action: 'treasury.plan', treasury: t.address, to, koinu: String(koinu), every, memo });
  await V.treasuryAct(t.id, 'plan', { to, koinu: String(koinu), every, memo, pub: W.hex(keys.spend.pub), ts, sig });
  $('#tp-to').value = $('#tp-amt').value = $('#tp-memo').value = '';
  await openTreasury(t.id); msg('Planned. Each period, any member can propose it; the others sign as usual.');
}));
// Everything the shared wallet holds: DOGE, Doginals, DRC-20, Dunes.
async function renderAssets(t) {
  const ul = $('#tr2-assets'); ul.textContent = '';
  const line = (text, cls = '') => { const li = document.createElement('li'); li.textContent = text; if (cls) li.className = cls; ul.appendChild(li); };
  const plain = t.coins.filter(W.spendable).reduce((a, x) => a + BigInt(x.koinu), 0n);
  line(`${doge(plain)} spendable`);
  const kept = t.coins.filter((x) => !W.spendable(x));
  if (kept.length) line(`${kept.length} coin${kept.length > 1 ? 's' : ''} set aside because ${kept.length > 1 ? 'they' : 'it'} may hold a Doginal or tokens`, 'muted');
  try {
    const d = await V.doginals(t.address);
    if (d.doginals.length) line(`${d.doginals.length} Doginal${d.doginals.length > 1 ? 's' : ''}`);
  } catch { line('Doginals: can’t check right now', 'muted'); }
  try {
    const k = await V.tokens(t.address);
    for (const b of k.drc20 || []) line(`${W.fromUnits(BigInt(b.total), b.decimals)} ${b.ticker} (DRC-20)`);
    const dunes = new Map();
    for (const c of k.dune_coins || []) for (const x of c.dunes) { const o = dunes.get(x.id) || { name: x.dune, decimals: x.decimals, amount: 0n }; o.amount += BigInt(x.amount); dunes.set(x.id, o); }
    for (const o of dunes.values()) line(`${W.fromUnits(o.amount, o.decimals)} ${o.name} (Dunes)`);
    t.drc20 = (k.drc20 || []).length;
  } catch { t.drc20 = null; line('Tokens: can’t check right now', 'muted'); }
}
$('#tr2-edit').addEventListener('click', () => openNewShared(tCurrent));
$('#tr2-move').addEventListener('click', (e) => busy(e.target, async () => {
  const t = tCurrent;
  if (t.drc20 && !confirm('This wallet holds DRC-20 tokens. They belong to the address, so a move doesn’t carry them: send them to the new address first, or they stay here (still controlled by the current members). Continue anyway?')) return;
  const built = await W.buildMigration({ redeem: t.redeem, utxos: t.coins, toAddress: t.next.address });
  if (!confirm(`Move everything from “${t.name}” to its new form?\n\n${t.next.address}\n${built.moved} coin(s) with Doginals or tokens, each kept on its own coin, and ${doge(built.plain)} DOGE.\nNetwork fee: ${doge(built.fee)}`)) return;
  const me = W.hex(keys.spend.pub);
  const { ts, sig } = await W.signAction(keys.spend, { action: 'treasury.propose', treasury: t.address, unsigned: built.hex, kind: 'move' });
  const r = await V.treasuryAct(t.id, 'propose', { unsigned: built.hex, pub: me, ts, sig, kind: 'move', fee_koinu: String(built.fee), memo: `Move to ${t.next.name}` });
  const p = r.proposals[0];
  await V.treasuryAct(t.id, 'sign', { proposal: p.id, pub: me, sigs: await W.signMultisig(p.unsigned, t.redeem, keys.spend) });
  await openTreasury(t.id); msg(`Proposed and signed. It needs ${t.edit_m - 1} more member signature${t.edit_m > 2 ? 's' : ''}.`);
}));
$('#tr2-recover').addEventListener('click', (e) => busy(e.target, async () => {
  const t = tCurrent, r = t.recovery, now = Math.floor(Date.now() / 1000);
  if (r.after >= 500_000_000 && r.after > now - 7200) throw new Error('The backup key isn’t usable yet (Dogecoin counts time a little behind the clock).');
  const built = await W.buildMigration({ redeem: t.redeem, utxos: t.coins, toAddress: keys.vault?.address || keys.spend.address, recover: true });
  if (!confirm(`Use the backup key to move everything from “${t.name}” to your ${keys.vault ? 'vault' : 'wallet'}?\nNetwork fee: ${doge(built.fee)}`)) return;
  const me = W.hex(keys.spend.pub);
  const { ts, sig } = await W.signAction(keys.spend, { action: 'treasury.propose', treasury: t.address, unsigned: built.hex, kind: 'recover' });
  const pr = (await V.treasuryAct(t.id, 'propose', { unsigned: built.hex, pub: me, ts, sig, kind: 'recover', fee_koinu: String(built.fee), memo: 'Backup key' })).proposals[0];
  const sigs = await W.signMultisig(pr.unsigned, t.redeem, keys.spend);
  await V.treasuryAct(t.id, 'sign', { proposal: pr.id, pub: me, sigs });
  const fin = await W.finishMultisig(pr.unsigned, t.redeem, { [me]: sigs });
  await V.treasuryAct(t.id, 'send', { proposal: pr.id, hex: fin.hex });
  await openTreasury(t.id); msg('Sent with the backup key.');
}));
// What a proposal really does, read from the transaction itself (not from the server's summary).
async function readProposal(t, p) {
  const tx = W.parseTx(p.unsigned), byOut = new Map(t.coins.map((c) => [`${c.txid}:${c.vout}`, BigInt(c.koinu)]));
  let inSum = 0n, unknown = 0;
  for (const i of tx.vin) { const v = byOut.get(`${i.txid}:${i.vout}`); if (v == null) unknown++; else inSum += v; }
  const pays = []; let outSum = 0n, back = 0n;
  for (const o of tx.vout) { const a = await W.addressOfScript(o.script); outSum += o.value; if (a === t.address) back += o.value; else pays.push({ address: a, koinu: o.value }); }
  return { pays, fee: unknown ? null : inSum - outSum, unknown, sent: outSum - back };
}
async function renderProposals(t) {
  const ul = $('#tr2-props'); ul.textContent = '';
  const me = W.hex(keys.spend.pub);
  if (!t.proposals.length) { const li = document.createElement('li'); li.className = 'small muted'; li.textContent = 'No payments yet.'; ul.appendChild(li); }
  for (const p of t.proposals) {
    const li = document.createElement('li'); li.className = 'dsw-prop';
    const info = await readProposal(t, p).catch(() => null);
    const n = Object.keys(p.sigs).length;
    const head = document.createElement('b');
    head.textContent = (p.kind === 'move' ? 'Move everything: ' : p.kind === 'recover' ? 'Backup key: ' : '') + (info ? info.pays.map((x) => `${doge(x.koinu)} → ${x.address}`).join(', ') : 'Unreadable payment');
    const sub = document.createElement('span'); sub.className = 'small muted';
    sub.textContent = ` ${p.memo ? '“' + p.memo + '” · ' : ''}${p.status === 'open' ? `${n} of ${p.needs || t.m} signatures` : p.status}${info && info.fee != null ? ` · fee ${doge(info.fee)}` : ''}`;
    li.append(head, document.createElement('br'), sub);
    if (p.status === 'open') {
      const row = document.createElement('div'); row.className = 'dsw-actions';
      if (!p.sigs[me]) row.appendChild(btn('Sign', () => signProposal(t, p, info)));
      if (n >= (p.needs || t.m)) row.appendChild(btn('Send', () => sendProposal(t, p)));
      row.appendChild(btn('Cancel', async () => {
        if (!confirm('Cancel this proposed payment?')) return;
        const { ts, sig } = await W.signAction(keys.spend, { action: 'treasury.cancel', treasury: t.address, proposal: p.id });
        await V.treasuryAct(t.id, 'cancel', { proposal: p.id, pub: me, ts, sig }); openTreasury(t.id);
      }, true));
      li.appendChild(row);
      if (info && info.unknown) { const w = document.createElement('p'); w.className = 'small dsw-warn'; w.textContent = 'Some coins in this payment are already spent or unknown. It may fail; propose it again.'; li.appendChild(w); }
      if (info && info.fee != null && info.fee > W.KOINU) { const w = document.createElement('p'); w.className = 'small dsw-warn bad'; w.textContent = `Warning: this payment's network fee is ${doge(info.fee)}, far above normal. Don't sign it unless you're sure.`; li.appendChild(w); }
    } else if (p.txid) { const a = document.createElement('a'); a.href = V.explorer(p.txid); a.target = '_blank'; a.rel = 'noopener'; a.className = 'small'; a.textContent = 'View payment'; li.append(' ', a); }
    ul.appendChild(li);
  }
}
function btn(text, fn, ghost = false) {
  const b = document.createElement('button'); b.type = 'button'; b.className = 'btn sm' + (ghost ? ' ghost' : ''); b.textContent = text;
  b.addEventListener('click', (e) => busy(e.target, fn)); return b;
}
async function signProposal(t, p, info) {
  if (!info) throw new Error('Can’t read this payment.');
  if (p.kind === 'move' && (!t.next || info.pays.some((x) => x.address !== t.next.address))) throw new Error('This move doesn’t go to the shared wallet’s new form. Don’t sign it.');
  if (info.unknown) throw new Error('This payment uses coins the shared wallet no longer has. Ask for a new proposal.');
  const lines = info.pays.map((x) => `${doge(x.koinu)}${fiatText(x.koinu, ' ≈ ')} to ${x.address}`).join('\n');
  if (!confirm(`Sign this payment from “${t.name}”?\n\n${lines}\nNetwork fee: ${doge(info.fee)}`)) return;
  const sigs = await W.signMultisig(p.unsigned, t.redeem, keys.spend);
  await V.treasuryAct(t.id, 'sign', { proposal: p.id, pub: W.hex(keys.spend.pub), sigs });
  await openTreasury(t.id); msg('Signed.');
}
async function sendProposal(t, p) {
  const fin = await W.finishMultisig(p.unsigned, t.redeem, p.sigs);
  await V.treasuryAct(t.id, 'send', { proposal: p.id, hex: fin.hex });
  V.labelTx(fin.txid, `${t.name}: payment`);
  await openTreasury(t.id); msg('Sent.');
}
$('#tr2-propose').addEventListener('click', (e) => busy(e.target, async () => {
  const t = tCurrent, to = await payee($('#tr2-to').value.trim());
  const koinu = W.toKoinu($('#tr2-amt').value);
  const look = V.lookalike(to);
  if (look && !confirm(`Careful: this address looks like your contact “${look.name}” but isn’t the same. Continue?`)) return;
  const built = await W.buildMultisigPayment({ redeem: t.redeem, utxos: t.coins, to: [{ address: to, koinu }] });
  const me = W.hex(keys.spend.pub);
  const { ts, sig } = await W.signAction(keys.spend, { action: 'treasury.propose', treasury: t.address, unsigned: built.hex });
  const r = await V.treasuryAct(t.id, 'propose', { unsigned: built.hex, pub: me, ts, sig, fee_koinu: String(built.fee), memo: $('#tr2-memo').value.trim() });
  const p = r.proposals[0];
  const sigs = await W.signMultisig(p.unsigned, t.redeem, keys.spend);
  await V.treasuryAct(t.id, 'sign', { proposal: p.id, pub: me, sigs });
  $('#tr2-to').value = $('#tr2-amt').value = $('#tr2-memo').value = '';
  await openTreasury(t.id); msg(t.m > 1 ? `Proposed and signed. It needs ${t.m - 1} more signature${t.m > 2 ? 's' : ''}.` : 'Proposed and signed. Send it when ready.');
}));

S.setup({ keys: () => keys, show, home, msg, doge, busy, insPrice, agreed, askAgain, own: myAddrs, gateway: main.dataset.gateway || '' });
O.setup({ keys: () => keys, show, home, msg, busy, sites: S.sites, gateways: (main.dataset.gateways || '').split(' ').filter(Boolean) });
N.setup({ keys: () => keys, show, home, msg, doge, busy, insPrice, agreed, askAgain, own: myAddrs, sites: S.sites, gateway: main.dataset.gateway || '' });
WO.setup({ keys: () => keys, show, home, msg, doge, busy, sendChain, insTo, own: myAddrs });
T.setup({ keys: () => keys, show, home, msg, doge, busy, insPrice, sendChain, checkAddress, own: myAddrs,
  sent: (id) => { $('#d-txid').textContent = id; $('#d-link').href = V.explorer(id); show('done'); } });
start();
