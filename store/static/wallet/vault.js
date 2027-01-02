// Saved wallet on this device (encrypted key files only), unlocking, and the wallet's small server API.
import * as W from './core.js';

const KEY = 'dsw.v1', ACCTS = 'dsw.accounts.v1';
export const csrf = () => document.querySelector('meta[name=csrf]')?.content || '';
const valid = (v) => v && v.spend?.type === W.BLOB_TYPE;

// ---------- accounts: several wallets on one device, each with its own keys (and passphrase) ----------
// { active, list: [{ id, name, v, passkey?, tested?, backedUp? }] }. The single-wallet format (dsw.v1) is moved in.
function book() {
  let b = null;
  try { b = JSON.parse(localStorage.getItem(ACCTS) || 'null'); } catch { b = null; }
  if (!b || !Array.isArray(b.list)) {
    b = { active: null, list: [] };
    try { const old = JSON.parse(localStorage.getItem(KEY) || 'null'); if (valid(old)) { b.list.push({ id: 'a1', name: 'My wallet', v: old }); b.active = 'a1'; } } catch { /* none */ }
  }
  b.list = b.list.filter((a) => valid(a.v));
  if (!b.list.some((a) => a.id === b.active)) b.active = b.list[0]?.id || null;
  return b;
}
function keep(b) {
  localStorage.setItem(ACCTS, JSON.stringify(b));
  const a = b.list.find((x) => x.id === b.active);
  if (a) localStorage.setItem(KEY, JSON.stringify(a.v)); else localStorage.removeItem(KEY);   // older pages still read dsw.v1
}
export const accounts = () => book().list.map(({ id, name, v, passkey, tested, backedUp }) => ({ id, name, address: v.spend.address, passkey: !!passkey, tested, backedUp }));
export const account = () => { const b = book(); return b.list.find((a) => a.id === b.active) || null; };
export function useAccount(id) { const b = book(); if (b.list.some((a) => a.id === id)) { b.active = id; keep(b); } }
export function updateAccount(fn, id = null) { const b = book(); const a = b.list.find((x) => x.id === (id || b.active)); if (a) { fn(a); keep(b); } }
export function saved() { return account()?.v || null; }
// asNew: add another account instead of replacing the active one's keys.
export function save(v, { asNew = false, name = '' } = {}) {
  const b = book();
  const a = !asNew && b.list.find((x) => x.id === b.active);
  if (a) a.v = v;
  else {
    const id = 'a' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
    b.list.push({ id, name: (name || (b.list.length ? `Wallet ${b.list.length + 1}` : 'My wallet')).slice(0, 30), v });
    b.active = id;
  }
  keep(b);
}
export function forget() { const b = book(); b.list = b.list.filter((a) => a.id !== b.active); b.active = b.list[0]?.id || null; keep(b); }

// Both keys share one passphrase. The vault is created alongside the spending key.
export async function create(pass, spendKey = null, opts = {}) {
  const spend = spendKey || await W.generateKey(), vault = await W.generateKey();
  const v = { v: 1, created: Date.now(), spend: await W.encryptKey(spend, pass), vault: await W.encryptKey(vault, pass) };
  save(v, opts);
  return { v, keys: { spend, vault } };
}

export async function unlock(pass) {
  const v = saved(); if (!v) throw new Error('No wallet on this device.');
  const spend = await W.decryptKey(v.spend, pass);
  const vault = v.vault ? await W.decryptKey(v.vault, pass) : null;
  return { spend, vault };
}

