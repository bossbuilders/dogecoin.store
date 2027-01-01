// ÐWallet core: keys, addresses, message signing and transactions for Dogecoin mainnet.
// Non-custodial: everything here runs in the browser on wallet.dogecoin.store. Private keys never leave this code.
// Built from BossOS's DogeKey (same key file format, so OG Wallet keys import with their passphrase).
import * as secp from './vendor/noble-secp256k1.esm.js';
import { ripemd160 } from './vendor/ripemd160.js';

const subtle = globalThis.crypto.subtle;
// noble signs with RFC 6979 nonces; give it Web Crypto HMAC so it works the same everywhere
secp.utils.hmacSha256 = async (key, ...msgs) => {
  const k = await subtle.importKey('raw', key, { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  return new Uint8Array(await subtle.sign('HMAC', k, concat(...msgs)));
};

export const NET = { p2pkh: 0x1e, p2sh: 0x16, wif: 0x9e };
export const KOINU = 100_000_000n;
export const FEE_PER_KB = 1_000_000n;          // 0.01 DOGE per kB: Dogecoin Core's recommended relay fee
export const DUST = 1_000_000n;                // 0.01 DOGE: smallest payment we make; smaller change goes to the fee
export const BLOB_TYPE = 'dogekey.pbkdf2.aesgcm.v1';
export const KDF_ITER = 250000;

// ---------- bytes ----------
export const hex = (u8) => Array.from(u8, (b) => b.toString(16).padStart(2, '0')).join('');
export const unhex = (h) => {
  if (typeof h !== 'string' || h.length % 2 || /[^0-9a-f]/i.test(h)) throw new Error('bad hex');
  return new Uint8Array(h.match(/../g)?.map((x) => parseInt(x, 16)) || []);
};
export function concat(...parts) {
  const n = parts.reduce((a, p) => a + p.length, 0), out = new Uint8Array(n);
  let o = 0; for (const p of parts) { out.set(p, o); o += p.length; }
  return out;
}
export const sha256 = async (b) => new Uint8Array(await subtle.digest('SHA-256', b));
export const sha256d = async (b) => sha256(await sha256(b));
export const hash160 = async (b) => ripemd160(await sha256(b));
const eq = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);

// ---------- base58check ----------
const ALPHA = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz';
export function b58encode(buf) {
  let x = 0n; for (const b of buf) x = (x << 8n) | BigInt(b);
  let out = ''; while (x > 0n) { out = ALPHA[Number(x % 58n)] + out; x /= 58n; }
  for (const b of buf) { if (b === 0) out = '1' + out; else break; }
  return out;
}
export function b58decode(s) {
  let x = 0n;
  for (const ch of s) { const v = ALPHA.indexOf(ch); if (v < 0) throw new Error('bad base58'); x = x * 58n + BigInt(v); }
  const bytes = []; while (x > 0n) { bytes.unshift(Number(x & 255n)); x >>= 8n; }
  let lead = 0; for (const ch of s) { if (ch === '1') lead++; else break; }
  return new Uint8Array([...Array(lead).fill(0), ...bytes]);
}
export async function b58check(payload) { return b58encode(concat(payload, (await sha256d(payload)).slice(0, 4))); }
export async function b58checkDecode(s) {
  const full = b58decode(String(s).trim());
  if (full.length < 5) throw new Error('too short');
  const payload = full.slice(0, -4);
  if (!eq((await sha256d(payload)).slice(0, 4), full.slice(-4))) throw new Error('bad checksum');
  return payload;
}

// ---------- keys & addresses ----------
export async function addressFromPub(pub) { return b58check(concat([NET.p2pkh], await hash160(pub))); }

export async function decodeAddress(addr) {
  const p = await b58checkDecode(addr);
  if (p.length !== 21) throw new Error('not a Dogecoin address');
  if (p[0] === NET.p2pkh) return { type: 'p2pkh', h160: p.slice(1) };
  if (p[0] === NET.p2sh) return { type: 'p2sh', h160: p.slice(1) };
  throw new Error('not a Dogecoin mainnet address');
}
export async function isAddress(addr) { try { await decodeAddress(addr); return true; } catch { return false; } }

export async function wifEncode(priv, compressed = true) {
  return b58check(concat([NET.wif], priv, compressed ? [1] : []));
}
export async function wifDecode(wif) {
  const p = await b58checkDecode(wif);
  if (p[0] !== NET.wif) throw new Error('Not a Dogecoin private key (WIF)');
  if (p.length === 34 && p[33] === 1) return { priv: p.slice(1, 33), compressed: true };
  if (p.length === 33) return { priv: p.slice(1, 33), compressed: false };
  throw new Error('Invalid private key length');
}

export async function keyFromWIF(wif) {
  const { priv, compressed } = await wifDecode(wif);
  if (!secp.utils.isValidPrivateKey(priv)) throw new Error('Invalid private key');
  const pub = secp.getPublicKey(priv, compressed);
  return { priv, pub, compressed, address: await addressFromPub(pub), wif: String(wif).trim() };
}

export async function generateKey() {
  let priv;
  do { priv = globalThis.crypto.getRandomValues(new Uint8Array(32)); } while (!secp.utils.isValidPrivateKey(priv));
  return keyFromWIF(await wifEncode(priv, true));
}

// Same file format as OG Wallet (DogeKey): PBKDF2-SHA256 (250k) + AES-256-GCM over the WIF text.
async function aesKey(pass, salt, iter, use) {
  const km = await subtle.importKey('raw', new TextEncoder().encode(pass), { name: 'PBKDF2' }, false, ['deriveKey']);
  return subtle.deriveKey({ name: 'PBKDF2', salt, iterations: iter, hash: 'SHA-256' }, km, { name: 'AES-GCM', length: 256 }, false, [use]);
}
export async function encryptKey(key, pass) {
  if (typeof pass !== 'string' || pass.length < 8) throw new Error('Use a passphrase of at least 8 characters.');
  const salt = globalThis.crypto.getRandomValues(new Uint8Array(16)), iv = globalThis.crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await subtle.encrypt({ name: 'AES-GCM', iv }, await aesKey(pass, salt, KDF_ITER, 'encrypt'), new TextEncoder().encode(key.wif)));
  return { type: BLOB_TYPE, kdf: 'PBKDF2-SHA256', iter: KDF_ITER, salt: hex(salt), iv: hex(iv), ct: hex(ct), address: key.address };
}
export async function decryptKey(blob, pass) {
  if (!blob || blob.type !== BLOB_TYPE) throw new Error('This is not a DogeKey / OG Wallet key file.');
  const iter = Number(blob.iter || KDF_ITER);
  if (!(iter >= 100000 && iter <= 5000000)) throw new Error('Unsupported key file.');
  let wif;
  try {
    const pt = await subtle.decrypt({ name: 'AES-GCM', iv: unhex(blob.iv) }, await aesKey(pass, unhex(blob.salt), iter, 'decrypt'), unhex(blob.ct));
    wif = new TextDecoder().decode(pt).trim();
  } catch { throw new Error('Wrong passphrase.'); }
  const key = await keyFromWIF(wif);
  if (blob.address && key.address !== String(blob.address).trim()) throw new Error('Key file is damaged: the address does not match the key.');
  return key;
}

// ---------- signed messages (same as Dogecoin Core / OG Wallet / BossOS) ----------
function varint(n) {
  n = Number(n);
  if (n < 0xfd) return new Uint8Array([n]);
  if (n <= 0xffff) return new Uint8Array([0xfd, n & 255, n >> 8]);
  const b = new Uint8Array(5); b[0] = 0xfe; new DataView(b.buffer).setUint32(1, n, true); return b;
}
export async function messageHash(message) {
  const p = new TextEncoder().encode('Dogecoin Signed Message:\n'), m = new TextEncoder().encode(message);
  return sha256d(concat(varint(p.length), p, varint(m.length), m));
}
export async function signMessage(key, message) {
  const [sig, recid] = await secp.sign(await messageHash(message), key.priv, { recovered: true, der: false, canonical: true });
  const out = concat([27 + recid + (key.compressed ? 4 : 0)], sig);
  return btoa(String.fromCharCode(...out));
}
export async function verifyMessage(address, message, b64) {
  const raw = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  if (raw.length !== 65 || raw[0] < 27 || raw[0] > 34) return false;
  const compressed = raw[0] >= 31, recid = (raw[0] - 27) & 3;
  const h = await messageHash(message);
  const pub = secp.recoverPublicKey(h, raw.slice(1), recid, compressed);
  return !!pub && (await addressFromPub(pub)) === address;
}

