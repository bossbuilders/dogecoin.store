// ÐSocial rules, version 1 (docs: dsocial/spec/DSOCIAL-1.md). The JavaScript checker, for browsers and Node.
//
// Python (dsocial_rules.py) and Rust (rust/) hold the same rules, written separately. All three must give the same
// answer for every line of dsocial/spec/vectors.jsonl. Change none of them alone.
//
// No outside packages. Dogecoin signatures come from ÐWallet's own core.js, which the caller passes in:
//   import * as core from '…/wallet/core.js'; const R = rules(core);
const subtle = globalThis.crypto.subtle;
const enc = new TextEncoder();

export const MAX_BYTES = 32768, AHEAD = 600, MAX_DEVICE = 31536000, MAX_DROP = 2592000, RECOVERY_WAIT = 10080;
const MAX_KEEP = 16, MAX_SIGS = 15, DEPTH = 32;
const KEY = /^[a-z][a-z0-9_]{0,31}$/;

/** Why something was refused: json, size, shape, time, body or signature. */
export class Refused extends Error {
  constructor(why, detail = why) { super(detail); this.why = why; }
}
const no = (why, detail) => { throw new Refused(why, detail); };

// ---------- strict JSON ----------
// JSON.parse keeps the last of two equal keys and rounds large numbers, so the text is read here instead.
// `depth` is only for a frame that carries an item; items themselves are held to DEPTH again when they are checked.
export function parse(text, depth = DEPTH) {
  let i = 0;
  const bad = (m) => no('json', m);
  const ws = () => { while (' \n\t\r'.includes(text[i] || 'x')) i++; };
  const word = (w, v) => (text.startsWith(w, i) ? (i += w.length, v) : bad('not JSON'));
  const hex4 = () => { const h = text.slice(i, i + 4); if (!/^[0-9a-fA-F]{4}$/.test(h)) bad('bad escape'); i += 4; return parseInt(h, 16); };
  function string() {
    let out = ''; i++;
    for (;;) {
      const c = text[i++];
      if (c === undefined) bad('unfinished string');
      if (c === '"') return out.isWellFormed() ? out : bad('broken text');
      if (c < ' ') bad('control character');
      if (c !== '\\') { out += c; continue; }
      const e = text[i++], k = '"\\/bfnrt'.indexOf(e || 'x');
      if (k >= 0) out += '"\\/\b\f\n\r\t'[k];
      else if (e === 'u') {
        const u = hex4();
        if (u >= 0xd800 && u < 0xdc00) {         // both halves must be written as escapes
          if (text.slice(i, i + 2) !== '\\u') bad('broken text');
          i += 2; out += String.fromCharCode(u, hex4());
        } else out += String.fromCharCode(u);
      } else bad('bad escape');
    }
  }
  function value(left) {
    if (!left) bad('nested too deeply');
    const c = text[i];
    if (c === '"') return string();
    if (c === '{' || c === '[') {
      const arr = c === '[', end = arr ? ']' : '}', out = arr ? [] : Object.create(null);
      i++; ws();
      if (text[i] === end) { i++; return out; }
      for (;;) {
        ws();
        if (arr) out.push(value(left - 1));
        else {
          if (text[i] !== '"') bad('keys must be strings');
          const k = string();
          if (!KEY.test(k)) bad('bad key');
          if (k in out) bad('a key appears twice');
          ws(); if (text[i++] !== ':') bad('not JSON');
          ws(); out[k] = value(left - 1);
        }
        ws();
        const d = text[i++];
        if (d === end) return out;
        if (d !== ',') bad('not JSON');
      }
    }
    if (c === 't') return word('true', true);
    if (c === 'f') return word('false', false);
    if (c === 'n') return word('null', null);
    const m = /-?[0-9]+/y; m.lastIndex = i;
    const n = m.exec(text)?.[0];
    if (!n || /^-?0[0-9]/.test(n)) bad('not JSON');
    i += n.length;
    if ('.eE'.includes(text[i] || 'x') || !Number.isSafeInteger(Number(n))) bad('whole numbers only, within the safe range');
    return Number(n) || 0;                       // -0 reads as 0
  }
  if (typeof text !== 'string') bad('not text');
  ws(); const v = value(depth); ws();
  return i === text.length ? v : bad('extra text');
}