export function backupFile(v = saved()) {
  if (!v) return null;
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
  if (!r.ok || !j.ok) throw Object.assign(new Error(j.error || 'Something went wrong. Try again.'), { sent: j.sent, waiting: !!j.waiting, refused: !!j.refused });
  return j;
}
// Coins once seen holding a Doginal or Dunes are remembered on this device, so they stay protected while the indexer is away.
export async function coins(address) {
  const r = await api(`/wallet/api/coins?address=${encodeURIComponent(address)}`), was = notes().held || {}, now = {}, reserved = new Set([...(notes().reserved || []), ...nameJobs().filter((j) => !j.revealed).map((j) => `${j.commit}:1`)]);
  for (const c of r.coins) {
    const k = `${c.txid}:${c.vout}`, w = was[address]?.[k] || 0;                 // 1: Doginal, 2: Dunes
    if (c.inscriptions == null && w & 1) c.inscriptions = true;
    if (c.dunes == null && w & 2) c.dunes = true;
    const v = (c.inscriptions === true ? 1 : 0) + (c.dunes === true ? 2 : 0);
    if (v) now[k] = v;
    if (reserved.has(k)) c.reserved = true;                                       // already promised to a website or name that's still being sent
  }
  if (JSON.stringify(was[address] || {}) !== JSON.stringify(now)) note((n) => { n.held = { ...(n.held || {}), [address]: now }; });
  return r;
}
// dunes: true says "yes, this is meant to move Dunes"; the store refuses to spend coins holding them otherwise.
export async function send(hex, own, label, { dunes = false } = {}) {
  const r = await api('/wallet/api/send', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ hex, own, ...(dunes ? { dunes: true } : {}) }) });
  if (label && r.txid) labelTx(r.txid, label);
  return r;
}
// What a transaction was, remembered on this device for the activity list (the chain only knows amounts).
export function labelTx(txid, label) { note((n) => { n.labels = { ...(n.labels || {}), [txid]: label }; const k = Object.keys(n.labels); if (k.length > 500) delete n.labels[k[0]]; }); }
export const history = (addrs) => api(`/wallet/api/history?addresses=${encodeURIComponent(addrs.join(','))}`);

export function summarize(list) {
  let total = 0n, free = 0n, prot = 0n, ins = 0, dunes = 0;
  for (const c of list) { const k = BigInt(c.koinu); total += k; if (W.spendable(c)) free += k; else prot += k; if (c.inscriptions === true) ins++; if (c.dunes === true) dunes++; }
  return { total, free, prot, ins, dunes };
}

// Build, sign and send a payment from the spending key, with the server's limits checked first.
export async function pay(keys, { to, koinu, fee = null, opReturn = null, feePerKb = W.FEE_PER_KB }) {
  const c = await coins(keys.spend.address);
  const own = [keys.spend.address, keys.vault?.address].filter(Boolean);
  const built = await W.buildPayment({ key: keys.spend, utxos: c.coins, to: [{ address: to, koinu }, ...(fee ? [fee] : [])], opReturn, feePerKb });
  return { built, limits: c.limits, sentToday: c.sent_today, own };
}
export const explorer = (txid) => `https://blockchair.com/dogecoin/transaction/${txid}`;

