// Made-up people and devices for the tests. Every key is thrown away afterwards.
import http from 'node:http';
import { webcrypto, randomBytes } from 'node:crypto';
import * as W from '../../../store/static/wallet/core.js';
import { canon, sha } from '../../rules/rules.mjs';
import { R } from '../intake.mjs';
import { authText, boxOf } from '../relay.mjs';
import { Link } from '../peer.mjs';

const { subtle } = webcrypto, b64u = (b) => Buffer.from(b).toString('base64url');
export const now = () => Math.floor(Date.now() / 1000);
const EC = { name: 'ECDSA', namedCurve: 'P-256' };

export class Device {
  static async make() {
    const d = new Device(), k = await subtle.generateKey(EC, true, ['sign', 'verify']);
    d.key = k.privateKey; d.dev = b64u(await subtle.exportKey('raw', k.publicKey)); d.msg = b64u(randomBytes(32)); d.seq = 0; d.prev = null;
    return d;
  }
  sign(text) { return subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, this.key, Buffer.from(text)).then(b64u); }
  async event(id, kind, fields = {}, ts = now()) {
    const body = { ...fields, r: b64u(randomBytes(16)) };
    const head = { v: 1, id, dev: this.dev, seq: this.seq + 1, prev: this.prev, kind, ts, body_hash: await sha(canon(body)) };
    const text = R.eventText(head);
    this.seq++; this.prev = await sha(text);
    return { head, body, sig: await this.sign(text) };
  }
}
export const eid = (e) => sha(R.eventText(e.head));

export class Person {
  static async make() {
    const p = new Person();
    p.wallet = await W.generateKey();
    p.id = await R.identity(p.wallet.address);
    p.phone = await Device.make();
    p.approval = await p.approve(p.phone);
    return p;
  }
  async record(fields, ts = now()) {
    const r = { v: 1, id: this.id, by: this.wallet.address, ts, ...fields };
    return { ...r, sig: await W.signMessage(this.wallet, R.recordText(r)) };
  }
  approve(d, { ts = now(), days = 30 } = {}) { return this.record({ action: 'social.device.add', dev: d.dev, msg: d.msg, exp: ts + days * 86400 }, ts); }
  revoke(d, last) { return this.record({ action: 'social.device.revoke', dev: d.dev, last }); }
  /** A recovery record, as the wallet that is in control now would sign it. */
  async onChain(action, fields, wallet = this.wallet) {
    const r = { v: 1, id: this.id, ts: now(), action, seq: (this.seq || 0) + 1, prev: this.tip || null, by: wallet.address, ...fields };
    return this.signed({ ...r, sig: await W.signMessage(wallet, R.recordText(r)) });
  }
  /** Signed by recovery wallets. prev: a record that still counts, or the newest one. */
  async recover(wallets, to, keep = [], { prev = this.tip, seq = this.seq + 1 } = {}) {
    const r = { v: 1, id: this.id, ts: now(), action: 'social.id.recover', seq, prev, to, keep };
    const sigs = await Promise.all([...wallets].sort((a, b) => (a.address < b.address ? -1 : 1)).map(async (w) => ({ by: w.address, sig: await W.signMessage(w, R.recordText(r)) })));
    return this.signed({ ...r, sigs });
  }
  async signed(r) { this.tip = (await R.checkValue(r)).id; this.seq = r.seq; return r; }
  post(text, ts) { return this.phone.event(this.id, 'post', { text }, ts); }
}

/** Stands in for ÐAWG: a chain where a test decides what each block says. */
export class Dogecoin {
  static async start(t, base = 0) {          // base: the height of its first block
    const d = new Dogecoin(); d.base = base; d.blocks = [[]]; d.fork = 0; d.down = false;
    d.http = http.createServer((q, a) => {
      const u = new URL(q.url, 'http://x'), end = (code, j) => { a.writeHead(code, { 'Content-Type': 'application/json' }); a.end(JSON.stringify(j)); };
      if (d.down) return end(503, { error: 'ÐAWG is 9 blocks behind' });
      const from = Number(u.searchParams.get('from') || 0), at = Number(u.searchParams.get('cursor') || 0);
      const all = d.blocks.flatMap((b, h) => b.map((rec, i) => ({ height: base + h, place: i + 1, record: typeof rec === 'string' ? rec : canon(rec) })));
      const list = u.searchParams.has('cursor') ? all.slice(at) : all.filter((r) => r.height >= from), skip = all.length - list.length;
      end(200, { block_count: base + d.blocks.length, block_hash: `${d.blocks.length}:${d.fork}`, records: list.slice(0, 2), next_cursor: list.length > 2 ? String(skip + 2) : null });
    });
    await new Promise((ok) => d.http.listen(0, '127.0.0.1', ok));
    d.url = `http://127.0.0.1:${d.http.address().port}`;
    t?.after(() => d.http.close());
    return d;
  }
  /** One block with these records. Returns its height. */
  add(...records) { return this.base + this.blocks.push(records) - 1; }
  wait(n) { for (let i = 0; i < n; i++) this.blocks.push([]); }
  drop(n) { this.blocks.splice(-n); this.fork++; }
}

/** An app connected to one relay. */
export class App extends Link {
  static async open(port) { const a = new App(`ws://127.0.0.1:${port}/dsocial`); await a.ready; return a; }
  async put(item) { const a = await this.ask('put', { item }); return a.r || a.no; }
  async posts(f = {}) { return (await this.ask('get', { kinds: ['post'], ...f })).items; }
  async auth(person, device = person.phone, { relay = this.hello.url, nonce = this.hello.nonce, ts = now() } = {}) {
    const a = await this.ask('auth', { id: person.id, dev: device.dev, ts, sig: await device.sign(authText(relay, nonce, ts, person.id, device.dev)) });
    if (a.nonce) this.hello.nonce = a.nonce;
    return a.r || a.no;
  }
}
export const drop = async (device, salt, text, seconds = 3600) => ({ v: 1, to: await boxOf(device.dev, salt), exp: now() + seconds, ct: b64u(Buffer.from(text)) });
export async function until(f, ms = 8000) { const end = Date.now() + ms; for (;;) { const r = await f(); if (r) return r; if (Date.now() > end) throw new Error('waited too long'); await new Promise((ok) => setTimeout(ok, 25)); } }