// The one way to write a value as text, which signatures and hashes cover.
export function canon(v, depth = DEPTH) {
  if (!depth) no('json', 'nested too deeply');
  if (v === null || typeof v === 'boolean') return String(v);
  if (typeof v === 'string') return v.isWellFormed() ? JSON.stringify(v) : no('json', 'broken text');
  if (typeof v === 'number') return Number.isSafeInteger(v) ? String(v) : no('json', 'whole numbers only');
  if (Array.isArray(v)) return '[' + v.map((x) => canon(x, depth - 1)).join(',') + ']';
  if (typeof v !== 'object') no('json', 'not a JSON value');
  return '{' + Object.keys(v).sort().map((k) => (KEY.test(k) ? JSON.stringify(k) + ':' + canon(v[k], depth - 1) : no('json', 'bad key'))).join(',') + '}';
}

// ---------- small checks ----------
const hexOf = (b) => Array.from(new Uint8Array(b), (x) => x.toString(16).padStart(2, '0')).join('');
export const sha = async (t) => hexOf(await subtle.digest('SHA-256', enc.encode(t)));
const isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
const isInt = (v, min = 1) => Number.isSafeInteger(v) && v >= min;
const isHash = (v) => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v);
const isId = (v) => typeof v === 'string' && /^ds1[0-9a-f]{40}$/.test(v);
const isName = (v) => typeof v === 'string' && /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.(doge|dogecoin)$/.test(v);
const only = (o, keys) => isObj(o) && Object.keys(o).sort().join() === [...keys].sort().join();
// base64 with exactly one spelling for the bytes, or null
function un64(s, url) {
  if (typeof s !== 'string' || !(url ? /^[A-Za-z0-9_-]+$/ : /^[A-Za-z0-9+/]+={0,2}$/).test(s)) return null;
  const std = url ? s.replaceAll('-', '+').replaceAll('_', '/') + '='.repeat((4 - s.length % 4) % 4) : s;
  try { const b = atob(std); return btoa(b) === std ? Uint8Array.from(b, (c) => c.charCodeAt(0)) : null; } catch { return null; }
}
const bytesOf = (s, n) => { const b = un64(s, true); return b && b.length === n ? b : null; };
const ascending = (list, of) => list.every((x, i) => !i || of(list[i - 1]) < of(x));

// Is this 33-byte key a point on secp256k1?
const P = (1n << 256n) - (1n << 32n) - 977n;
function onCurve(hex) {
  if (!/^0[23][0-9a-f]{64}$/.test(hex)) return false;
  const x = BigInt('0x' + hex.slice(2)); if (x >= P) return false;
  let b = (x * x % P * x + 7n) % P, r = 1n;
  for (let e = (P - 1n) >> 1n; e; e >>= 1n) { if (e & 1n) r = r * b % P; b = b * b % P; }
  return r === 1n;
}
// { m, keys } of a shared-wallet script, by the same rules as the ÐWorld engine (world/src/shared.rs); null for anything else
function members(h) {
  const keyAt = '21(0[23][0-9a-f]{64})';
  let inner = h, backup = null;
  if (h.startsWith('63')) {
    const q = new RegExp(`^63(5[1-9a-f](?:21.{66})+5[1-9a-f]ae)67(0[1-5])((?:[0-9a-f]{2})*)b175${keyAt}ac68$`).exec(h);
    if (!q || q[3].length !== 2 * parseInt(q[2], 16)) return null;
    const n = q[3].match(/../g).map((x) => parseInt(x, 16)), top = n.length - 1;
    if (n[top] & 0x80 || (n[top] === 0 && !(top && n[top - 1] & 0x80))) return null;
    if (n.reduceRight((v, b) => v * 256 + b, 0) > 0xffffffff || !onCurve(q[4])) return null;
    inner = q[1]; backup = q[4];
  }
  const q = new RegExp(`^(5[1-9a-f])((?:${keyAt})+)(5[1-9a-f])ae$`).exec(inner);
  if (!q) return null;
  const m = parseInt(q[1], 16) - 0x50, keys = q[2].match(/.{68}/g).map((x) => x.slice(2)), n = parseInt(q.at(-1), 16) - 0x50;
  if (keys.length !== n || m > n || new Set(keys).size !== n || !keys.every(onCurve)) return null;
  if (backup && (n > 13 || keys.includes(backup) || !ascending(keys, (k) => k))) return null;
  return { m, keys };
}