// ---------- scripts ----------
export const p2pkhScript = (h160) => concat([0x76, 0xa9, 0x14], h160, [0x88, 0xac]);
export const p2shScript = (h160) => concat([0xa9, 0x14], h160, [0x87]);
export async function scriptFor(address) {
  const a = await decodeAddress(address);
  return a.type === 'p2pkh' ? p2pkhScript(a.h160) : p2shScript(a.h160);
}
export function opReturnScript(data) {
  if (data.length > 80) throw new Error('OP_RETURN data is limited to 80 bytes');
  return concat([0x6a], data.length < 0x4c ? [data.length] : [0x4c, data.length], data);
}
function push(data) {
  if (data.length < 0x4c) return concat([data.length], data);
  if (data.length <= 0xff) return concat([0x4c, data.length], data);
  return concat([0x4d, data.length & 255, data.length >> 8], data);
}

// ---------- transactions (legacy, P2PKH inputs) ----------
const u32 = (n) => { const b = new Uint8Array(4); new DataView(b.buffer).setUint32(0, n >>> 0, true); return b; };
const u64 = (n) => { const b = new Uint8Array(8); new DataView(b.buffer).setBigUint64(0, BigInt.asUintN(64, BigInt(n)), true); return b; };
const txidBytes = (txid) => { if (!/^[0-9a-f]{64}$/i.test(txid)) throw new Error('bad txid'); return unhex(txid).reverse(); };

export function serialize(tx) {
  const parts = [u32(tx.version ?? 1), varint(tx.vin.length)];
  for (const i of tx.vin) parts.push(txidBytes(i.txid), u32(i.vout), varint(i.script.length), i.script, u32(i.sequence ?? 0xffffffff));
  parts.push(varint(tx.vout.length));
  for (const o of tx.vout) parts.push(u64(o.value), varint(o.script.length), o.script);
  parts.push(u32(tx.locktime ?? 0));
  return concat(...parts);
}
export async function txid(raw) { return hex((await sha256d(raw)).reverse()); }

export const SIGHASH = { ALL: 0x01, SINGLE_ANYONECANPAY: 0x83 };

// Legacy signature hash (pre-segwit, which is what Dogecoin uses).
export async function sighash(tx, i, prevScript, type = SIGHASH.ALL) {
  const anyone = (type & 0x80) !== 0, base = type & 0x1f;
  let vin = tx.vin.map((x, k) => ({ ...x, script: k === i ? prevScript : new Uint8Array(0) }));
  let vout = tx.vout;
  if (base === 0x03) {                                  // SINGLE: only the output at the same index is signed
    if (i >= tx.vout.length) throw new Error('SIGHASH_SINGLE needs an output at the same index');
    vout = tx.vout.slice(0, i + 1).map((o, k) => (k === i ? o : { value: -1n, script: new Uint8Array(0) }));
    vin = vin.map((x, k) => (k === i ? x : { ...x, sequence: 0 }));
  } else if (base !== 0x01) throw new Error('unsupported sighash');
  if (anyone) vin = [vin[i]];
  return sha256d(concat(serialize({ ...tx, vin, vout }), u32(type)));
}

export async function signInput(tx, i, key, type = SIGHASH.ALL) {
  const prev = p2pkhScript(await hash160(key.pub));
  const h = await sighash(tx, i, prev, type);
  const der = await secp.sign(h, key.priv, { canonical: true, der: true });
  if (!secp.verify(der, h, key.pub, { strict: true })) throw new Error('signature check failed');
  tx.vin[i].script = concat(push(concat(der, [type])), push(key.pub));
  return tx;
}

export const estimateSize = (nIn, outs) => 10 + nIn * 148 + outs.reduce((a, s) => a + 9 + s.length, 0);
export const feeFor = (bytes, perKb = FEE_PER_KB) => (BigInt(bytes) * perKb + 999n) / 1000n;

// What nodes ask before they pass a transaction on (Dogecoin Core 1.14.6 and later, dogecoin-fees.cpp): a tenth of the
// recommended rate, plus 0.01 DOGE for every output under 0.01 DOGE. Doginals and Dunes travel on such small coins, so a small
// transaction that makes one has to pay more than the usual rate, or it would never travel.
export const relayFee = (bytes, small, perKb = FEE_PER_KB) => {
  const usual = feeFor(bytes, perKb), least = feeFor(bytes, 110_000n) + DUST * BigInt(small);
  return usual > least ? usual : least;
};
const smallOuts = (vout) => vout.filter((o) => o.value < DUST && o.script[0] !== 0x6a).length;      // a message (OP_RETURN) holds no coin

// Coins that might carry a Doginal are never spent. A coin is only spendable when the indexer said it carries
// nothing, or (indexer unavailable) when it is large enough that it can't be an inscription coin.
export const SAFE_UNKNOWN_MIN = KOINU;         // 1 DOGE
export function spendable(u) {
  if (u.inscriptions === true || u.dunes === true || u.disputed || u.reserved) return false;   // Dunes tokens would go to whoever is paid
  if (u.inscriptions === false && u.dunes !== null) return true;
  return BigInt(u.koinu) >= SAFE_UNKNOWN_MIN;                                // null: nobody could tell
}

// Build and sign a payment from one key. utxos: [{txid, vout, koinu, inscriptions}]. to: [{address, koinu}].
export async function buildPayment({ key, utxos, to = [], opReturn = null, changeAddress = null, feePerKb = FEE_PER_KB }) {
  if (!to.length && !opReturn) throw new Error('Nothing to send');
  const outs = [];
  for (const t of to) {
    const v = BigInt(t.koinu);
    if (v < DUST) throw new Error('Amounts under 0.01 DOGE can’t be sent');
    outs.push({ value: v, script: await scriptFor(t.address), address: t.address });
  }
  if (opReturn) outs.push({ value: 0n, script: opReturnScript(typeof opReturn === 'string' ? new TextEncoder().encode(opReturn) : opReturn) });
  const need = outs.reduce((a, o) => a + o.value, 0n);
  const coins = utxos.filter(spendable).map((u) => ({ ...u, v: BigInt(u.koinu) })).sort((a, b) => (b.v > a.v ? 1 : b.v < a.v ? -1 : 0));
  const changeScript = await scriptFor(changeAddress || key.address);
  const picked = []; let have = 0n, fee = 0n, change = 0n;
  for (const c of coins) {
    picked.push(c); have += c.v;
    fee = feeFor(estimateSize(picked.length, [...outs.map((o) => o.script), changeScript]), feePerKb);
    if (have >= need + fee) break;
  }
  if (have < need + fee) {
    const locked = utxos.filter((u) => !spendable(u)).length;
    throw new Error('Not enough spendable DOGE' + (locked ? ` (${locked} coin${locked > 1 ? 's are' : ' is'} protected because ${locked > 1 ? 'they' : 'it'} may hold a Doginal or tokens)` : ''));
  }
  change = have - need - fee;
  const vout = outs.map(({ value, script }) => ({ value, script }));
  if (change >= DUST) vout.push({ value: change, script: changeScript });
  else { fee += change; change = 0n; }
  const tx = { version: 1, locktime: 0, vin: picked.map((c) => ({ txid: c.txid, vout: c.vout, script: new Uint8Array(0), sequence: 0xffffffff })), vout };
  for (let i = 0; i < tx.vin.length; i++) await signInput(tx, i, key);
  const raw = serialize(tx);
  return { hex: hex(raw), txid: await txid(raw), fee, change, sent: need, inputs: picked.length, size: raw.length };
}

// Read a raw transaction (for showing what was signed, and for tests).
export function parseTx(h) {
  const b = unhex(h); let o = 0;
  const dv = new DataView(b.buffer);
  const rd = (n) => { const s = b.slice(o, o + n); o += n; if (s.length !== n) throw new Error('truncated'); return s; };
  const r32 = () => { const v = dv.getUint32(o, true); o += 4; return v; };
  const rv = () => { const f = b[o++]; if (f < 0xfd) return f; if (f === 0xfd) { const v = dv.getUint16(o, true); o += 2; return v; } if (f === 0xfe) return r32(); throw new Error('too big'); };
  const version = r32(), vin = [], vout = [];
  for (let n = rv(); n > 0; n--) vin.push({ txid: hex(rd(32).reverse()), vout: r32(), script: rd(rv()), sequence: r32() });
  for (let n = rv(); n > 0; n--) { const value = dv.getBigUint64(o, true); o += 8; vout.push({ value, script: rd(rv()) }); }
  const locktime = r32();
  if (o !== b.length) throw new Error('trailing bytes');
  return { version, vin, vout, locktime };
}
export async function addressOfScript(s) {
  if (s.length === 25 && s[0] === 0x76 && s[1] === 0xa9 && s[2] === 0x14 && s[23] === 0x88 && s[24] === 0xac) return b58check(concat([NET.p2pkh], s.slice(3, 23)));
  if (s.length === 23 && s[0] === 0xa9 && s[1] === 0x14 && s[22] === 0x87) return b58check(concat([NET.p2sh], s.slice(2, 22)));
  return null;
}