export const doginals = (address) => api(`/wallet/api/doginals?address=${encodeURIComponent(address)}`);
export const indexer = () => api('/wallet/api/indexer');
export const myNodes = (body) => api('/wallet/api/mynodes', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
export const tokens = (address) => api(`/wallet/api/tokens?address=${encodeURIComponent(address)}`);
// DogeWorld (beta): the world's starting record, and questions to the nodes that run the world.
export const worldGenesis = () => api('/wallet/api/world/genesis');
export const world = (path) => api(`/wallet/api/world/${path}`);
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

// A website being sent: every transaction, signed, so it can carry on after a pause. Kept apart from the notes, because it's big.
const SITE = 'dsw.site.v1';
export function siteJob() { try { return JSON.parse(localStorage.getItem(SITE) || 'null'); } catch { return null; } }
export function saveSiteJob(job, reserved = null) {
  if (!job) { localStorage.removeItem(SITE); note((n) => { delete n.reserved; }); return; }
  try { localStorage.setItem(SITE, JSON.stringify(job)); if (reserved) localStorage.setItem(NOTES, JSON.stringify({ ...notes(), reserved })); }
  catch { if (reserved) { localStorage.removeItem(SITE); throw new Error('This browser has no room to keep the site while it’s sent. Make it smaller, or free some space. Nothing was sent.'); } }
}

// Names being registered or changed: two transactions, the second sent once the first is in a block.
export const nameJobs = () => notes().nameJobs || [];
export function saveNameJobs(fn) {
  const n = notes(); n.nameJobs = fn(n.nameJobs || []).slice(-30);
  try { localStorage.setItem(NOTES, JSON.stringify(n)); } catch { throw new Error('This browser has no room to remember the name while it’s sent. Free some space. Nothing was sent.'); }
}
export const siteDraft = (body) => post('/wallet/api/site-draft', body);
export const nameInfo = (name) => api(`/wallet/api/names/${encodeURIComponent(name)}`);
export const namesOn = (address) => api(`/wallet/api/names?address=${encodeURIComponent(address)}`);

export const inscribe = (hexes, own, start = 0, more = {}) => post('/wallet/api/inscribe', { hexes, own, start, ...more });

export const saveDrop = (body) => post('/wallet/api/drops', body);
export const myDrops = (body) => post('/wallet/api/drops/mine', body);
export const getDrop = (slug, code = '') => api(`/wallet/api/drops/${encodeURIComponent(slug)}${code ? `?code=${encodeURIComponent(code)}` : ''}`);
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
  const m = t.match(/^(?:dogecoin:)?([A-Za-z0-9]{25,40}|[a-z0-9-]{1,63}\.(?:doge|dogecoin))(?:\?(.*))?$/i);
  if (!m) return null;
  const q = new URLSearchParams(m[2] || '');
  const amount = q.get('amount');
  return { address: m[1], amount: amount && /^\d+(\.\d{1,8})?$/.test(amount) ? amount : null, label: (q.get('label') || q.get('message') || '').slice(0, 60) };
}

// ---------- connected sites (which sites asked this wallet to sign or pay; revoke any) ----------
const SITES = 'dsw.sites.v1';
function siteBook() { try { return { sites: {}, revoked: {}, ...JSON.parse(localStorage.getItem(SITES) || '{}') }; } catch { return { sites: {}, revoked: {} }; } }
function siteKeep(b) { try { localStorage.setItem(SITES, JSON.stringify(b)); } catch { /* storage blocked */ } }
export function sites() {
  const b = siteBook();
  return Object.entries(b.sites).map(([origin, s]) => ({ origin, ...s })).sort((x, y) => y.last - x.last);
}
export function siteUsed(origin, kind, address) {
  const b = siteBook(), s = b.sites[origin] || { first: Date.now(), kinds: {}, addresses: [] };
  s.last = Date.now(); s.kinds[kind] = (s.kinds[kind] || 0) + 1;
  if (address && !s.addresses.includes(address)) s.addresses = [...s.addresses, address].slice(-6);
  b.sites[origin] = s; delete b.revoked[origin]; siteKeep(b);
}
export const siteRevoked = (origin) => !!siteBook().revoked[origin];
export function revokeSite(origin) { const b = siteBook(); delete b.sites[origin]; b.revoked[origin] = Date.now(); siteKeep(b); }
export function allowSite(origin) { const b = siteBook(); delete b.revoked[origin]; siteKeep(b); }