const RECORDS = {
  'social.device.add': ['dev', 'msg', 'exp'],
  'social.device.revoke': ['dev', 'last'],
  'social.name.bind': ['name'],
  'social.id.recovery': ['seq', 'prev', 'addresses', 'need'],
  'social.id.rotate': ['seq', 'prev', 'to', 'keep'],
  'social.id.recover': ['seq', 'prev', 'to', 'keep'],
};
export const REPLACED = { profile: 'id', relays: 'id', follow: 'id', keys: 'dev', relay: 'dev' };

export function rules(core) {
  const isAddress = async (a) => typeof a === 'string' && /^[1-9A-HJ-NP-Za-km-z]{34}$/.test(a) && core.isAddress(a);
  const kindOf = async (a) => (await core.decodeAddress(a)).type;
  const device = async (s) => {
    const raw = bytesOf(s, 65);
    if (!raw || raw[0] !== 4) return null;
    return subtle.importKey('raw', raw, { name: 'ECDSA', namedCurve: 'P-256' }, false, ['verify']).catch(() => null);
  };
  const walletSig = (s) => typeof s === 'string' && s.length === 88 && un64(s, false)?.length === 65;
  const signed = async (address, text, sig) => { try { return await core.verifyMessage(address, text, sig); } catch { return false; } };

  /** An identity's ID, from a wallet address or an executive card's inscription ID. */
  async function identity(origin) {
    const card = typeof origin === 'string' && /^[0-9a-f]{64}i(0|[1-9][0-9]{0,8})$/.test(origin);
    if (!card && !await isAddress(origin)) no('shape', 'not an address or an inscription');
    return 'ds1' + (await sha(`DSOCIAL-ID:v1\n${card ? 'card' : 'addr'}:${origin}`)).slice(0, 40);
  }

  const recordText = ({ sig, sigs, ...rest }) => 'DOGE-ACTION:v1\n' + canon(rest);
  const eventText = (head) => 'DSOCIAL-EVENT:v1\n' + canon(head);

  async function record(r, now) {
    const bad = (m) => no('shape', m);
    const own = typeof r.action === 'string' && Object.hasOwn(RECORDS, r.action) ? RECORDS[r.action] : bad('unknown action');
    const many = r.action === 'social.id.recover';
    const base = ['v', 'action', 'id', 'ts', ...own];
    if (r.v !== 1 || !isId(r.id) || !isInt(r.ts)) bad('v, id or ts');
    let shared = false;
    if (!many) { if (!await isAddress(r.by)) bad('by'); shared = await kindOf(r.by) === 'p2sh'; }
    if (!only(r, [...base, ...(many ? ['sigs'] : shared ? ['by', 'redeem', 'sigs'] : ['by', 'sig'])])) bad('fields');
    if (own.includes('dev') && !await device(r.dev)) bad('dev');
    if (own.includes('msg') && !bytesOf(r.msg, 32)) bad('msg');
    if (own.includes('exp') && !(isInt(r.exp) && r.exp > r.ts && r.exp - r.ts <= MAX_DEVICE)) bad('exp');
    if (own.includes('last') && r.last !== null && !isHash(r.last)) bad('last');
    if (own.includes('name') && !isName(r.name)) bad('name');
    if (own.includes('seq') && !(isInt(r.seq) && (r.prev === null ? r.seq === 1 : isHash(r.prev) && r.seq > 1))) bad('seq or prev');
    if (own.includes('addresses')) {
      const a = r.addresses;
      if (!Array.isArray(a) || a.length > MAX_SIGS) bad('addresses');
      for (const x of a) if (!await isAddress(x) || await kindOf(x) !== 'p2pkh') bad('addresses');
      if (!ascending(a, (x) => x) || !(a.length ? isInt(r.need) && r.need <= a.length : r.need === 0)) bad('addresses or need');
    }
    if (own.includes('to')) {
      if (!await isAddress(r.to) || r.to === r.by) bad('to');
      if (!Array.isArray(r.keep) || r.keep.length > MAX_KEEP) bad('keep');
      for (const k of r.keep) if (!only(k, ['dev', 'last']) || !isHash(k.last) || !await device(k.dev)) bad('keep');
      if (!ascending(r.keep, (k) => k.dev)) bad('keep');
    }
    if (many || shared) {
      const who = many ? 'by' : 'pub';
      if (!Array.isArray(r.sigs) || !r.sigs.length || r.sigs.length > MAX_SIGS) bad('sigs');
      for (const s of r.sigs) {
        if (!only(s, [who, 'sig']) || !walletSig(s.sig)) bad('sigs');
        if (many ? !await isAddress(s.by) || await kindOf(s.by) !== 'p2pkh' : typeof s.pub !== 'string' || !/^0[23][0-9a-f]{64}$/.test(s.pub)) bad('sigs');
      }
      if (!ascending(r.sigs, (s) => s[who])) bad('sigs');
      if (shared && !(typeof r.redeem === 'string' && /^([0-9a-f]{2}){37,520}$/.test(r.redeem))) bad('redeem');
    } else if (!walletSig(r.sig)) bad('sig');
    if (now !== undefined && r.ts > now + AHEAD) no('time');

    const text = recordText(r);
    if (many) { for (const s of r.sigs) if (!await signed(s.by, text, s.sig)) no('signature'); }
    else if (!shared) { if (!await signed(r.by, text, r.sig)) no('signature'); }
    else {
      const raw = core.unhex(r.redeem), w = members(r.redeem);
      if (!w || await core.multisigAddress(raw) !== r.by || r.sigs.length < w.m) no('signature');
      for (const s of r.sigs) if (!w.keys.includes(s.pub) || !await signed(await core.addressFromPub(core.unhex(s.pub)), text, s.sig)) no('signature');
    }
    return { type: 'record', id: await sha(text) };
  }

  async function event(e, now) {
    const bad = (m) => no('shape', m), h = e.head;
    if (!only(e, 'body' in e ? ['head', 'body', 'sig'] : ['head', 'sig'])) bad('fields');
    if (!only(h, ['v', 'id', 'dev', 'seq', 'prev', 'kind', 'ts', 'body_hash'])) bad('head');
    if (h.v !== 1 || !isId(h.id) || !isInt(h.ts) || !isHash(h.body_hash) || typeof h.kind !== 'string' || !KEY.test(h.kind)) bad('head');
    if (!(isInt(h.seq) && (h.prev === null ? h.seq === 1 : isHash(h.prev) && h.seq > 1))) bad('seq or prev');
    const key = await device(h.dev), sig = bytesOf(e.sig, 64);
    if (!key || !sig) bad('dev or sig');
    if ('body' in e && !(isObj(e.body) && bytesOf(e.body.r, 16))) bad('body');
    if (now !== undefined && h.ts > now + AHEAD) no('time');
    if ('body' in e && await sha(canon(e.body)) !== h.body_hash) no('body');
    const text = eventText(h);
    if (!await subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, key, sig, enc.encode(text))) no('signature');
    return { type: 'event', id: await sha(text) };
  }

  async function drop(d, now) {
    if (!only(d, ['v', 'to', 'exp', 'ct']) || d.v !== 1 || !isHash(d.to) || !isInt(d.exp) || !un64(d.ct, true)) no('shape');
    if (now !== undefined && (d.exp <= now || d.exp > now + MAX_DROP)) no('time');
    return { type: 'drop', id: await sha('DSOCIAL-DROP:v1\n' + canon(d)) };
  }

  /** Checks one record, event or drop on its own. Gives {type, id} or throws Refused. Leave `now` out to skip the clock. */
  async function checkValue(v, now) {
    if (enc.encode(canon(v)).length > MAX_BYTES) no('size');
    if (!isObj(v)) no('shape');
    if ('head' in v) return event(v, now);
    if ('action' in v) return record(v, now);
    return drop(v, now);
  }
  const check = async (text, now) => checkValue(parse(text), now);
  const seen = new WeakMap();                     // frozen items can't change, so their signatures are checked once
  const tried = async (v) => {
    if (seen.has(v)) return seen.get(v);
    let r = null;
    try { r = await checkValue(v); } catch (x) { if (!(x instanceof Refused)) throw x; }
    if (Object.isFrozen(v) && Object.isFrozen(v.head)) seen.set(v, r);
    return r;
  };

  /**
   * Who controls an identity, from its records on Dogecoin in chain order: entries = [{height, rec}], up to block `at`.
   * Records that don't count are passed over. counted(entry) hears each one that does.
   */
  async function control(address, entries, at, counted = () => {}) {
    const id = await identity(address);
    const s = { controller: address, tip: null, seq: 0, recovery: null, pending: null, kept: [] };
    const past = new Map([[null, { n: 0, seq: 0, kept: [] }]]);
    let recovered = 0;                            // where the last recovery stands in `past`
    const settle = (height) => {
      if (s.pending && height >= s.pending.from) { s.recovery = s.pending.addresses.length ? { addresses: s.pending.addresses, need: s.pending.need } : null; s.pending = null; }
    };
    for (const entry of entries) {
      const { height, rec } = entry;
      if (height > at) break;
      const ok = await tried(rec);
      if (ok?.type !== 'record' || rec.id !== id || past.has(ok.id)) continue;
      settle(height);
      const next = rec.by === s.controller && rec.prev === s.tip && rec.seq === s.seq + 1;
      if (rec.action === 'social.id.recovery' && next) {
        const set = { addresses: rec.addresses, need: rec.need };
        if (s.recovery) s.pending = { ...set, from: height + RECOVERY_WAIT };
        else if (set.addresses.length) s.recovery = set;
      } else if (rec.action === 'social.id.rotate' && next) {
        s.controller = rec.to; s.kept = [...s.kept, ...rec.keep];
      } else if (rec.action === 'social.id.recover' && s.recovery) {
        const from = past.get(rec.prev);
        if (!from || from.n < recovered || rec.seq !== from.seq + 1) continue;
        if (rec.sigs.length < s.recovery.need || !rec.sigs.every((x) => s.recovery.addresses.includes(x.by))) continue;
        s.controller = rec.to; s.kept = [...from.kept, ...rec.keep]; s.pending = null; recovered = past.size;
      } else continue;
      s.tip = ok.id; s.seq = rec.seq;
      past.set(ok.id, { n: past.size, seq: rec.seq, kept: s.kept });
      counted(entry);
    }
    settle(at);
    return { id, ...s };
  }

  /** The IDs of the events that count for an identity, out of the given ones, and which of them are current. */
  async function history({ id, controller, kept, records, events }) {
    const adds = [], ends = [], known = new Map();
    for (const r of records) {
      if ((await tried(r))?.type !== 'record' || r.id !== id || r.by !== controller) continue;
      if (r.action === 'social.device.add') adds.push(r);
      if (r.action === 'social.device.revoke') ends.push(r);
    }
    for (const e of events) { const ok = await tried(e); if (ok?.type === 'event' && e.head.id === id) known.set(ok.id, e.head); }
    const upTo = ({ dev, last }) => {             // a device's own chain, back from its last genuine event
      const out = new Set();
      for (let h = known.get(last), at = last; h && h.dev === dev;) {
        out.add(at);
        const p = known.get(h.prev);
        if (!p || p.seq !== h.seq - 1) break;
        at = h.prev; h = p;
      }
      return out;
    };
    const keeps = kept.map(upTo), stops = ends.map((r) => [r.dev, upTo(r)]);
    const counted = [], best = new Map();
    for (const [eid, h] of known) {
      const allowed = keeps.some((k) => k.has(eid)) || adds.some((a) => a.dev === h.dev && h.ts >= a.ts - AHEAD && h.ts <= a.exp);
      if (!allowed || stops.some(([dev, k]) => dev === h.dev && !k.has(eid))) continue;
      counted.push(eid);
      if (!Object.hasOwn(REPLACED, h.kind)) continue;
      const slot = h.kind + ':' + h[REPLACED[h.kind]], b = best.get(slot);
      if (!b || h.ts > b.ts || (h.ts === b.ts && eid < b.eid)) best.set(slot, { ts: h.ts, eid });
    }
    return { counted: counted.sort(), current: [...best.values()].map((b) => b.eid).sort() };
  }

  return { identity, check, checkValue, control, history, recordText, eventText };
}