export const toKoinu = (doge) => {
  const m = String(doge).trim().match(/^(\d{1,11})(?:\.(\d{0,8}))?$/);
  if (!m) throw new Error('Enter an amount like 12.5');
  return BigInt(m[1]) * KOINU + BigInt((m[2] || '').padEnd(8, '0') || '0');
};
export const fromKoinu = (k) => { k = BigInt(k); const w = k / KOINU, f = (k % KOINU).toString().padStart(8, '0').replace(/0+$/, ''); return f ? `${w}.${f}` : `${w}`; };

// ---------- Doginals ----------
// A Doginal lives on one coin (usually 0.001 DOGE). Moving it means spending exactly that coin as the FIRST input into a
// FIRST output of the same value, so every shibe on it (and the Doginal) lands there. Fees come from separate DOGE coins.
export const INS_MIN = 100_000n;               // 0.001 DOGE: Dogecoin's hard dust limit, the usual Doginal coin size
export const PREP = 1_000_000n;                // 0.01 DOGE: the buyer's small "prep" coin placed first in a purchase

async function pickFees(utxos, need, sizeOf, feePerKb, exclude = new Set(), costOf = null) {   // costOf(coins): instead of a size
  const coins = utxos.filter((u) => spendable(u) && !exclude.has(`${u.txid}:${u.vout}`))
    .map((u) => ({ ...u, v: BigInt(u.koinu) })).sort((a, b) => (b.v > a.v ? 1 : b.v < a.v ? -1 : 0));
  const picked = []; let have = 0n, fee = 0n;
  for (const c of coins) {
    picked.push(c); have += c.v; fee = costOf ? costOf(picked.length) : feeFor(sizeOf(picked.length), feePerKb);
    if (have >= need + fee) return { picked, have, fee };
  }
  throw new Error('Not enough spendable DOGE for this (fees and prices are paid from your spending balance).');
}

// Send one Doginal coin to `to`. insKey owns the Doginal's coin; payKey + payUtxos pay the network fee.
export async function buildDoginalSend({ insKey, ins, payKey, payUtxos, to, feePerKb = FEE_PER_KB }) {
  const v = BigInt(ins.koinu);
  if (v < INS_MIN) throw new Error('That coin is below the dust limit.');
  const toScript = await scriptFor(to), change = await scriptFor(payKey.address);
  const { picked, have, fee } = await pickFees(payUtxos, 0n, null, feePerKb, new Set([`${ins.txid}:${ins.vout}`]),
    (n) => relayFee(estimateSize(1 + n, [toScript, change]), v < DUST ? 1 : 0, feePerKb));
  const vout = [{ value: v, script: toScript }];
  let left = have - fee;
  if (left >= DUST) vout.push({ value: left, script: change }); else left = 0n;
  const tx = { version: 1, locktime: 0, vin: [{ txid: ins.txid, vout: ins.vout, script: new Uint8Array(0) },
    ...picked.map((c) => ({ txid: c.txid, vout: c.vout, script: new Uint8Array(0) }))], vout };
  await signInput(tx, 0, insKey);
  for (let i = 1; i < tx.vin.length; i++) await signInput(tx, i, payKey);
  const raw = serialize(tx);
  return { hex: hex(raw), txid: await txid(raw), fee: have - left };
}

// Seller: sign "this Doginal for `price`" (SIGHASH_SINGLE|ANYONECANPAY on input 1 ↔ output 1).
export async function signListing({ key, ins, price }) {
  const prev = p2pkhScript(await hash160(key.pub));
  const tx = { version: 1, locktime: 0, vin: [{ txid: '00'.repeat(32), vout: 0, script: new Uint8Array(0) }, { txid: ins.txid, vout: ins.vout, script: new Uint8Array(0) }],
    vout: [{ value: 0n, script: new Uint8Array(0) }, { value: BigInt(price), script: prev }] };
  await signInput(tx, 1, key, SIGHASH.SINGLE_ANYONECANPAY);
  return hex(tx.vin[1].script);
}

// Check a seller's listing signature before paying for it.
export async function verifyListing(listing) {
  const ss = unhex(listing.script_sig), n = ss[0], sigT = ss.slice(1, 1 + n), pub = ss.slice(2 + n, 2 + n + ss[1 + n]);
  if (sigT[sigT.length - 1] !== SIGHASH.SINGLE_ANYONECANPAY) return false;
  if ((await addressFromPub(pub)) !== listing.seller) return false;
  const [txidS, voutS] = listing.outpoint.split(':');
  const prev = p2pkhScript(await hash160(pub));
  const tx = { version: 1, locktime: 0, vin: [{ txid: '00'.repeat(32), vout: 0, script: new Uint8Array(0) }, { txid: txidS, vout: Number(voutS), script: prev }],
    vout: [{ value: 0n, script: new Uint8Array(0) }, { value: BigInt(listing.price_koinu), script: prev }] };
  const h = await sighash(tx, 1, prev, SIGHASH.SINGLE_ANYONECANPAY);
  return secp.verify(sigT.slice(0, -1), h, pub);
}

// Buyer: one-time prep: two small coins that go first in purchases (one is used, a new one is made each time).
export async function buildPrep({ key, utxos, count = 2, feePerKb = FEE_PER_KB }) {
  const out = await scriptFor(key.address);
  const outs = Array.from({ length: count }, () => out);
  const { picked, have, fee } = await pickFees(utxos, PREP * BigInt(count), (n) => estimateSize(n, [...outs, out]), feePerKb);
  const vout = outs.map((script) => ({ value: PREP, script }));
  const left = have - fee - PREP * BigInt(count);
  if (left >= DUST) vout.push({ value: left, script: out });
  const tx = { version: 1, locktime: 0, vin: picked.map((c) => ({ txid: c.txid, vout: c.vout, script: new Uint8Array(0) })), vout };
  for (let i = 0; i < tx.vin.length; i++) await signInput(tx, i, key);
  const raw = serialize(tx), id = await txid(raw);
  return { hex: hex(raw), txid: id, prep: Array.from({ length: count }, (_, i) => `${id}:${i}`) };
}

// Split DOGE into `count` coins of `each` (so many Doginals can be inscribed at once without long unconfirmed chains).
export async function buildSplit({ key, utxos, count, each, feePerKb = FEE_PER_KB }) {
  count = Math.min(Math.max(1, count | 0), 500); each = BigInt(each);
  if (each < DUST) throw new Error('Each coin must be at least 0.01 DOGE.');
  const out = await scriptFor(key.address);
  const outs = Array.from({ length: count }, () => out);
  const { picked, have, fee } = await pickFees(utxos, each * BigInt(count), (n) => estimateSize(n, [...outs, out]), feePerKb);
  const vout = outs.map((script) => ({ value: each, script }));
  const left = have - fee - each * BigInt(count);
  if (left >= DUST) vout.push({ value: left, script: out });
  const tx = { version: 1, locktime: 0, vin: picked.map((c) => ({ txid: c.txid, vout: c.vout, script: new Uint8Array(0) })), vout };
  for (let i = 0; i < tx.vin.length; i++) await signInput(tx, i, key);
  const raw = serialize(tx);
  return { hex: hex(raw), txid: await txid(raw), fee: have - each * BigInt(count) - (left >= DUST ? left : 0n) };
}

// DogeWorld land parcels for a city: a w x h grid; a 5x5 plaza in the middle and a main street are premium.
export function landParcels({ city, w, h }) {
  const cx = Math.floor(w / 2), cy = Math.floor(h / 2), out = [];
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    const tier = Math.abs(x - cx) <= 2 && Math.abs(y - cy) <= 2 ? 'plaza' : y === cy ? 'main-street' : 'regular';
    out.push({ p: 'dogeworld', op: 'land', city, x, y, tier });
  }
  return out;
}

