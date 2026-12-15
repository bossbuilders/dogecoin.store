// ÐWallet app (wallet.dogecoin.store/wallet/). Keys stay in memory only while unlocked.
import * as W from './core.js';
import * as V from './vault.js';

const $ = (s) => document.querySelector(s);
const main = $('#main');
const views = ['insecure', 'closed', 'setup', 'backup', 'unlock', 'home', 'send', 'confirm', 'done', 'doginal', 'buy', 'bids', 'trade', 'inscribe', 'drop', 'history', 'sign'];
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
  listTrades();
  loadActivity(5).catch(() => {});
  listDrops().catch(() => {});
  $('#h-ins-pending').classList.toggle('hidden', !V.notes().inscribing);
  $('#v-addr').textContent = keys.vault?.address || '—';
  $('#h-bal').textContent = $('#v-bal').textContent = '…'; $('#h-prot').textContent = $('#v-ins').textContent = '';
  const max = BigInt(main.dataset.max || 0), daily = BigInt(main.dataset.daily || 0);
  $('#h-limits').textContent = [max ? `Up to ${doge(max)} per payment` : '', daily ? `${doge(daily)} per day` : ''].filter(Boolean).join(' · ')
    + (main.dataset.indexer === '1' ? '' : ' · Doginal check is in safe mode: coins under Ð 1 are kept aside.');
  try {
    const s = V.summarize((await V.coins(keys.spend.address)).coins);
    $('#h-bal').textContent = doge(s.free);
    showFiat('#h-fiat', s.total);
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
  const link = V.parsePayUri($('#s-to').value); if (link) { $('#s-to').value = link.address; if (link.amount && !$('#s-amt').value) $('#s-amt').value = link.amount; }
  const to = $('#s-to').value.trim();
  if (!(await W.isAddress(to))) throw new Error('That isn’t a Dogecoin address.');
  if (to === keys.spend.address) throw new Error('That’s this wallet’s own address.');
  const koinu = W.toKoinu($('#s-amt').value);
  const p = await V.pay(keys, { to, koinu, feePerKb: BigInt($('#s-fee').value) });
  const max = BigInt(p.limits.max_send_koinu || 0), daily = BigInt(p.limits.daily_koinu || 0);
  if (max && koinu > max) throw new Error(`Payments are limited to ${doge(max)} for now.`);
  if (daily && BigInt(p.sentToday) + koinu > daily) throw new Error(`Daily limit: ${doge(daily)}.`);
  pending = p;
  $('#cf-sum').innerHTML = '';
  const who = V.contacts().find((c) => c.address === to);
  const look = V.lookalike(to);
  const warn = look ? `Careful: this address looks like your contact “${look.name}” but it is NOT the same. Scammers send tiny amounts from look-alike addresses hoping you copy the wrong one.`
    : !who && !V.sentBefore(to) ? 'You haven’t sent to this address before. Check every character.' : '';
  $('#cf-warn').textContent = warn; $('#cf-warn').classList.toggle('hidden', !warn); $('#cf-warn').classList.toggle('bad', !!look);
  for (const [k, v] of [['To', who ? `${who.name} (${to})` : to], ['Amount', doge(koinu) + fiatText(koinu, ' ≈ ')], ['Network fee', doge(p.built.fee) + fiatText(p.built.fee, ' ≈ ')], ['Total', doge(koinu + p.built.fee) + fiatText(koinu + p.built.fee, ' ≈ ')]]) {
    const dt = document.createElement('dt'); dt.textContent = k; const dd = document.createElement('dd'); dd.textContent = v; $('#cf-sum').append(dt, dd);
  }
  show('confirm');
}));
$('#cf-back').addEventListener('click', () => { pending = null; show('send'); });
$('#cf-go').addEventListener('click', (e) => busy(e.target, async () => {
  if (!pending) return;
  const r = await V.send(pending.built.hex, pending.own, 'Sent DOGE');
  const to = $('#s-to').value.trim();
  V.markSent(to);
  pending = null; $('#s-to').value = $('#s-amt').value = '';
  if (!V.contacts().some((c) => c.address === to)) { const name = prompt('Save this address as a contact? Type a name, or leave empty.'); if (name && name.trim()) V.saveContact(name.trim(), to); }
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
  const t = location.hash.match(/^#trade=([\w-]{6,40})$/);
  if (t) return openTrade(t[1] === 'new' ? null : t[1]);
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
  if (!confirm(`Send this Doginal to ${to}? Network fee ${doge(p.fee)}. This can't be undone.`)) return;
  const r = await V.send(p.hex, [keys.spend.address, keys.vault?.address].filter(Boolean), to === keys.vault?.address ? 'Moved a Doginal to the vault' : 'Sent a Doginal');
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
  current.listing = null; openDoginal(current); msg('Listing hidden.');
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
  const need = dogeK + W.KOINU / 10n;                                // what I give plus room for my half of the network fee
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
  const tx = await W.buildTrade(r.a_offer, r.b_offer);               // my own copy of what we agreed
  if (r.tx_hex) {
    if (W.stripScripts(r.tx_hex) !== W.hex(W.serialize(tx))) throw new Error('Their signed transaction isn’t the agreed trade. Don’t sign.');
    const t = W.parseTx(r.tx_hex); t.vin.forEach((v, i) => { v.address = tx.vin[i].address; });
    const full = await W.signTrade(t, keyList);
    if (!confirm('Sign and send the trade? This can’t be undone.')) return;
    const s = await V.send(full, myAddrs(), 'Trade');
    $('#d-txid').textContent = s.txid; $('#d-link').href = V.explorer(s.txid); show('done'); return;
  }
  const half = await W.signTrade(tx, keyList);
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
const INS_TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp', 'image/svg+xml', 'text/plain', 'application/json', 'model/gltf-binary'];
let insJobs = [];
$('#h-inscribe').addEventListener('click', () => { insJobs = []; $('#in-files').value = ''; $('#in-text').value = ''; $('#in-sum').innerHTML = ''; $('#in-preview').innerHTML = ''; $('#in-done').innerHTML = ''; show('inscribe'); });
$('#in-back').addEventListener('click', () => { show('home'); home(); });
function insSummary() {
  $('#in-sum').innerHTML = ''; $('#in-preview').innerHTML = '';
  const bytes = insJobs.reduce((a, j) => a + j.data.length, 0);
  const est = insJobs.reduce((a, j) => a + W.feeFor(Math.ceil(j.data.length * 1.08) + 500 * (Math.ceil(j.data.length / 1400) + 1)) + W.INSCRIBE.coin, 0n);
  for (const [k, v] of [['Doginals', String(insJobs.length)], ['Size', `${(bytes / 1000).toFixed(1)} KB`], ['Cost (about)', doge(est)], ['Goes to', keys.vault ? 'Your vault' : 'Your spending address']]) {
    const dt = document.createElement('dt'); dt.textContent = k; const dd = document.createElement('dd'); dd.textContent = v; $('#in-sum').append(dt, dd);
  }
  for (const j of insJobs.slice(0, 60)) {
    const b = document.createElement('button'); b.type = 'button';
    if (j.type.startsWith('image/') && j.type !== 'image/svg+xml') b.append(Object.assign(document.createElement('img'), { src: URL.createObjectURL(new Blob([j.data], { type: j.type })), alt: j.name }));
    else b.append(Object.assign(document.createElement('span'), { textContent: j.name }));
    $('#in-preview').appendChild(b);
  }
}
$('#in-files').addEventListener('change', async (e) => {
  insJobs = [];
  for (const f of [...e.target.files].slice(0, 20)) {
    const type = f.type || (f.name.endsWith('.glb') ? 'model/gltf-binary' : '');
    if (!INS_TYPES.includes(type)) { msg(`${f.name}: that file type can't be inscribed here.`, true); continue; }
    if (f.size > W.INSCRIBE.maxBytes) { msg(`${f.name} is over 30 KB. Make it smaller first.`, true); continue; }
    insJobs.push({ name: f.name, type, data: new Uint8Array(await f.arrayBuffer()) });
  }
  insSummary();
});
$('#in-text').addEventListener('input', () => {
  const t = $('#in-text').value;
  insJobs = t.trim() ? [{ name: 'text', type: $('#in-type').value, data: new TextEncoder().encode(t) }] : [];
  insSummary();
});
async function sendChain(job) {
  try {
    const r = await V.inscribe(job.hexes, myAddrs(), job.sent || 0);
    (r.txids || []).forEach((t, i) => V.labelTx(t, i === r.txids.length - 1 ? `Inscribed ${job.name || 'a Doginal'}` : 'Inscription (part)'));
    V.note((n) => { delete n.inscribing; });
    return r.id;
  } catch (e) {
    job.sent = e.sent ?? job.sent; V.note((n) => { n.inscribing = job; });   // "Finish the last inscription" resumes here
    throw e;
  }
}
$('#in-go').addEventListener('click', (e) => busy(e.target, async () => {
  if (!insJobs.length) throw new Error('Pick a file or write some text first.');
  if (insJobs.some((j) => j.type === 'application/json')) for (const j of insJobs.filter((x) => x.type === 'application/json')) JSON.parse(new TextDecoder().decode(j.data));
  const c = await V.coins(keys.spend.address);
  let coins = c.coins;
  const built = [];
  for (const j of insJobs) {                    // each Doginal is paid from different coins, so the chains don't stack up
    const r = await W.buildInscription({ key: keys.spend, utxos: coins, to: keys.vault?.address || keys.spend.address, contentType: j.type, data: j.data });
    const check = W.readInscription(r.hexes);
    if (W.hex(check.data) !== W.hex(j.data)) throw new Error('Self-check failed. Nothing was sent.');
    const used = new Set(r.hexes.map((h) => W.parseTx(h)).flatMap((t) => t.vin.map((v) => `${v.txid}:${v.vout}`)));
    coins = coins.filter((u) => !used.has(`${u.txid}:${u.vout}`));
    built.push({ ...j, ...r });
  }
  const total = built.reduce((a, b) => a + b.total, 0n);
  if (!confirm(`Inscribe ${built.length} Doginal${built.length === 1 ? '' : 's'} for ${doge(total)} in total? This is permanent and public.`)) return;
  for (const b of built) {
    const job = { hexes: b.hexes, sent: 0, id: b.id, name: b.name };
    V.note((n) => { n.inscribing = job; });
    const id = await sendChain(job);
    if (b.studio) await V.studioInscribed(b.studio.pid, b.studio.t, b.studio.n, id).catch(() => {});
    const li = document.createElement('li'); li.textContent = `${b.name}: ${id.slice(0, 12)}…`;
    $('#in-done').appendChild(li);
  }
  msg('Done. Your new Doginals show in your vault once the indexer sees them (usually a minute or two).');
}));
$('#h-ins-resume').addEventListener('click', (e) => busy(e.target, async () => {
  const job = V.notes().inscribing; if (!job) return;
  const id = await sendChain(job);
  msg(`Finished: ${id.slice(0, 12)}…`); home();
}));

// ---------- land parcels and coin splitting (inscribe view) ----------
$('#in-land').addEventListener('click', () => {
  const w = Math.round(+$('#in-w').value), h = Math.round(+$('#in-h').value), city = $('#in-city').value.trim().toLowerCase().replace(/[^a-z0-9-]/g, '-');
  if (!(w > 0 && h > 0 && w * h <= 1000) || !city) { msg('Pick a city name and a grid of up to 1,000 parcels.', true); return; }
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
  const { drops } = await V.myDrops(creatorKey().address);
  for (const d of drops) {
    const li = document.createElement('li'); const t = document.createElement('span');
    t.textContent = `${d.name} · ${d.phase} · ${d.sold}/${d.supply}`;
    const b = document.createElement('button'); b.type = 'button'; b.className = 'btn sm ghost'; b.textContent = 'Open';
    b.addEventListener('click', () => openDrop(d.slug)); li.append(t, b); ul.appendChild(li);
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
async function openDrop(slug) {
  show('drop'); editing = null; dropPicked = new Set();
  if (!dgItems.length) await loadDoginals().catch(() => {});
  if (slug) {
    editing = (await V.getDrop(slug)).drop;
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
  const v = $('#dr-view'); v.classList.toggle('hidden', !editing); if (editing) v.href = `${storeOrigin}/drops/${editing.slug}${editing.status === 'draft' ? '?preview=1' : ''}`;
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
  await openDrop(r.drop.slug); msg('Saved.');
}));
$('#dr-live').addEventListener('click', (e) => busy(e.target, async () => {
  const d = (await V.getDrop(editing.slug)).drop;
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
  await openDrop(d.slug); msg('Live. Share the drop page.');
}));
$('#dr-cancel').addEventListener('click', (e) => busy(e.target, async () => {
  if (!confirm('Cancel this drop? Its listings are taken down; your Doginals stay in your wallet.')) return;
  const k = creatorKey();
  const { ts, sig } = await W.signAction(k, { action: 'drop.cancel', slug: editing.slug });
  await V.cancelDrop(editing.slug, { creator: k.address, ts, sig });
  await openDrop(editing.slug);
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

start();