// ---------- passkey / Face ID unlock ----------
// The passkey's PRF output (a secret only that passkey can produce, after Face ID / fingerprint) encrypts the
// passphrase on this device. No server is involved; the passphrase still works as before.
const b64 = (u8) => btoa(String.fromCharCode(...new Uint8Array(u8)));
const unb64 = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
export const passkeySupported = () => !!(window.PublicKeyCredential && navigator.credentials?.create);
async function prfKey(secret) {
  return crypto.subtle.importKey('raw', await crypto.subtle.digest('SHA-256', secret), { name: 'AES-GCM' }, false, ['encrypt', 'decrypt']);
}
async function prfFor(credId, salt) {
  const a = await navigator.credentials.get({ publicKey: { challenge: crypto.getRandomValues(new Uint8Array(32)), rpId: location.hostname,
    allowCredentials: [{ type: 'public-key', id: credId }], userVerification: 'required', extensions: { prf: { eval: { first: salt } } } } });
  const out = a?.getClientExtensionResults?.().prf?.results?.first;
  if (!out) throw new Error('This phone or browser can’t unlock with a passkey yet. Keep using your passphrase.');
  return new Uint8Array(out);
}
export async function enablePasskey(pass) {
  const acct = account(); if (!acct) throw new Error('No wallet on this device.');
  await unlock(pass);                                           // only the right passphrase gets stored
  const salt = crypto.getRandomValues(new Uint8Array(32));
  const cred = await navigator.credentials.create({ publicKey: {
    rp: { name: 'ÐWallet', id: location.hostname }, challenge: crypto.getRandomValues(new Uint8Array(32)),
    user: { id: crypto.getRandomValues(new Uint8Array(16)), name: `ÐWallet ${acct.name}`, displayName: `ÐWallet: ${acct.name}` },
    pubKeyCredParams: [{ type: 'public-key', alg: -7 }, { type: 'public-key', alg: -257 }],
    authenticatorSelection: { residentKey: 'preferred', userVerification: 'required' }, extensions: { prf: { eval: { first: salt } } } } });
  const credId = new Uint8Array(cred.rawId);
  let secret = cred.getClientExtensionResults?.().prf?.results?.first;
  secret = secret ? new Uint8Array(secret) : await prfFor(credId, salt);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, await prfKey(secret), new TextEncoder().encode(pass));
  updateAccount((a) => { a.passkey = { id: b64(credId), salt: b64(salt), iv: b64(iv), ct: b64(ct) }; });
}
export async function unlockWithPasskey() {
  const pk = account()?.passkey; if (!pk) throw new Error('No passkey set up for this wallet.');
  const secret = await prfFor(unb64(pk.id), unb64(pk.salt));
  let pass;
  try { pass = new TextDecoder().decode(await crypto.subtle.decrypt({ name: 'AES-GCM', iv: unb64(pk.iv) }, await prfKey(secret), unb64(pk.ct))); }
  catch { throw new Error('That passkey didn’t open this wallet. Use your passphrase.'); }
  return unlock(pass);
}
export function disablePasskey() { updateAccount((a) => { delete a.passkey; }); }

// ---------- shared wallets (multisig) ----------
// Both lists are only for whoever can sign with the key: { pub, ts, sig }.
export const treasuries = (body) => post('/wallet/api/treasuries/mine', body);
export const treasury = (id) => api(`/wallet/api/treasuries/${encodeURIComponent(id)}`);
export const createTreasury = (body) => post('/wallet/api/treasuries', body);
export const treasuryAct = (id, action, body) => post(`/wallet/api/treasuries/${encodeURIComponent(id)}/${action}`, body);
export const treasuryInvite = (body) => post('/wallet/api/treasury-invites', body);
export const paytag = (tag) => api(`/wallet/api/paytags/${encodeURIComponent(tag.replace(/^@/, '').toLowerCase())}`);
export const paytagsOf = (address) => api(`/wallet/api/paytags?address=${encodeURIComponent(address)}`);
export const paytagAct = (action, body) => post(`/wallet/api/paytags/${action}`, body);
export const sellerPayout = (body) => post('/wallet/api/seller-payout', body);
export const waiting = (body) => post('/wallet/api/treasuries/waiting', body);
export const invite = (id) => api(`/wallet/api/treasury-invites/${encodeURIComponent(id)}`);
export const inviteAct = (id, action, body) => post(`/wallet/api/treasury-invites/${encodeURIComponent(id)}/${action}`, body);