// Buyer: complete a listing (or, for a bidding auction, sign a bid the seller completes later).
// prep = one of the buyer's prep coins. The Doginal goes to `deliverTo` (the vault).
export async function buildPurchase({ key, utxos, listing, prep, deliverTo, amount = null, bid = false, feePerKb = FEE_PER_KB }) {
  if (!bid && !(await verifyListing(listing))) throw new Error('The seller’s signature on this listing doesn’t check out.');
  const price = BigInt(amount ?? listing.price_koinu), insV = BigInt(listing.value_koinu), mfee = BigInt(bid ? marketFee(price, listing) : (listing.fee_koinu || 0));
  const [stx, svout] = listing.outpoint.split(':');
  const deliver = await scriptFor(deliverTo), seller = await scriptFor(listing.seller), mine = await scriptFor(key.address);
  const outs = [{ value: BigInt(prep.koinu) + insV, script: deliver }, { value: price, script: seller }];
  if (mfee > 0n) outs.push({ value: mfee, script: await scriptFor(listing.fee_address) });
  outs.push({ value: PREP, script: mine });                              // a fresh prep coin for next time
  const need = price + mfee + PREP;                                      // prep in == part of output 0
  const sellerIn = bid ? new Uint8Array(0) : unhex(listing.script_sig);
  const sellerSize = bid ? 107 : sellerIn.length;                        // a seller signature is added later for bids
  const { picked, have, fee } = await pickFees(utxos, need, (n) => estimateSize(2 + n, [...outs.map((o) => o.script), mine]) + (sellerSize - 106), feePerKb,
    new Set([`${prep.txid}:${prep.vout}`, listing.outpoint]));
  const left = have - need - fee;
  const vout = [...outs];
  if (left >= DUST) vout.push({ value: left, script: mine });
  const tx = { version: 1, locktime: 0, vin: [{ txid: prep.txid, vout: prep.vout, script: new Uint8Array(0) },
    { txid: stx, vout: Number(svout), script: sellerIn }, ...picked.map((c) => ({ txid: c.txid, vout: c.vout, script: new Uint8Array(0) }))], vout };
  await signInput(tx, 0, key);
  for (let i = 2; i < tx.vin.length; i++) await signInput(tx, i, key);
  const raw = serialize(tx);
  return { hex: hex(raw), txid: await txid(raw), fee: have - need - (left >= DUST ? left : 0n), total: price + mfee, prepIndex: vout.length - (left >= DUST ? 2 : 1) };
}

export function marketFee(price, m) {
  if (!m.fee_address || !m.fee_bps) return 0n;
  const f = (BigInt(price) * BigInt(m.fee_bps)) / 10000n;
  return f > DUST ? f : DUST;
}

// Falling-price sale: one signed listing per step, each a lower price at a later time.
export async function signSteps({ key, ins, start, floor, hours, count }) {
  start = BigInt(start); floor = BigInt(floor);
  if (!(count >= 2 && count <= 48) || floor >= start || floor < DUST) throw new Error('Start above the floor; 2–48 steps; floor at least 0.01 DOGE.');
  const t0 = Math.floor(Date.now() / 1000), span = Math.round(hours * 3600), steps = [];
  for (let i = 0; i < count; i++) {
    const price = start - ((start - floor) * BigInt(i)) / BigInt(count - 1);
    steps.push({ price_koinu: Number(price), starts_at: t0 + Math.round((span * i) / (count - 1)), script_sig: await signListing({ key, ins, price }) });
  }
  return steps;
}

// Seller: accept a bid. Checks it pays this seller at least `amount` for this coin, then signs input 1.
export async function acceptBid({ key, bidHex, outpoint, amount }) {
  const t = parseTx(bidHex);
  if (`${t.vin[1]?.txid}:${t.vin[1]?.vout}` !== outpoint) throw new Error('That bid is for another coin.');
  if ((await addressOfScript(t.vout[1].script)) !== key.address || t.vout[1].value < BigInt(amount)) throw new Error('That bid doesn’t pay you what it says.');
  await signInput(t, 1, key);
  const raw = serialize(t);
  return { hex: hex(raw), txid: await txid(raw) };
}

// ---------- trades ----------
// The same transaction is built from the two offers by both wallets: Doginal coins first (each to the other side's
// vault, same value, same position), then each side's DOGE coins; DOGE payments, then each side's change.
// Each side pays half the network fee.
export async function buildTrade(a, b, feePerKb = FEE_PER_KB) {
  const dg = [...a.doginals.map((c) => ({ c, to: b.vault })), ...b.doginals.map((c) => ({ c, to: a.vault }))];
  const fund = [...a.funding, ...b.funding];
  const vin = [...dg.map((d) => d.c), ...fund].map((c) => ({ txid: c.txid, vout: c.vout, script: new Uint8Array(0), address: c.address }));
  const vout = [];
  for (const d of dg) vout.push({ value: BigInt(d.c.koinu), script: await scriptFor(d.to) });
  if (a.doge_koinu > 0) vout.push({ value: BigInt(a.doge_koinu), script: await scriptFor(b.change) });
  if (b.doge_koinu > 0) vout.push({ value: BigInt(b.doge_koinu), script: await scriptFor(a.change) });
  for (const v of vout) if (v.value < INS_MIN) throw new Error('A payment in the trade is too small.');
  const fee = relayFee(estimateSize(vin.length, [...vout.map((o) => o.script), new Uint8Array(25), new Uint8Array(25)]), smallOuts(vout), feePerKb);
  const half = (fee + 1n) / 2n;
  const sum = (list) => list.reduce((x, c) => x + BigInt(c.koinu), 0n);
  const changeA = sum(a.funding) - BigInt(a.doge_koinu) - half, changeB = sum(b.funding) - BigInt(b.doge_koinu) - half;
  if (changeA < 0n) throw new Error('The first side’s DOGE coins don’t cover what it gives plus its half of the fee.');
  if (changeB < 0n) throw new Error('The second side’s DOGE coins don’t cover what it gives plus its half of the fee.');
  if (changeA >= DUST) vout.push({ value: changeA, script: await scriptFor(a.change) });
  if (changeB >= DUST) vout.push({ value: changeB, script: await scriptFor(b.change) });
  return { version: 1, locktime: 0, vin, vout };
}
// Refuse a trade in which the other side "gives" coins that are mine (my wallet would sign them away).
export function checkTheirOffer(theirs, myAddresses) {
  if ([...theirs.doginals, ...theirs.funding].some((c) => myAddresses.includes(c.address)) || myAddresses.includes(theirs.vault) || myAddresses.includes(theirs.change)) {
    throw new Error('Don’t continue: their offer uses your own address. This looks like an attempt to take your coins.');
  }
}
// Signs only the coins in my own offer, whatever else the transaction holds.
export async function signTrade(tx, keys, mine) {
  const give = new Set([...mine.doginals, ...mine.funding].map((c) => `${c.txid}:${c.vout}`));
  for (let i = 0; i < tx.vin.length; i++) {
    const k = give.has(`${tx.vin[i].txid}:${tx.vin[i].vout}`) && keys.find((x) => x.address === tx.vin[i].address);
    if (k && !tx.vin[i].script.length) await signInput(tx, i, k);
  }
  return hex(serialize(tx));
}
export const stripScripts = (h) => { const t = parseTx(h); return hex(serialize({ ...t, vin: t.vin.map((x) => ({ ...x, script: new Uint8Array(0) })) })); };

// Same text Python makes with json.dumps(obj, separators=(",", ":"), sort_keys=True) for plain ASCII data.
export function canon(v) {
  if (Array.isArray(v)) return `[${v.map(canon).join(',')}]`;
  if (v && typeof v === 'object') return `{${Object.keys(v).sort().map((k) => `${JSON.stringify(k)}:${canon(v[k])}`).join(',')}}`;
  return JSON.stringify(v);
}
export const actionMessage = (obj) => 'DOGE-ACTION:v1\n' + canon(obj);
export const sha256hex = async (s) => hex(await sha256(typeof s === 'string' ? new TextEncoder().encode(s) : s));
export const offerHash = (o) => sha256hex(canon(o));
export async function signAction(key, obj) {
  const ts = Math.floor(Date.now() / 1000);
  return { ts, sig: await signMessage(key, actionMessage({ ...obj, ts })) };
}

// ---------- ÐAWG Protocol (DogeWorld): signed world actions and issuer records, docs/protocol/DAWG-1.md ----------
// An action is checked by every Ðnode: the signature covers "DOGE-ACTION:v1\n" + the canonical action without `sig`.
// Each signer's nonce must go up with every action. Fees are paid, in the inscription's own transactions, to the
// world's fee address; actions beyond what was paid don't count.
export async function signWorldAction(key, action, fields, nonce, ts = Math.floor(Date.now() / 1000)) {
  if (!Number.isSafeInteger(nonce) || nonce < 1) throw new Error('nonce must be a whole number from 1');
  const body = { ...fields, action, by: key.address, nonce, ts };
  return { ...body, sig: await signMessage(key, actionMessage(body)) };
}
export async function signIssuerRecord(key, rec) {
  return { ...rec, sig: await signMessage(key, 'DAWG-1\n' + canon(rec)) };
}
export const actionBatch = (acts) => JSON.stringify({ p: 'dawg', v: 1, op: 'act', acts });
// ---------- pay by name (ÐTags) ----------
// A ÐTag counts only if its owner signed it: the address's own key, or M members of a shared wallet. The store only
// passes the claim on; the wallet checks it before paying, so nobody can point a name somewhere else.
export const paytagClaim = (tag, address, redeem = null) => actionMessage({ action: 'paytag.claim', tag, address, ...(redeem ? { redeem } : {}) });
export async function checkPaytag(row, tag) {
  try { return await checkPaytagInner(row, tag); } catch { return false; }
}
async function checkPaytagInner(row, tag) {
  const want = String(tag).replace(/^@/, '').toLowerCase();
  if (!row || row.tag !== want || !(await isAddress(row.address))) return false;
  if (!row.redeem) return !!row.sigs[row.address] && verifyMessage(row.address, paytagClaim(want, row.address), row.sigs[row.address]);
  let info; try { info = readMultisig(row.redeem); } catch { return false; }
  if (await multisigAddress(row.redeem) !== row.address) return false;
  let good = 0;
  for (const p of info.pubs) if (row.sigs[p] && await verifyMessage(await addressFromPub(unhex(p)), paytagClaim(want, row.address, row.redeem), row.sigs[p])) good++;
  return good >= info.m;
}
// A world action by a shared wallet (a business, DAO or DOGExecutive acting as itself): every member signs the same
// body, which includes the wallet's script; the engine counts it once M different members have signed.
export async function sharedWorldAction(redeem, action, fields, nonce, ts = Math.floor(Date.now() / 1000)) {
  const r = typeof redeem === 'string' ? unhex(redeem) : redeem;
  readMultisig(r);
  return { ...fields, action, by: await multisigAddress(r), nonce, redeem: hex(r), ts };
}
export async function signAsMember(body, key) {
  const { pubs } = readMultisig(body.redeem), me = hex(key.pub);
  if (!pubs.includes(me)) throw new Error('This key isn’t one of the shared wallet’s members.');
  const { sigs = {}, ...plain } = body;
  return { ...plain, sigs: { ...sigs, [me]: await signMessage(key, actionMessage(plain)) } };
}
export function actionFees(fees, acts) {
  return acts.reduce((t, a) => t + BigInt(fees[a.action] ?? fees.default), 0n);
}


