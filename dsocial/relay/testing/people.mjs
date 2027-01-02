// Made-up people and devices for the tests. Every key is thrown away afterwards.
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
  post(text, ts) { return this.phone.event(this.id, 'post', { text }, ts); }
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
