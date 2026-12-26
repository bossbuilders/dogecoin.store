// Files too big for one inscription: split into parts, inscribed one by one, then a manifest that lists them.
// The manifest format is checked by store/onchain.py (and by `dnode.py rebuild`, which needs only a Dogecoin node).
// Private files are encrypted here first (AES-256-GCM). Only encrypted bytes ever leave this device.
const enc = new TextEncoder(), dec = new TextDecoder();
export const ASSET = { part: 400_000, maxBytes: 5_000_000 };
export const MAGIC = 'DENC1\n';

const hex = (b) => Array.from(new Uint8Array(b), (x) => x.toString(16).padStart(2, '0')).join('');
const unhex = (h) => Uint8Array.from(h.match(/../g) || [], (x) => parseInt(x, 16));
const b64 = (b) => btoa(String.fromCharCode(...new Uint8Array(b)));
const unb64 = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
const cat = (...a) => { const o = new Uint8Array(a.reduce((n, x) => n + x.length, 0)); let i = 0; for (const x of a) { o.set(x, i); i += x.length; } return o; };
export const sha256 = async (d) => hex(await crypto.subtle.digest('SHA-256', d));

export async function root(hashes) {
  let level = hashes.map(unhex);
  while (level.length > 1) {
    const next = [];
    for (let i = 0; i < level.length; i += 2) next.push(i + 1 < level.length ? new Uint8Array(await crypto.subtle.digest('SHA-256', cat(Uint8Array.of(1), level[i], level[i + 1]))) : level[i]);
    level = next;
  }
  return hex(level[0]);
}

export async function plan(data, part = ASSET.part) {
  if (!data.length) throw new Error('The file is empty.');
  const parts = [];
  for (let i = 0; i < data.length; i += part) { const d = data.slice(i, i + part); parts.push({ data: d, size: d.length, sha256: await sha256(d) }); }
  return { size: data.length, sha256: await sha256(data), parts };
}

// ids: the parts' inscription ids, in order. Built last, so it can only name parts that exist.
export async function manifest({ name = '', type = 'file', mime = '', plan: p, ids, encrypted = false }) {
  if (ids.length !== p.parts.length || ids.some((i) => !/^[0-9a-f]{64}i0$/.test(i))) throw new Error('Some parts aren’t inscribed yet.');
  const m = { p: 'dnode', op: 'asset', v: 1, network: 'dogecoin', type, size: p.size, sha256: p.sha256, root: await root(p.parts.map((x) => x.sha256)),
    chunks: p.parts.map((x, i) => ({ id: ids[i], size: x.size, sha256: x.sha256 })) };
  if (encrypted) m.enc = 'DENC1';                       // no name or type: those are inside the encrypted part
  else { m.name = name.slice(0, 120); m.mime = mime.slice(0, 100); }
  return enc.encode(JSON.stringify(m));
}

export async function assemble(m, parts) {
  for (let i = 0; i < m.chunks.length; i++) if (!parts[i] || await sha256(parts[i]) !== m.chunks[i].sha256) throw new Error(`Part ${i + 1} is missing or wrong.`);
  const whole = cat(...parts);
  if (await sha256(whole) !== m.sha256) throw new Error('The file doesn’t match its hash.');
  return whole;
}

// ---------- private files ----------
// A random key encrypts the file. That key is locked separately for each way to open it ("envelope"):
//   * a recovery code (160 random bits, made here: never a password someone chose, since the locked file is public forever)
//   * other people's encryption keys (ECDH P-256; separate from wallet keys, which only sign)
const CODE_ABC = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ';                 // 32 letters, none that look alike
export function newCode() { return Array.from(crypto.getRandomValues(new Uint8Array(32)), (b) => CODE_ABC[b & 31]).join('').match(/.{4}/g).join('-'); }
const cleanCode = (c) => { const s = String(c).toUpperCase().replace(/[^0-9A-Z]/g, ''); if (s.length !== 32 || [...s].some((x) => !CODE_ABC.includes(x))) throw new Error('That isn’t a complete recovery code.'); return s; };