// ---------- inscribing (Doginals) ----------
// Same format as apezord/doginals: the content is split into 240-byte parts and carried in the scriptSigs of a chain
// of P2SH spends ("ord", number of parts, content type, then countdown + part ...). The last transaction sends a
// 0.001 DOGE coin to `to`; that coin carries the new Doginal, whose id is <last txid>i0.
// Nodes relay about 25 unconfirmed transactions in a row, so a chain longer than that is sent in parts, one block apart.
export const INSCRIBE = { chunk: 240, payload: 1500, coin: 100_000n, maxTxs: 420, maxBytes: 500_000, perBlock: 24 };
const OPC = { CHECKSIGVERIFY: 0xad, DROP: 0x75, TRUE: 0x51, HASH160: 0xa9, EQUAL: 0x87 };
const numPush = (n) => (n === 0 ? Uint8Array.of(0) : n <= 16 ? Uint8Array.of(0x50 + n) : n < 128 ? Uint8Array.of(1, n) : Uint8Array.of(2, n % 256, Math.floor(n / 256)));

export function inscriptionPieces(contentType, data) {
  const ct = new TextEncoder().encode(contentType);
  if (!ct.length || ct.length > 100) throw new Error('Bad content type.');
  if (!data.length) throw new Error('The file is empty.');
  const parts = [];
  for (let i = 0; i < data.length; i += INSCRIBE.chunk) parts.push(data.slice(i, i + INSCRIBE.chunk));
  const chunks = [push(new TextEncoder().encode('ord')), numPush(parts.length), push(ct)];
  parts.forEach((p, n) => chunks.push(numPush(parts.length - n - 1), push(p)));
  const partials = [];
  while (chunks.length) {
    const partial = partials.length === 0 ? [chunks.shift()] : [];
    const len = () => partial.reduce((a, c) => a + c.length, 0);
    while (len() <= INSCRIBE.payload && chunks.length) partial.push(chunks.shift(), chunks.shift());
    if (len() > INSCRIBE.payload) { const b = partial.pop(), a = partial.pop(); chunks.unshift(a, b); }
    partials.push(partial);
  }
  return partials;
}

// What a script leaves on the stack: its pushes, in order.
export function stackOf(s) {
  const out = [];
  for (let i = 0; i < s.length;) {
    const op = s[i++];
    if (op === 0) out.push(new Uint8Array(0));
    else if (op >= 0x51 && op <= 0x60) out.push(Uint8Array.of(op - 0x50));
    else if (op < 0x4c) { out.push(s.slice(i, i + op)); i += op; }
    else if (op === 0x4c) { const l = s[i]; out.push(s.slice(i + 1, i + 1 + l)); i += 1 + l; }
    else if (op === 0x4d) { const l = s[i] | (s[i + 1] << 8); out.push(s.slice(i + 2, i + 2 + l)); i += 2 + l; }
    else throw new Error('unexpected opcode');
  }
  return out;
}
// The usual lock doesn't say what will be written, so whoever passes the second transaction on could change it. This one fixes
// every byte (github.com/jonheaven/dns, committed-envelope.md): the content is settled, and has its place in line, from the first
// transaction on. Used for names and for what their holders say about them.
export async function fixedLock(pub, pushes) {
  const checks = await Promise.all(stackOf(concat(...pushes)).reverse().map(async (d) => {
    if (d.length > 20) return concat([OPC.HASH160], push(await hash160(d)), [0x88]);
    return concat(d.length === 1 && d[0] >= 1 && d[0] <= 16 ? [0x50 + d[0]] : d.length === 1 && d[0] === 0x81 ? [0x4f] : d.length ? push(d) : [0], [0x88]);
  }));
  const lock = concat(push(pub), [OPC.CHECKSIGVERIFY], ...checks, [OPC.TRUE]);
  if (lock.length > 255) throw new Error('That’s too long for a name’s record.');          // longer ones are misread by Doginals indexers
  return lock;
}

// The price for one inscription of this size, or null when it's bigger than the last tier. prices: [[up to bytes, koinu], ...]
export const flatPrice = (prices, size) => { const t = (prices || []).find(([max]) => size <= max); return t ? BigInt(t[1]) : null; };

function inscriptionFees(contentType, data, feePerKb, lockLen = null) {       // lockLen: for a lock that isn't the usual one
  const partials = inscriptionPieces(contentType, data);
  if (partials.length + 1 > INSCRIBE.maxTxs) throw new Error('That file is too big to inscribe in one go.');
  // sizes: tx k spends the P2SH coin of tx k-1 (its scriptSig = previous partial + signature + previous lock: key, checks, drops)
  const unlockLen = (k) => partials[k].reduce((a, c) => a + c.length, 0) + 74 + push(new Uint8Array(lockLen ?? 34 + 1 + partials[k].length + 1)).length;
  const sizeOf = (k, nFund, sf) => 10 + nFund * 148 + (k > 0 ? 41 + 3 + unlockLen(k - 1) : 0) + 32 + 34 + (k === 0 && sf ? 34 : 0);
  const n = partials.length + 1;
  const feeOf = (k, nFund, sf) => relayFee(sizeOf(k, nFund, sf), 1, feePerKb);
  const all = (nFund, sf) => { let f = 0n; for (let k = 0; k < n; k++) f += feeOf(k, k ? 1 : nFund, sf); return f; };
  return { partials, n, feeOf, all };
}

// How the money is divided. storeFee: { address, koinu } adds that much to the network's cost; { address, flat } is one price for
// everything: the network's cost and the asset's own coin come out of it and the store gets the rest. If the network ever costs
// more than the flat price, the store gets nothing and the price is what the network costs.
function divide(fees, nFund, storeFee) {
  if (storeFee?.flat != null) {
    const left = BigInt(storeFee.flat) - INSCRIBE.coin - fees.all(nFund, true);
    return left >= DUST ? left : 0n;
  }
  return storeFee && BigInt(storeFee.koinu) > 0n ? BigInt(storeFee.koinu) : 0n;
}

// What it will cost, before anything is signed. Exact when one coin of the wallet covers it.
export function inscriptionQuote({ contentType, data, storeFee = null, feePerKb = FEE_PER_KB }) {
  const f = inscriptionFees(contentType, data, feePerKb), platformFee = divide(f, 1, storeFee), fee = f.all(1, platformFee > 0n);
  return { fee, platformFee, total: fee + INSCRIBE.coin + platformFee, txCount: f.n };
}

// Minutes until the last step is in a block. Nodes take about 24 steps in a row, then we look every minute for the next block:
// about 1.6 minutes a wait when blocks come once a minute on average. `txCounts`: the files, sent one after another.
export const inscribeMinutes = (txCounts) => Math.ceil(1 + 1.6 * txCounts.reduce((a, n) => a + Math.max(0, Math.ceil(n / INSCRIBE.perBlock) - 1), 0));

