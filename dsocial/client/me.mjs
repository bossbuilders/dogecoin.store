// This person, on this device: making its keys, getting them approved by the wallet, and signing with them.
import { canon, sha, AHEAD, MAX_DEVICE } from '../rules/rules.mjs';

const subtle = globalThis.crypto.subtle, enc = new TextEncoder();
const EC = { name: 'ECDSA', namedCurve: 'P-256' };
export const DAYS = 180;
export const b64u = (b) => btoa(String.fromCharCode(...new Uint8Array(b))).replaceAll('+', '-').replaceAll('/', '_').replaceAll('=', '');
export const unb64u = (s) => Uint8Array.from(atob(s.replaceAll('-', '+').replaceAll('_', '/')), (c) => c.charCodeAt(0));
export const random = (n) => globalThis.crypto.getRandomValues(new Uint8Array(n));
const clock = () => Math.floor(Date.now() / 1000);

// The public half of a Curve25519 key (RFC 7748). Used once, when the message key is made.
export function x25519Public(secret) {
  const P = (1n << 255n) - 19n, mod = (a) => ((a % P) + P) % P;
  const k = Uint8Array.from(secret); k[0] &= 248; k[31] = (k[31] & 127) | 64;
  const bits = k.reduceRight((a, b) => a << 8n | BigInt(b), 0n);
  let [x2, z2, x3, z3, swap] = [1n, 0n, 9n, 1n, 0n];
  for (let t = 254n; t >= 0n; t--) {
    const b = bits >> t & 1n;
    if (swap ^ b) [x2, z2, x3, z3] = [x3, z3, x2, z2];
    swap = b;
    const A = x2 + z2, B = x2 - z2, AA = mod(A * A), BB = mod(B * B), E = mod(AA - BB), DA = mod((x3 - z3) * A), CB = mod((x3 + z3) * B);
    x3 = mod((DA + CB) ** 2n); z3 = mod(9n * mod((DA - CB) ** 2n)); x2 = mod(AA * BB); z2 = mod(E * (AA + 121665n * E));
  }
  if (swap) [x2, z2] = [x3, z3];
  let inv = 1n; for (let b = z2, e = P - 2n; e; e >>= 1n, b = mod(b * b)) if (e & 1n) inv = mod(inv * b);
  let u = mod(x2 * inv); const out = new Uint8Array(32);
  for (let i = 0; i < 32; i++) { out[i] = Number(u & 255n); u >>= 8n; }
  return out;
}

export class Me {
  /** rules: rules(core). site: this page's own host, which signed sign-ins are tied to. */
  constructor({ keep, rules, now = clock }) { Object.assign(this, { keep, rules, now, line: Promise.resolve() }); }

  async load() {
    this.device = await this.keep.get('device') || null;
    this.approval = await this.keep.get('approval') || null;
    return this;
  }
  get id() { return this.approval?.id || null; }
  get dev() { return this.device?.dev || null; }

  /** none, waiting (made, not approved), approved, or expired. 'removed' comes from the relays: see Person.standing in pool.mjs. */
  get state() {
    if (!this.device) return 'none';
    if (!this.approval) return 'waiting';
    return this.approval.exp > this.now() ? 'approved' : 'expired';
  }

  /** Makes this browser's keys if it has none. A removed device must call forget() first: its key never counts again. */
  async begin() {
    if (this.device) return this.request();
    const k = await subtle.generateKey(EC, false, ['sign', 'verify']);
    const lock = await subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
    const secret = random(32), iv = random(12);
    const device = { dev: b64u(await subtle.exportKey('raw', k.publicKey)), key: k.privateKey, lock, msg: b64u(x25519Public(secret)),
      msg_secret: { iv, ct: new Uint8Array(await subtle.encrypt({ name: 'AES-GCM', iv }, lock, secret)) } };
    secret.fill(0);
    await this.keep.set('device', device);
    this.device = device;
    return this.request();
  }
  /** What the wallet is asked. The wallet writes the record itself, and shows the person what it says. */
  request(days = DAYS) { return { v: 1, ask: 'social.device.add', dev: this.device.dev, msg: this.device.msg, days }; }