async function lockKey(secret, info) {
  const k = await crypto.subtle.importKey('raw', secret, 'HKDF', false, ['deriveKey']);
  return crypto.subtle.deriveKey({ name: 'HKDF', hash: 'SHA-256', salt: enc.encode('Dnode envelope v1'), info: enc.encode(info) }, k, { name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
}
async function seal(key, data, aad) {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  return { iv: b64(iv), ct: b64(await crypto.subtle.encrypt({ name: 'AES-GCM', iv, additionalData: enc.encode(aad) }, key, data)) };
}
const open = async (key, s, aad) => new Uint8Array(await crypto.subtle.decrypt({ name: 'AES-GCM', iv: unb64(s.iv), additionalData: enc.encode(aad) }, key, unb64(s.ct)));

const P256 = { name: 'ECDH', namedCurve: 'P-256' };
export async function newRecipient() {
  const k = await crypto.subtle.generateKey(P256, true, ['deriveBits']);
  return { publicKey: b64(await crypto.subtle.exportKey('raw', k.publicKey)), privateKey: b64(await crypto.subtle.exportKey('pkcs8', k.privateKey)) };
}
async function forRecipient(cek, publicKey) {
  const pub = await crypto.subtle.importKey('raw', unb64(publicKey), P256, false, []);
  const e = await crypto.subtle.generateKey(P256, true, ['deriveBits']);
  const epk = b64(await crypto.subtle.exportKey('raw', e.publicKey));
  const bits = new Uint8Array(await crypto.subtle.deriveBits({ name: 'ECDH', public: pub }, e.privateKey, 256));
  const info = `recipient|${publicKey}|${epk}`;
  return { to: (await sha256(unb64(publicKey))).slice(0, 16), epk, ...(await seal(await lockKey(bits, info), cek, info)) };
}

export async function encrypt(data, { name = '', mime = '', code, recipients = [] }) {
  if (!code && !recipients.length) throw new Error('Choose who can open it.');
  const cek = crypto.getRandomValues(new Uint8Array(32)), locks = [];
  if (code) locks.push({ to: 'code', ...(await seal(await lockKey(enc.encode(cleanCode(code)), 'code'), cek, 'code')) });
  for (const r of recipients) locks.push(await forRecipient(cek, r));
  const head = enc.encode(JSON.stringify({ v: 1, alg: 'A256GCM', locks }));
  const inner = enc.encode(JSON.stringify({ name, mime }));
  const key = await crypto.subtle.importKey('raw', cek, 'AES-GCM', false, ['encrypt']);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const plain = cat(new Uint8Array(new Uint32Array([inner.length]).buffer), inner, data);
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: 'AES-GCM', iv, additionalData: head }, key, plain));   // the locks can't be swapped unnoticed
  cek.fill(0);
  return cat(enc.encode(MAGIC), new Uint8Array(new Uint32Array([head.length]).buffer), head, iv, ct);
}

function parts(blob) {
  if (dec.decode(blob.slice(0, 6)) !== MAGIC) throw new Error('This file isn’t encrypted by ÐWallet.');
  const n = new DataView(blob.buffer, blob.byteOffset + 6, 4).getUint32(0, true);
  if (n > 200_000 || blob.length < 10 + n + 12 + 16) throw new Error('This encrypted file is damaged.');
  const head = blob.slice(10, 10 + n);
  return { head, locks: JSON.parse(dec.decode(head)).locks, iv: blob.slice(10 + n, 22 + n), ct: blob.slice(22 + n) };
}
async function unlock(locks, { code, recipient }) {
  try {
    if (code) return await open(await lockKey(enc.encode(cleanCode(code)), 'code'), locks.find((l) => l.to === 'code'), 'code');
    const me = (await sha256(unb64(recipient.publicKey))).slice(0, 16), l = locks.find((x) => x.to === me);
    const priv = await crypto.subtle.importKey('pkcs8', unb64(recipient.privateKey), P256, false, ['deriveBits']);
    const bits = new Uint8Array(await crypto.subtle.deriveBits({ name: 'ECDH', public: await crypto.subtle.importKey('raw', unb64(l.epk), P256, false, []) }, priv, 256));
    const info = `recipient|${recipient.publicKey}|${l.epk}`;
    return await open(await lockKey(bits, info), l, info);
  } catch (e) { throw new Error(/recovery code/.test(e.message) ? e.message : 'That doesn’t open this file.'); }
}
export async function decrypt(blob, who) {
  const p = parts(blob), cek = await unlock(p.locks, who);
  let plain;
  try { plain = new Uint8Array(await crypto.subtle.decrypt({ name: 'AES-GCM', iv: p.iv, additionalData: p.head }, await crypto.subtle.importKey('raw', cek, 'AES-GCM', false, ['decrypt']), p.ct)); } catch { throw new Error('This encrypted file was changed or damaged.'); }
  const n = new DataView(plain.buffer, 0, 4).getUint32(0, true);
  return { ...JSON.parse(dec.decode(plain.slice(4, 4 + n))), data: plain.slice(4 + n) };
}
// Let one more person open a file that's already inscribed, without inscribing it again: send them this small grant.
export async function grant(blob, who, publicKey) { return forRecipient(await unlock(parts(blob).locks, who), publicKey); }
export async function decryptWithGrant(blob, g, recipient) {
  const cek = await unlock([g], { recipient }), p = parts(blob);
  const plain = new Uint8Array(await crypto.subtle.decrypt({ name: 'AES-GCM', iv: p.iv, additionalData: p.head }, await crypto.subtle.importKey('raw', cek, 'AES-GCM', false, ['decrypt']), p.ct));
  const n = new DataView(plain.buffer, 0, 4).getUint32(0, true);
  return { ...JSON.parse(dec.decode(plain.slice(4, 4 + n))), data: plain.slice(4 + n) };
}