// lockKey: lock with this key instead, in the way that fixes every byte (small content only).
export async function buildInscription({ key, utxos, to, contentType, data, feePerKb = FEE_PER_KB, storeFee = null, lockKey = null }) {
  data = data instanceof Uint8Array ? data : new Uint8Array(data);
  if (data.length > INSCRIBE.maxBytes) throw new Error(`Files up to ${INSCRIBE.maxBytes / 1000} KB.`);
  const pieces = lockKey ? inscriptionPieces(contentType, data) : null;
  if (pieces && pieces.length !== 1) throw new Error('That’s too long for a name’s record.');
  const fixed = pieces && await fixedLock(lockKey.pub, pieces[0]);
  const fees_ = inscriptionFees(contentType, data, feePerKb, fixed?.length), { partials, n } = fees_;
  const locks = fixed ? [fixed] : partials.map((p) => concat(push(key.pub), [OPC.CHECKSIGVERIFY], ...p.map(() => [OPC.DROP]), [OPC.TRUE]));
  const p2sh = await Promise.all(locks.map(async (l) => concat([OPC.HASH160], push(await hash160(l)), [OPC.EQUAL])));
  const toScript = await scriptFor(to), change = await scriptFor(key.address);
  // Every extra coin spent costs a little more. With a flat price that comes out of the store's part, not the customer's.
  // 0.01 DOGE always stays behind as change, so no step ever makes a second tiny coin.
  const costs = (m) => { const store = divide(fees_, m, storeFee); return { store, need: INSCRIBE.coin + fees_.all(m, store > 0n) + store + DUST }; };
  const { picked, have } = await pickFees(utxos, 0n, null, feePerKb, new Set(), (m) => costs(m).need);
  const platform = costs(picked.length).store, sf = platform > 0n, feeScript = sf ? await scriptFor(storeFee.address) : null;
  const hexes = [], txids = [];
  let prev = null, left = have, fees = 0n;
  for (let k = 0; k < n; k++) {
    const last = k === n - 1;
    const fund = k === 0 ? picked.map((c) => ({ txid: c.txid, vout: c.vout, script: new Uint8Array(0) })) : [{ txid: txids[k - 1], vout: 1, script: new Uint8Array(0) }];
    const fee = fees_.feeOf(k, fund.length, sf);
    const carried = k > 0 ? INSCRIBE.coin : 0n;               // the previous P2SH coin's value moves forward
    const toStore = k === 0 ? platform : 0n;
    const rest = left + carried - INSCRIBE.coin - fee - toStore;
    if (rest < DUST) throw new Error('Not enough spendable DOGE to inscribe this.');
    const vout = [{ value: INSCRIBE.coin, script: last ? toScript : p2sh[k] }];
    vout.push({ value: rest, script: change });
    if (toStore) vout.push({ value: toStore, script: feeScript });          // after the change: vout 1 must stay the chain's change
    const vin = [...(k > 0 ? [{ txid: txids[k - 1], vout: 0, script: new Uint8Array(0) }] : []), ...fund];
    const tx = { version: 1, locktime: 0, vin, vout };
    const off = k > 0 ? 1 : 0;
    for (let i = off; i < vin.length; i++) await signInput(tx, i, key);
    if (k > 0) {
      const h = await sighash(tx, 0, locks[k - 1]);
      const der = await secp.sign(h, (lockKey || key).priv, { canonical: true, der: true });
      tx.vin[0].script = concat(...partials[k - 1], push(concat(der, [SIGHASH.ALL])), push(locks[k - 1]));
    }
    const raw = serialize(tx);
    hexes.push(hex(raw)); txids.push(await txid(raw));
    fees += fee;
    left = rest;
  }
  return { hexes, txids, id: `${txids[n - 1]}i0`, fee: fees, platformFee: platform, total: fees + INSCRIBE.coin + platform, txCount: n };
}

// Read the content back out of a built inscription chain (used to double-check before sending).
export function readInscription(hexes) {
  const items = [];
  for (const h of hexes.slice(1)) items.push(...stackOf(parseTx(h).vin[0].script).slice(0, -2));      // without the signature and the lock script
  if (new TextDecoder().decode(items[0]) !== 'ord') throw new Error('not an inscription');
  const ctype = new TextDecoder().decode(items[2]);
  const parts = [];
  for (let i = 3; i < items.length; i += 2) parts.push(items[i + 1]);
  return { contentType: ctype, data: concat(...parts) };
}

// ---------- move everything to a new key ----------
// One transaction. Coins that hold (or may hold) a Doginal come first and each goes, unchanged in value, to the new
// vault in the same position, so every inscription lands on its own output (first-in-first-out). Everything else
// goes, less the fee, to the new spending address. keyOf(address) returns the key that signs that address's coins.
export async function buildSweep({ coins, keyOf, toSpend, toVault, feePerKb = FEE_PER_KB }) {
  // All Dunes land on the first output. Put a coin that holds only Dunes there, so they don't end up sharing a Doginal's coin.
  const first = (c) => (c.dunes === true && c.inscriptions !== true ? 0 : 1);
  const keep = coins.filter((c) => !spendable(c)).sort((a, b) => first(a) - first(b)), free = coins.filter(spendable);
  if (!coins.length) throw new Error('There’s nothing to move.');
  if (coins.length > 200) throw new Error('Too many coins for one move. Move Doginals in smaller groups first.');
  for (const c of keep) if (BigInt(c.koinu) < INS_MIN) throw new Error('A coin is below the dust limit and can’t be moved as is.');
  const vaultScript = await scriptFor(toVault), spendScript = await scriptFor(toSpend);
  const vin = [...keep, ...free].map((c) => ({ txid: c.txid, vout: c.vout, script: new Uint8Array(0), address: c.address }));
  const vout = keep.map((c) => ({ value: BigInt(c.koinu), script: vaultScript }));
  const fee = relayFee(estimateSize(vin.length, [...vout.map((o) => o.script), spendScript]), smallOuts(vout), feePerKb);
  const rest = free.reduce((a, c) => a + BigInt(c.koinu), 0n) - fee;
  if (rest < 0n) throw new Error('Not enough DOGE to pay the network fee. Add at least ' + fromKoinu(-rest + DUST) + ' DOGE to the spending address.');
  if (rest >= DUST) vout.push({ value: rest, script: spendScript });
  else if (!keep.length) throw new Error('There’s too little DOGE to move.');
  const tx = { version: 1, locktime: 0, vin, vout };
  for (let i = 0; i < vin.length; i++) {
    const k = keyOf(vin[i].address); if (!k) throw new Error('Missing the key for ' + vin[i].address);
    await signInput(tx, i, k);
  }
  const raw = serialize(tx);
  return { hex: hex(raw), txid: await txid(raw), fee: rest >= DUST ? fee : fee + rest, doginalCoins: keep.length, doge: rest >= DUST ? rest : 0n };
}

