// Saved wallet on this device (encrypted key files only), unlocking, and the wallet's small server API.
import * as W from './core.js';

const KEY = 'dsw.v1';
export const csrf = () => document.querySelector('meta[name=csrf]')?.content || '';

export function saved() {
  try { const v = JSON.parse(localStorage.getItem(KEY) || 'null'); return v && v.spend?.type === W.BLOB_TYPE ? v : null; } catch { return null; }
}
export function save(v) { localStorage.setItem(KEY, JSON.stringify(v)); }
export function forget() { localStorage.removeItem(KEY); }

// Both keys share one passphrase. The vault is created alongside the spending key.
export async function create(pass, spendKey = null) {
  const spend = spendKey || await W.generateKey(), vault = await W.generateKey();
  const v = { v: 1, created: Date.now(), spend: await W.encryptKey(spend, pass), vault: await W.encryptKey(vault, pass) };
  save(v);
  return { v, keys: { spend, vault } };
}

export async function unlock(pass) {
  const v = saved(); if (!v) throw new Error('No wallet on this device.');
  const spend = await W.decryptKey(v.spend, pass);
  const vault = v.vault ? await W.decryptKey(v.vault, pass) : null;
  return { spend, vault };
}

export function backupFile() {
  const v = saved(); if (!v) return null;
  const body = JSON.stringify({ wallet: 'ÐWallet', note: 'Encrypted with your passphrase. Keep it safe; anyone with this file AND your passphrase controls your DOGE.', ...v }, null, 2);
  return new Blob([body], { type: 'application/json' });
}

// Accepts our backup file, or a single OG Wallet / DogeKey key file.
export function parseKeyFile(text) {
  let j; try { j = JSON.parse(text); } catch { throw new Error('That file isn’t a key file.'); }
  if (j && j.spend?.type === W.BLOB_TYPE) return { spend: j.spend, vault: j.vault?.type === W.BLOB_TYPE ? j.vault : null };
  const blob = j?.blob?.type === W.BLOB_TYPE ? j.blob : j?.type === W.BLOB_TYPE ? j : null;
  if (!blob) throw new Error('That isn’t an OG Wallet / DogeKey key file.');
  return { spend: blob, vault: null };
}

async function api(path, opts = {}) {
  const r = await fetch(path, { credentials: 'same-origin', ...opts, headers: { 'X-CSRF-Token': csrf(), ...(opts.headers || {}) } });
  let j = {}; try { j = await r.json(); } catch { /* not json */ }
  if (!r.ok || !j.ok) throw Object.assign(new Error(j.error || 'Something went wrong. Try again.'), { sent: j.sent });
  return j;
}
export const coins = (address) => api(`/wallet/api/coins?address=${encodeURIComponent(address)}`);
export async function send(hex, own, label) {
  const r = await api('/wallet/api/send', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ hex, own }) });
  if (label && r.txid) labelTx(r.txid, label);
  return r;
}
// What a transaction was, remembered on this device for the activity list (the chain only knows amounts).
export function labelTx(txid, label) { note((n) => { n.labels = { ...(n.labels || {}), [txid]: label }; const k = Object.keys(n.labels); if (k.length > 500) delete n.labels[k[0]]; }); }
export const history = (addrs) => api(`/wallet/api/history?addresses=${encodeURIComponent(addrs.join(','))}`);

export function summarize(list) {
  let total = 0n, free = 0n, prot = 0n, ins = 0;
  for (const c of list) { const k = BigInt(c.koinu); total += k; if (W.spendable(c)) free += k; else prot += k; if (c.inscriptions === true) ins++; }
  return { total, free, prot, ins };
}

// Build, sign and send a payment from the spending key, with the server's limits checked first.
export async function pay(keys, { to, koinu, opReturn = null, feePerKb = W.FEE_PER_KB }) {
  const c = await coins(keys.spend.address);
  const own = [keys.spend.address, keys.vault?.address].filter(Boolean);
  const built = await W.buildPayment({ key: keys.spend, utxos: c.coins, to: [{ address: to, koinu }], opReturn, feePerKb });
  return { built, limits: c.limits, sentToday: c.sent_today, own };
}
export const explorer = (txid) => `https://blockchair.com/dogecoin/transaction/${txid}`;

export const doginals = (address) => api(`/wallet/api/doginals?address=${encodeURIComponent(address)}`);
export const listing = (id) => api(`/wallet/api/listing/${encodeURIComponent(id)}`);
const post = (path, body) => api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
export const publishListing = (body) => post('/wallet/api/listings', body);
export const hideListing = (id, body) => post(`/wallet/api/listings/${encodeURIComponent(id)}/hide`, body);

// Signed actions use canonical JSON (sorted keys), the same as the server checks.
export const action = (obj) => 'DOGE-ACTION:v1\n' + JSON.stringify(obj, Object.keys(obj).sort());