  /** Takes the wallet's answer. It must be a true approval of this very device, whatever brought it here. */
  async accept(record) {
    const t = this.now(), { type } = await this.rules.checkValue(record, t);
    if (type !== 'record' || record.action !== 'social.device.add') throw new Error('That isn’t a device approval.');
    if (record.dev !== this.device?.dev || record.msg !== this.device.msg) throw new Error('That approval is for another device.');
    if (await this.rules.identity(record.by) !== record.id) throw new Error('That approval is signed by the wrong wallet.');
    if (record.exp <= t || record.ts < t - 3600) throw new Error('That approval is too old. Ask the wallet again.');
    if (this.approval && this.approval.id !== record.id) throw new Error('This device already belongs to another identity. Sign out first.');
    await this.keep.set('approval', record);
    this.approval = record;
    return record;
  }

  // Tabs of one browser share one chain, so they take turns.
  turn(f) {
    const run = () => (globalThis.navigator?.locks ? navigator.locks.request('dsocial-chain', f) : f());
    return (this.line = this.line.then(run, run));
  }
  async sign(text) { return b64u(await subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, this.device.key, enc.encode(text))); }

  /** Signs the next thing this device says in public, and puts it in the outbox before anyone sees it. */
  event(kind, fields = {}) {
    return this.turn(async () => {
      if (this.state !== 'approved') throw new Error(this.state === 'expired' ? 'This device’s approval has ended. Approve it again in your wallet.' : 'This device isn’t approved yet.');
      const last = await this.keep.get('chain') || { seq: 0, prev: null, ts: 0 };
      const body = { ...fields, r: b64u(random(16)) };
      const head = { v: 1, id: this.id, dev: this.dev, seq: last.seq + 1, prev: last.prev, kind, ts: Math.max(this.now(), last.ts), body_hash: await sha(canon(body)) };
      const text = this.rules.eventText(head), id = await sha(text), item = { head, body, sig: await this.sign(text) };
      await this.rules.checkValue(item);          // too long, or a field a relay would refuse: better to hear it now
      await this.keep.set(`out:${String(head.seq).padStart(10, '0')}`, { id, item });
      await this.keep.set('chain', { seq: head.seq, prev: id, ts: head.ts });
      return { id, item };
    });
  }
  /** What hasn't reached two relays yet, oldest first. */
  async outbox() { return Promise.all((await this.keep.keys('out:')).map(async (k) => ({ k, ...await this.keep.get(k) }))); }
  sent(k) { return this.keep.del(k); }

  /** Signing in to a relay, or to a website. The words signed name the place, so they are no use anywhere else. */
  async relayAuth(url, nonce) {
    const ts = this.now(), { id, dev } = this;
    return { id, dev, ts, sig: await this.sign('DSOCIAL-AUTH:v1\n' + canon({ relay: url, nonce, ts, id, dev })) };
  }
  async siteAuth(site, nonce) {
    const ts = this.now(), { id, dev } = this;
    return { id, dev, ts, sig: await this.sign('DSOCIAL-SITE:v1\n' + canon({ site, nonce, ts, id, dev })), approval: this.approval };
  }

  /** Signs out for good: the keys, the chats and the outbox on this device are gone. */
  async forget() { await this.keep.wipe(); this.device = this.approval = null; }
}

/** What a wallet must check before it shows a device request. Gives the clean fields, or null. */
export function readRequest(q) {
  if (!q || typeof q !== 'object' || q.v !== 1 || q.ask !== 'social.device.add') return null;
  if (!/^[A-Za-z0-9_-]{87}$/.test(q.dev || '') || !/^[A-Za-z0-9_-]{43}$/.test(q.msg || '')) return null;
  if (!Number.isInteger(q.days) || q.days < 1 || q.days * 86400 > MAX_DEVICE) return null;
  return { dev: q.dev, msg: q.msg, days: q.days };
}
/** The record a wallet signs for it. */
export async function approvalFor(rules, address, q, now = clock()) {
  return { v: 1, action: 'social.device.add', id: await rules.identity(address), by: address, dev: q.dev, msg: q.msg, ts: now, exp: now + q.days * 86400 };
}
export { AHEAD };