// ---------- tokens ----------
// Amounts are whole numbers of a token's smallest unit, as BigInt. `decimals` only matters for showing and typing them.
export function toUnits(text, decimals) {
  // A comma only counts between thousands: "1,5" could mean 1.5 or 15, so it's refused.
  const t = String(text).trim(), m = (/^\d{1,3}(,\d{3})+(\.|$)/.test(t) ? t.replace(/,/g, '') : t).match(/^(\d{1,39})(?:\.(\d{1,38}))?$/);
  if (!m || (m[2] || '').length > decimals) throw new Error(decimals ? `Type an amount with up to ${decimals} decimals.` : 'Type a whole number.');
  return BigInt(m[1] + (m[2] || '').padEnd(decimals, '0'));
}
export function fromUnits(n, decimals) {
  const s = BigInt(n).toString().padStart(decimals + 1, '0'), f = decimals ? s.slice(-decimals).replace(/0+$/, '') : '';
  return (decimals ? s.slice(0, -decimals) : s) + (f ? `.${f}` : '');
}
// The message that sets DRC-20 aside to be sent. It's inscribed to the address that holds them; sending that Doginal on
// moves them.
export function drc20Transfer(ticker, amount) {
  if (new TextEncoder().encode(ticker).length !== 4) throw new Error('That token’s name isn’t 4 bytes long.');
  if (!/^\d{1,20}(\.\d{1,18})?$/.test(amount) || !/[1-9]/.test(amount)) throw new Error('Type an amount above zero.');
  const data = new TextEncoder().encode(JSON.stringify({ p: 'drc-20', op: 'transfer', tick: ticker, amt: amount }));
  if (data.length > INSCRIBE.chunk) throw new Error('That token’s name can’t be sent from here.');
  return data;                                                                // one part: only those count as DRC-20
}
// Numbers in a Dunes message: 7 bits at a time, high part first, each step up counted once.
export function duneInt(n) {
  n = BigInt(n); const out = [Number(n & 127n)];
  while (n > 127n) { n = n / 128n - 1n; out.unshift(Number(n & 127n) | 128); }
  return Uint8Array.from(out);
}
export function duneScript(id, amount, output) {
  const [block, tx] = id.split(':').map(BigInt);
  const m = concat([0], duneInt((block << 16n) | tx), duneInt(amount), duneInt(output));
  return concat([0x6a, 1, 0x44], push(m));
}
// Works out where Dunes end up, reading the finished transaction the way an indexer does. Only for messages this wallet writes.
export function whereDunesGo(rawHex, held) {
  const t = parseTx(rawHex), left = {}, out = t.vout.map(() => ({}));
  for (const i of t.vin) for (const d of held.get(`${i.txid}:${i.vout}`) || []) left[d.id] = (left[d.id] || 0n) + BigInt(d.amount);
  const msg = t.vout.find((o) => o.script[0] === 0x6a);
  if (msg) {
    if (msg.script[1] !== 1 || msg.script[2] !== 0x44 || msg.script[3] !== msg.script.length - 4 || msg.script[4] !== 0) throw new Error('Unexpected Dunes message.');
    const nums = []; let n = 0n;
    for (const b of msg.script.slice(5)) { n = n * 128n + BigInt(b < 128 ? b : b - 127); if (b < 128) { nums.push(n); n = 0n; } }
    if (nums.length !== 3) throw new Error('Unexpected Dunes message.');
    const id = `${nums[0] >> 16n}:${nums[0] & 0xffffn}`, to = Number(nums[2]);
    const amt = nums[1] === 0n || nums[1] > (left[id] || 0n) ? left[id] || 0n : nums[1];
    if (to >= t.vout.length) throw new Error('Unexpected Dunes message.');
    if (amt) { left[id] -= amt; out[to][id] = amt; }
  }
  const rest = t.vout.findIndex((o) => o.script[0] !== 0x6a);
  for (const [id, n] of Object.entries(left)) if (n) out[rest][id] = (out[rest][id] || 0n) + n;
  return out;
}
// Send Dunes. coins: [{txid, vout, koinu, inscriptions, dunes: [{id, amount}]}] on `holdKey`; the network fee comes from payKey.
// Output 0 goes back to the sender and collects everything not sent, other Dunes on the same coins included.
export async function buildDuneSend({ holdKey, coins, id, amount, to, payKey, payUtxos, feePerKb = FEE_PER_KB }) {
  amount = BigInt(amount);
  if (amount <= 0n) throw new Error('Type an amount above zero.');
  if (to === holdKey.address) throw new Error('That’s this wallet’s own address.');
  const of = (c) => c.dunes.filter((d) => d.id === id).reduce((a, d) => a + BigInt(d.amount), 0n);
  const usable = coins.filter((c) => c.inscriptions === false && of(c) > 0n).sort((a, b) => (of(b) > of(a) ? 1 : of(b) < of(a) ? -1 : 0));
  const use = []; let have = 0n;
  for (const c of usable) { if (have >= amount) break; use.push(c); have += of(c); }
  if (have < amount) throw new Error(usable.length < coins.filter((c) => of(c) > 0n).length ? 'Some of these Dunes share a coin with a Doginal, so they can’t be sent from here.' : 'You don’t have that many.');
  if (use.length > 100) throw new Error('These are spread over too many coins. Send a smaller amount.');
  const mine = await scriptFor(holdKey.address), theirs = await scriptFor(to), change = await scriptFor(payKey.address);
  const vout = [{ value: INS_MIN, script: mine }, { value: INS_MIN, script: theirs }, { value: 0n, script: duneScript(id, amount, 1) }];
  const inside = use.reduce((a, c) => a + BigInt(c.koinu), 0n), need = INS_MIN * 2n;
  const { picked, have: fees, fee } = await pickFees(payUtxos, need > inside ? need - inside : 0n, null, feePerKb,
    new Set(use.map((c) => `${c.txid}:${c.vout}`)), (n) => relayFee(estimateSize(use.length + n, [...vout.map((o) => o.script), change]), smallOuts(vout), feePerKb));
  const left = inside + fees - need - fee;
  if (left >= DUST) vout.push({ value: left, script: change });
  const vin = [...use, ...picked].map((c) => ({ txid: c.txid, vout: c.vout, script: new Uint8Array(0) }));
  const tx = { version: 1, locktime: 0, vin, vout };
  for (let i = 0; i < vin.length; i++) await signInput(tx, i, i < use.length ? holdKey : payKey);
  const raw = hex(serialize(tx));
  // Read it back before it can be sent: exactly this amount to them, and every other token back to me.
  const went = whereDunesGo(raw, new Map(use.map((c) => [`${c.txid}:${c.vout}`, c.dunes])));
  const total = {}, kept = went[0];
  for (const c of use) for (const d of c.dunes) total[d.id] = (total[d.id] || 0n) + BigInt(d.amount);
  total[id] -= amount;
  if (went[1][id] !== amount || Object.keys(went[1]).length !== 1 || went.slice(2).some((o) => Object.keys(o).length) || Object.entries(total).some(([k, n]) => (kept[k] || 0n) !== n)) {
    throw new Error('Self-check failed. Nothing was sent.');
  }
  return { hex: raw, txid: await txid(unhex(raw)), fee: inside + fees - need - (left >= DUST ? left : 0n), coins: use.length };
}