// Prep coins this wallet made for buying (they're too new for the indexer to vouch for yet).
const PREP_KEY = 'dsw.prep';
export function prepList() { try { return JSON.parse(localStorage.getItem(PREP_KEY) || '[]'); } catch { return []; } }
export function prepAdd(list) { localStorage.setItem(PREP_KEY, JSON.stringify([...new Set([...prepList(), ...list])].slice(-20))); }
export function prepFind(coins) {
  const mine = new Set(prepList());
  return coins.find((c) => BigInt(c.koinu) === W.PREP && (mine.has(`${c.txid}:${c.vout}`) || c.inscriptions === false)) || null;
}

export const placeBid = (id, hex) => post(`/wallet/api/listings/${encodeURIComponent(id)}/bid`, { hex });
export const sellerBids = (id, body) => post(`/wallet/api/listings/${encodeURIComponent(id)}/bids`, body);
export const withdrawBid = (bid, body) => post(`/wallet/api/bids/${encodeURIComponent(bid)}/withdraw`, body);
export const tradeNew = (body) => post('/wallet/api/trades', body);
export const tradeGet = (id) => api(`/wallet/api/trades/${encodeURIComponent(id)}`);
export const tradeDo = (id, what, body) => post(`/wallet/api/trades/${encodeURIComponent(id)}/${what}`, body);

// Small per-device notes: my bids (to withdraw them) and my trade rooms (to find them again).
const NOTES = 'dsw.notes.v1';
export function notes() { try { return { bids: {}, trades: [], offers: {}, ...JSON.parse(localStorage.getItem(NOTES) || '{}') }; } catch { return { bids: {}, trades: [], offers: {} }; } }
export function note(fn) { const n = notes(); fn(n); try { localStorage.setItem(NOTES, JSON.stringify(n)); } catch { /* storage blocked */ } }

export const inscribe = (hexes, own, start = 0) => post('/wallet/api/inscribe', { hexes, own, start });

export const saveDrop = (body) => post('/wallet/api/drops', body);
export const myDrops = (addr) => api(`/wallet/api/drops?creator=${encodeURIComponent(addr)}`);
export const getDrop = (slug) => api(`/wallet/api/drops/${encodeURIComponent(slug)}`);
export const dropListings = (slug, listings) => post(`/wallet/api/drops/${encodeURIComponent(slug)}/listings`, { listings });
export const cancelDrop = (slug, body) => post(`/wallet/api/drops/${encodeURIComponent(slug)}/cancel`, body);

export const studioItems = (pid, t) => api(`/wallet/api/studio/${encodeURIComponent(pid)}?t=${encodeURIComponent(t)}`);
export const studioInscribed = (pid, t, n, inscription) => post(`/wallet/api/studio/${encodeURIComponent(pid)}/inscribed`, { t, n, inscription });

export const rates = () => api('/wallet/api/rates');

// ---------- preferences (this device) ----------
const PREFS = 'dsw.prefs.v1';
export function prefs() { try { return { fiat: 'CAD', hide: false, ...JSON.parse(localStorage.getItem(PREFS) || '{}') }; } catch { return { fiat: 'CAD', hide: false }; } }
export function setPref(k, v) { const p = prefs(); p[k] = v; try { localStorage.setItem(PREFS, JSON.stringify(p)); } catch { /* storage blocked */ } return p; }

// ---------- address book ----------
export const contacts = () => notes().contacts || [];
export function saveContact(name, address) {
  note((n) => { n.contacts = [...(n.contacts || []).filter((c) => c.address !== address), { name: String(name).slice(0, 40), address }].slice(-200); });
}
export function removeContact(address) { note((n) => { n.contacts = (n.contacts || []).filter((c) => c.address !== address); }); }
// An address that starts and ends like a saved one but isn't it: the classic "address poisoning" trick.
export function lookalike(address) {
  return contacts().find((c) => c.address !== address && c.address.slice(0, 4) === address.slice(0, 4) && c.address.slice(-4) === address.slice(-4)) || null;
}
export const sentBefore = (address) => !!(notes().sentTo || {})[address];
export function markSent(address) { note((n) => { n.sentTo = { ...(n.sentTo || {}), [address]: Date.now() }; }); }

// dogecoin:ADDRESS?amount=12.5&label=...  (also plain addresses)
export function parsePayUri(text) {
  const t = String(text || '').trim();
  const m = t.match(/^(?:dogecoin:)?([A-Za-z0-9]{25,40})(?:\?(.*))?$/i);
  if (!m) return null;
  const q = new URLSearchParams(m[2] || '');
  const amount = q.get('amount');
  return { address: m[1], amount: amount && /^\d+(\.\d{1,8})?$/.test(amount) ? amount : null, label: (q.get('label') || q.get('message') || '').slice(0, 60) };
}