// ---------- shared wallets (M of N, P2SH, legacy) ----------
// One standard for ÐWallet and OG Wallet (docs/protocol/SHARED-WALLETS.md):
//   plain:     OP_m <keys sorted, BIP67> OP_n CHECKMULTISIG                       1 to 15 keys
//   recovery:  IF OP_m <keys> OP_n CHECKMULTISIG ELSE <after> CLTV DROP <backup key> CHECKSIG ENDIF    1 to 13 keys
// The backup key can move the coins alone once `after` (a block height, or a time from 500,000,000) has passed.
// Members keep it from ever being used by renewing (an edit) before then. Older BossOS treasuries, whose keys
// weren't sorted, are read and spent as they are (`legacy: true`); new ones are always sorted.
export const SHARED_MAX = 15, SHARED_MAX_WITH_RECOVERY = 13;
const LOCK_TIME_MIN = 1;
function checkPub(p) {
  if (!/^(02|03)[0-9a-f]{64}$/.test(p)) throw new Error('Each key must be a compressed public key (66 hex characters).');
  secp.Point.fromHex(p);
}
function scriptNum(n) {                                 // minimal CScriptNum, positive
  if (!Number.isSafeInteger(n) || n < LOCK_TIME_MIN || n > 0xffffffff) throw new Error('That unlock time isn’t valid.');
  const out = []; let v = n;
  while (v > 0) { out.push(v & 0xff); v = Math.floor(v / 256); }
  if (out[out.length - 1] & 0x80) out.push(0);
  return Uint8Array.from(out);
}
function readNum(b) { let v = 0; for (let i = b.length - 1; i >= 0; i--) v = v * 256 + b[i]; return v; }
export function sharedScript({ m, pubs: pubsHex, recovery = null }) {
  const pubs = [...new Set(pubsHex.map((p) => String(p).toLowerCase()))].sort();
  const most = recovery ? SHARED_MAX_WITH_RECOVERY : SHARED_MAX;
  if (pubs.length < 1 || pubs.length > most) throw new Error(`A shared wallet has 1 to ${most} people${recovery ? ' when it has a backup key' : ''}.`);
  if (pubs.length !== pubsHex.length) throw new Error('The same key is in the list twice.');
  if (!(Number.isInteger(m) && m >= 1 && m <= pubs.length)) throw new Error('Signatures needed must be between 1 and the number of people.');
  pubs.forEach(checkPub);
  const multi = concat([0x50 + m], ...pubs.map((p) => push(unhex(p))), [0x50 + pubs.length, 0xae]);
  if (!recovery) return multi;
  const rp = String(recovery.pub || '').toLowerCase(); checkPub(rp);
  if (pubs.includes(rp)) throw new Error('The backup key must not be one of the members’ keys.');
  return concat([0x63], multi, [0x67], push(scriptNum(recovery.after)), [0xb1, 0x75], push(unhex(rp)), [0xac, 0x68]);
}
export function multisigScript(pubsHex, m) { return sharedScript({ m, pubs: pubsHex }); }
function readMulti(r, o, end) {
  const m = r[o] - 0x50, n = r[end - 2] - 0x50, pubs = [];
  let k = o + 1; while (k < end - 2) { const l = r[k]; if (l !== 33 && l !== 65) throw new Error('Not a shared-wallet script.'); pubs.push(hex(r.slice(k + 1, k + 1 + l))); k += 1 + l; }
  if (k !== end - 2 || r[end - 1] !== 0xae || pubs.length !== n || !(m >= 1 && m <= n && n <= 16)) throw new Error('Not a shared-wallet script.');
  return { m, n, pubs };
}
// { m, n, pubs, recovery: {pub, after} | null, legacy } for any shared wallet ÐWallet or OG Wallet made.
export function readMultisig(redeem) {
  const r = typeof redeem === 'string' ? unhex(redeem) : redeem;
  if (r.length > 520) throw new Error('Not a shared-wallet script.');
  let base, recovery = null;
  if (r[0] === 0x63) {
    let k = 2; while (k < r.length && r[k] === 33) k += 34;   // OP_IF, OP_m, then the members' keys
    if (r[k + 1] !== 0xae || r[k + 2] !== 0x67) throw new Error('Not a shared-wallet script.');
    const at = k + 2;
    base = readMulti(r, 1, at);
    let o = at + 1; const nl = r[o]; if (!(nl >= 1 && nl <= 5)) throw new Error('Not a shared-wallet script.');
    const after = readNum(r.slice(o + 1, o + 1 + nl)); o += 1 + nl;
    if (r[o] !== 0xb1 || r[o + 1] !== 0x75 || r[o + 2] !== 33 || r[o + 36] !== 0xac || r[o + 37] !== 0x68 || o + 38 !== r.length) throw new Error('Not a shared-wallet script.');
    recovery = { pub: hex(r.slice(o + 3, o + 36)), after };
    if (hex(sharedScript({ m: base.m, pubs: base.pubs, recovery })) !== hex(r)) throw new Error('Not a shared-wallet script.');
  } else base = readMulti(r, 0, r.length);
  const legacy = recovery ? false : base.pubs.some((p, i) => i && p < base.pubs[i - 1]) || base.pubs.some((p) => p.length !== 66);
  return { ...base, recovery, legacy };
}
export async function multisigAddress(redeem) { return b58check(concat([NET.p2sh], await hash160(typeof redeem === 'string' ? unhex(redeem) : redeem))); }
// Input size when signed: M signatures (or the one backup signature), a branch byte with a backup key, the script.
function msInputSize(r, recover = false) {
  const { m } = readMultisig(r), len = r.length + (r.length < 0x4c ? 1 : r.length <= 0xff ? 2 : 3);
  const sigs = recover ? 74 : 1 + m * 74, branch = readMultisig(r).recovery ? 1 : 0;
  const script = sigs + branch + len;
  return 41 + (script < 0xfd ? 1 : 3) + script;
}
const asRedeem = (redeem) => (typeof redeem === 'string' ? unhex(redeem) : redeem);
// Unsigned payment from the shared wallet; change returns to the shared address.
// recover: the backup key moves the coins (needs the unlock time to have passed).
export async function buildMultisigPayment({ redeem, utxos, to, feePerKb = FEE_PER_KB, recover = false, locktime = 0 }) {
  const r = asRedeem(redeem), info = readMultisig(r), self = await multisigAddress(r);
  if (recover && !info.recovery) throw new Error('This shared wallet has no backup key.');
  const outs = [];
  for (const t of to) { const v = BigInt(t.koinu); if (v < DUST) throw new Error('Amounts under 0.01 DOGE can’t be sent'); outs.push({ value: v, script: await scriptFor(t.address) }); }
  const need = outs.reduce((a, o) => a + o.value, 0n), change = await scriptFor(self);
  const coins = utxos.filter(spendable).map((u) => ({ ...u, v: BigInt(u.koinu) })).sort((a, b) => (b.v > a.v ? 1 : b.v < a.v ? -1 : 0));
  const picked = []; let have = 0n, fee = 0n;
  const size = (k) => 10 + k * msInputSize(r, recover) + [...outs.map((o) => o.script), change].reduce((a, s) => a + 9 + s.length, 0);
  for (const c of coins) { picked.push(c); have += c.v; fee = feeFor(size(picked.length), feePerKb); if (have >= need + fee) break; }
  if (have < need + fee) throw new Error('The shared wallet doesn’t have enough spendable DOGE.');
  let left = have - need - fee; const vout = [...outs];
  if (left >= DUST) vout.push({ value: left, script: change }); else { fee += left; left = 0n; }
  const lock = recover ? info.recovery.after : locktime;
  const tx = { version: 1, locktime: lock, vin: picked.map((c) => ({ txid: c.txid, vout: c.vout, script: new Uint8Array(0), sequence: recover || locktime ? 0xfffffffe : 0xffffffff })), vout };
  return { hex: hex(serialize(tx)), fee, sent: need, inputs: picked.length };
}
// Everything in the shared wallet moves to `toAddress` (an edit: new people or a new rule). Coins that hold, or may
// hold, a Doginal or Dunes come first, each paid to an output of exactly its own size, so every Doginal lands on its
// own coin at the new address and Dunes go to the first output, which is also the new address. Plain DOGE pays the fee.
export async function buildMigration({ redeem, utxos, toAddress, feePerKb = FEE_PER_KB, recover = false }) {
  const r = asRedeem(redeem), info = readMultisig(r), dest = await scriptFor(toAddress);
  if (toAddress === await multisigAddress(r)) throw new Error('The new shared wallet must have a different address.');
  if (recover && !info.recovery) throw new Error('This shared wallet has no backup key.');
  if (utxos.some((u) => u.disputed)) throw new Error('Indexers disagree about one of the coins. Try again later.');
  const keep = utxos.filter((u) => !spendable(u) || BigInt(u.koinu) < DUST || u.inscriptions !== false || u.dunes !== false);
  const plain = utxos.filter((u) => !keep.includes(u));
  if (!utxos.length) throw new Error('The shared wallet is empty: there is nothing to move.');
  const ins = [...keep, ...plain], vout = keep.map((u) => ({ value: BigInt(u.koinu), script: dest }));
  const plainSum = plain.reduce((a, u) => a + BigInt(u.koinu), 0n);
  const size = 10 + ins.length * msInputSize(r, recover) + (vout.length + 1) * (9 + dest.length);
  const fee = feeFor(size, feePerKb);
  if (plainSum < fee + DUST) throw new Error(`Moving needs at least ${fmt(fee + DUST)} DOGE of plain coins in the shared wallet for the network fee. Add some, then try again.`);
  vout.push({ value: plainSum - fee, script: dest });
  const lock = recover ? info.recovery.after : 0;
  const tx = { version: 1, locktime: lock, vin: ins.map((c) => ({ txid: c.txid, vout: c.vout, script: new Uint8Array(0), sequence: recover ? 0xfffffffe : 0xffffffff })), vout };
  return { hex: hex(serialize(tx)), fee, moved: keep.length, plain: plainSum - fee, inputs: ins.length };
}
const fmt = (k) => { const s = String(k).padStart(9, '0'); return (s.slice(0, -8) + '.' + s.slice(-8)).replace(/\.?0+$/, ''); };
// One member's (or the backup key's) signatures: one per input, hex DER + sighash byte.
export async function signMultisig(unsignedHex, redeem, key) {
  const r = asRedeem(redeem), tx = parseTx(unsignedHex), info = readMultisig(r), me = hex(key.pub);
  if (!info.pubs.includes(me) && info.recovery?.pub !== me) throw new Error('This key isn’t one of the shared wallet’s keys.');
  const sigs = [];
  for (let i = 0; i < tx.vin.length; i++) {
    const h = await sighash(tx, i, r);
    sigs.push(hex(concat(await secp.sign(h, key.priv, { canonical: true, der: true }), [SIGHASH.ALL])));
  }
  return sigs;
}
export async function checkMultisigSigs(unsignedHex, redeem, pub, sigs) {
  const r = asRedeem(redeem), tx = parseTx(unsignedHex);
  if (!Array.isArray(sigs) || sigs.length !== tx.vin.length) return false;
  for (let i = 0; i < tx.vin.length; i++) {
    const s = unhex(sigs[i]); if (s[s.length - 1] !== SIGHASH.ALL) return false;
    try { if (!secp.verify(s.slice(0, -1), await sighash(tx, i, r), unhex(pub), { strict: true })) return false; } catch { return false; }
  }
  return true;
}
// sigsByPub: { pubHex: [sig per input] }. Uses the first M valid signers in the script's key order.
// With a backup key: the members' branch adds OP_1; the backup key alone signs with OP_0 once the time has passed.
export async function finishMultisig(unsignedHex, redeem, sigsByPub) {
  const r = asRedeem(redeem), { m, pubs, recovery } = readMultisig(r), tx = parseTx(unsignedHex);
  if (recovery && sigsByPub[recovery.pub] && await checkMultisigSigs(unsignedHex, r, recovery.pub, sigsByPub[recovery.pub])) {
    if (tx.locktime < recovery.after || tx.vin.some((x) => x.sequence === 0xffffffff)) throw new Error('A backup-key payment must carry the unlock time.');
    tx.vin.forEach((x, i) => { x.script = concat(push(unhex(sigsByPub[recovery.pub][i])), [0x00], push(r)); });
  } else {
    const ok = [];
    for (const p of pubs) if (sigsByPub[p] && await checkMultisigSigs(unsignedHex, r, p, sigsByPub[p])) ok.push(p);
    if (ok.length < m) throw new Error(`Needs ${m} signature${m > 1 ? 's' : ''}; ${ok.length} so far.`);
    const use = ok.slice(0, m);
    tx.vin.forEach((x, i) => { x.script = concat([0x00], ...use.map((p) => push(unhex(sigsByPub[p][i]))), recovery ? [0x51] : [], push(r)); });
  }
  const raw = serialize(tx);
  return { hex: hex(raw), txid: await txid(raw) };
}
