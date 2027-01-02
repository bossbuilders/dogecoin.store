// The ÐSocial relay: takes in signed items and encrypted drops, answers apps, serves files. Read README.md beside this.
//
// No outside packages. It never needs, sees or asks for a wallet key, and it logs counts, never contents or addresses.
import http from 'node:http';
import { createHash, randomBytes, webcrypto } from 'node:crypto';
import { accept } from './ws.mjs';
import { Store, cidOf, isCid, eventText } from './store.mjs';
import { Intake, R } from './intake.mjs';
import { Chain } from './chain.mjs';
import { parse, canon, sha, REPLACED, AHEAD } from '../rules/rules.mjs';

const { subtle } = webcrypto;
export const PIECE = 262144, FRAME_DEPTH = 36;
const FILE_KEEP = 30 * 86400, GB = 1e9;
export const LIMITS = {
  storage: 20 * GB, traffic: 50 * GB,                       // bytes, traffic per day
  perDay: 500, perId: 200000, records: 200,                 // one identity: events dated on one day, in all, device approvals
  perBox: 2000, boxes: 500, filesPerDay: 200e6,             // one mailbox, one device, one identity
  connections: 2000, perIp: 30, subs: 20,
  burst: 300, perSecond: 10, fileBurst: 1000, filePerSecond: 20,   // one address on the internet
};
// How full the disk may be for each kind of thing. The last space is kept for device removals and deletes.
const ROOM = { file: 0.8, drop: 0.9, event: 0.95, record: 0.98 };

const b64u = (b) => Buffer.from(b).toString('base64url');
const isHash = (v) => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v);
const isId = (v) => typeof v === 'string' && /^ds1[0-9a-f]{40}$/.test(v);
const isInt = (v) => Number.isSafeInteger(v) && v >= 0;
const listOf = (v, most, ok) => Array.isArray(v) && v.length > 0 && v.length <= most && v.every(ok);
const marks = (n) => Array(n).fill('?').join();
export const authText = (relay, nonce, ts, id, dev) => 'DSOCIAL-AUTH:v1\n' + canon({ relay, nonce, ts, id, dev });
export const boxOf = (dev, salt) => sha(`DSOCIAL-BOX:v1\n${dev}\n${salt}`);

class Buckets {
  constructor(burst, perSecond) { Object.assign(this, { burst, perSecond, all: new Map() }); }
  take(key, cost = 1) {
    const now = Date.now(), b = this.all.get(key) || { left: this.burst, at: now };
    b.left = Math.min(this.burst, b.left + (now - b.at) / 1000 * this.perSecond); b.at = now;
    this.all.set(key, b);
    if (b.left < cost) return false;
    b.left -= cost; return true;
  }
  tidy() { const t = Date.now() - this.burst / this.perSecond * 1000; for (const [k, b] of this.all) if (b.at < t) this.all.delete(k); }
}

/** The relay's own two keys, made on first use. */
export async function makeKey() {
  const k = await subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, true, ['sign', 'verify']);
  const m = await subtle.generateKey({ name: 'X25519' }, true, ['deriveBits']);
  return { key: await subtle.exportKey('jwk', k.privateKey), dev: b64u(await subtle.exportKey('raw', k.publicKey)),
    msg_key: await subtle.exportKey('jwk', m.privateKey), msg: b64u(await subtle.exportKey('raw', m.publicKey)) };
}

const FILTER = ['authors', 'kinds', 're', 'place', 'since', 'until'];
function filterOf(q) {
  if (q.authors !== undefined && !listOf(q.authors, 500, isId)) return null;
  if (q.kinds !== undefined && !listOf(q.kinds, 30, (k) => typeof k === 'string' && k.length <= 32)) return null;
  if (q.re !== undefined && !listOf(q.re, 100, isHash)) return null;
  if (q.place !== undefined && (typeof q.place !== 'string' || q.place.length > 80)) return null;
  if ((q.since !== undefined && !isInt(q.since)) || (q.until !== undefined && !isInt(q.until))) return null;
  return Object.fromEntries(FILTER.filter((k) => q[k] !== undefined).map((k) => [k, q[k]]));
}
const fits = (f, e) => (!f.authors || f.authors.includes(e.head.id)) && (!f.kinds || f.kinds.includes(e.head.kind)) && (!f.re || f.re.includes(e.body.re))
  && (f.place === undefined || f.place === e.body.place) && !(f.since > e.head.ts) && !(f.until < e.head.ts);

export class Relay {
  /** { dir, key, url, proxy, limits, clock, log, dawg }. url is the public wss:// address, or '' for a home node. dawg: ÐAWG's address. */
  constructor({ dir, key, url = '', proxy = false, dawg = '', limits = {}, clock = () => Math.floor(Date.now() / 1000), log = () => {} }) {
    this.limits = { ...LIMITS, ...limits };
    Object.assign(this, { key, url, proxy, clock, log, conns: new Set(), ips: new Map(), tickets: new Map(), refusals: {} });
    this.store = new Store(dir);
    this.in = new Intake(this.store, this.limits, { room: (kind) => this.room(kind), clock: () => this.clock(), reads: () => this.chain?.height != null });
    this.chain = dawg ? new Chain(this, dawg) : null;
    this.rate = new Buckets(this.limits.burst, this.limits.perSecond);
    this.fileRate = new Buckets(this.limits.fileBurst, this.limits.filePerSecond);
    const sent = JSON.parse(this.store.one("SELECT v FROM meta WHERE k='sent'")?.v || '{"day":0,"bytes":0}');
    this.sent = sent;
    this.in.onevent = (e) => this.tell(e);
    this.in.ondrop = (item, did, dev) => this.deliver(item, did, dev);
    this.http = http.createServer((q, a) => this.web(q, a).catch((e) => { this.log(`request failed: ${e.name}`); if (!a.headersSent) a.writeHead(500); a.end(); }));
    this.http.headersTimeout = 10000; this.http.requestTimeout = 60000;
    this.http.on('upgrade', (q, s) => this.open(q, s));
  }
  async listen(port, host = '127.0.0.1') {
    await new Promise((ok, bad) => { this.http.once('error', bad); this.http.listen(port, host, ok); });
    this.timers = [setInterval(() => this.beat(), 30000), setInterval(() => this.tidy(), 600000)];
    this.tidy();
    this.chain?.start();
    return this.http.address().port;
  }
  async stop() {
    this.timers?.forEach(clearInterval);
    await this.chain?.stop();
    for (const c of [...this.conns]) c.ws.close(1001, 'relay stopping');
    this.http.closeAllConnections?.();
    await new Promise((ok) => this.http.close(ok));
    this.saveSent();
    this.store.close();
  }

  // ---------- housekeeping ----------
  beat() {
    for (const c of [...this.conns]) {
      if (Date.now() - c.ws.heard > 90000) c.ws.close(1001, 'silent'); else c.ws.ping();
      if (c.waiting && Date.now() - c.waiting.at > 45000) this.answerSince(c);       // an empty answer, so both sides know the line is alive
    }
  }
  tidy() {
    this.store.sweep(this.clock());
    this.rate.tidy(); this.fileRate.tidy();
    for (const [k, t] of this.tickets) if (t.end < this.clock()) this.tickets.delete(k);
    this.saveSent();
    this.announce().catch((e) => this.log(`announcing failed: ${e.name}`));
  }
  saveSent() { this.store.run("INSERT INTO meta VALUES ('sent',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", JSON.stringify(this.sent)); }
  count(bytes) { const day = Math.floor(this.clock() / 86400); if (this.sent.day !== day) this.sent = { day, bytes: 0 }; return (this.sent.bytes += bytes); }
  room(kind) {
    if (!(this.usedAt > Date.now() - 2000)) { this.used = this.store.used(); this.usedAt = Date.now(); }
    return this.used < this.limits.storage * ROOM[kind];
  }

  /** Puts out this relay's signed notice, once its operator's wallet has approved its key. */
  async announce() {
    if (!this.url || !this.key) return;
    const now = this.clock(), { dev } = this.key;
    const by = this.store.all("SELECT id FROM records WHERE dev=? AND action='social.device.add' ORDER BY ts", dev).find(({ id }) => this.in.approved(id, dev, now));
    const last = this.store.one('SELECT eid,seq,ts,body FROM events WHERE dev=? ORDER BY seq DESC LIMIT 1', dev);
    if (!by || (last && last.ts > now - 86400 && last.body?.includes(canon(this.url)))) return;
    const body = { url: this.url, roles: ['relay', 'files'], storage: this.limits.storage, r: b64u(randomBytes(16)) };
    const head = { v: 1, id: by.id, dev, seq: (last?.seq || 0) + 1, prev: last?.eid || null, kind: 'relay', ts: now, body_hash: await sha(canon(body)) };
    const k = await subtle.importKey('jwk', this.key.key, { name: 'ECDSA', namedCurve: 'P-256' }, false, ['sign']);
    const sig = b64u(await subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, k, Buffer.from(R.eventText(head))));
    const r = await this.put({ head, body, sig });
    this.log(r === 'ok' ? 'announced this relay' : `couldn't announce this relay: ${r}`);
  }

  // ---------- items in and out ----------
  async put(item) {
    const r = await this.in.put(item, this.clock());
    if (r !== 'ok' && r !== 'have') this.refusals[r] = (this.refusals[r] || 0) + 1;
    if (r === 'ok') for (const c of this.conns) if (c.waiting) this.answerSince(c);
    return r;
  }
  tell(e) {
    let text;
    for (const c of this.conns) for (const [q, f] of c.subs) if (fits(f, e)) c.say(`{"t":"event","q":${q},"item":${text ??= canon(e)}}`);
  }
  deliver(item, did, dev) {
    for (const c of this.conns) if (c.live && c.who?.dev === dev && this.allowed(c)) c.say(`{"t":"drop","id":"${did}","item":${item}}`);
  }
  allowed(c) { return !!c.who && this.in.approved(c.who.id, c.who.dev, this.clock()); }

  find(f, { limit, before, current, heads }) {
    const where = ['live=1'], a = [];
    const any = (col, list) => { where.push(`${col} IN (${marks(list.length)})`); a.push(...list); };
    if (f.authors) any('id', f.authors);
    if (f.kinds) any('kind', f.kinds);
    if (f.re) any('re', f.re);
    if (f.place !== undefined) { where.push('place=?'); a.push(f.place); }
    if (f.since !== undefined) { where.push('ts>=?'); a.push(f.since); }
    if (f.until !== undefined) { where.push('ts<=?'); a.push(f.until); }
    if (before) { where.push('(ts<? OR (ts=? AND eid>?))'); a.push(before.ts, before.ts, before.id); }
    if (!heads) where.push('body IS NOT NULL');
    if (current) {                                // only the newest profile, follow list and so on of each person
      const slots = Object.entries(REPLACED).map(([k, by]) => `(e.kind='${k}' AND n.${by}=e.${by})`).join(' OR ');
      where.push(`NOT EXISTS (SELECT 1 FROM events n WHERE n.live=1 AND n.id=e.id AND n.kind=e.kind AND (${slots}) AND (n.ts>e.ts OR (n.ts=e.ts AND n.eid<e.eid)))`);
    }
    return this.store.db.prepare(`SELECT head,sig,body FROM events e WHERE ${where.join(' AND ')} ORDER BY ts DESC, eid LIMIT ?`).all(...a, limit);
  }

  answerSince(c) {
    const { q, after } = c.waiting, items = [];
    let n = after, size = 0;
    for (const l of this.store.all('SELECT n,type,id FROM log WHERE n>? ORDER BY n LIMIT 200', after)) {
      const item = this.store.item(l.type, l.id);
      n = l.n;
      if (item) { items.push(item); size += item.length; }
      if (size > 500000) break;
    }
    c.waiting = null;
    c.say(`{"t":"re","q":${q},"after":${n},"items":[${items.join()}]}`);
  }

  // ---------- WebSocket ----------
  ipOf(q) {
    const ip = (this.proxy && String(q.headers['x-forwarded-for'] || '').split(',').at(-1).trim()) || q.socket.remoteAddress || '';
    return ip.includes(':') && !ip.startsWith('::ffff:') ? ip.split(':').slice(0, 4).join(':') : ip;     // one IPv6 home has a whole /64
  }
  open(req, socket) {
    const ip = this.ipOf(req), n = this.ips.get(ip) || 0;
    if (new URL(req.url, 'http://x').pathname !== '/dsocial' || this.conns.size >= this.limits.connections || n >= this.limits.perIp || !this.rate.take(ip, 3)) {
      socket.end('HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\n\r\n'); return;
    }
    const ws = accept(req, socket, { maxMessage: 65536, maxWaiting: 4_000_000 });
    if (!ws) return;
    const c = { ws, ip, subs: new Map(), nonce: b64u(randomBytes(24)), who: null, live: false, waiting: null, busy: 0, line: Promise.resolve(),
      say: (text) => { this.count(text.length); ws.send(text); } };
    this.conns.add(c); this.ips.set(ip, n + 1);
    ws.onclose = () => {
      this.conns.delete(c);
      const m = this.ips.get(ip) - 1; if (m) this.ips.set(ip, m); else this.ips.delete(ip);
    };
    ws.onmessage = (text) => {                    // one at a time, in order; a sender that runs ahead is made to wait
      if (++c.busy > 64) socket.pause();
      c.line = c.line.then(() => this.frame(c, text)).catch((e) => { this.log(`frame failed: ${e.name}`); ws.close(1011, 'error'); })
        .finally(() => { if (--c.busy < 16) socket.resume(); });
    };
    const { storage, perDay, perBox } = this.limits;
    c.say(JSON.stringify({ t: 'hello', v: 1, relay: this.key?.dev || null, url: this.url, epoch: this.store.epoch, top: this.store.top(), nonce: c.nonce, time: this.clock(),
      limits: { storage, per_day: perDay, per_box: perBox, piece: PIECE, item: 32768 } }));
  }

  async frame(c, text) {
    if (c.ws.closed) return;
    let m;
    try { m = parse(text, FRAME_DEPTH); } catch { m = null; }
    if (!m || typeof m !== 'object' || Array.isArray(m) || typeof m.t !== 'string' || !isInt(m.q)) return c.ws.close(1008, 'not a frame');
    const no = (why) => c.say(JSON.stringify({ t: 're', q: m.q, no: why }));
    const re = (o = {}) => c.say(JSON.stringify({ t: 're', q: m.q, ...o }));
    const act = Object.hasOwn(FRAMES, m.t) ? FRAMES[m.t] : null;
    if (!act) return no('frame');
    const cost = m.t === 'put' && m.item?.action ? 5 * Math.max(1, Math.min(15, m.item.sigs?.length || 1)) : act.cost || 1;
    if (!this.rate.take(c.ip, cost)) return no('slow');
    if (act.signed && !this.allowed(c)) return no('auth');
    return act.run.call(this, c, m, re, no);
  }

  // ---------- HTTP: files and health ----------
  /** The approvals and removals that count now, and what Dogecoin says about who is in control (null when this relay doesn't know). */
  recordsOf(ids) {
    const items = this.store.db.prepare(`SELECT item FROM records WHERE live=1 AND id IN (${marks(ids.length)}) ORDER BY ts`).all(...ids).map((r) => r.item), c = this.chain?.of(ids);
    return `"chain":${c ? `{"at":${c.at},"entries":[${c.entries.map((e) => `{"height":${e.height},"place":${e.place},"rec":${e.item}}`).join()}]}` : null},"items":[${items.join()}]`;
  }

  async web(req, res) {
    const at = new URL(req.url, 'http://x'), path = at.pathname, cid = path.startsWith('/f/') ? path.slice(3) : null;
    const end = (code, body = '', head = {}) => { res.writeHead(code, { 'Access-Control-Allow-Origin': '*', 'X-Content-Type-Options': 'nosniff', ...head }); res.end(body); };
    if (path === '/health' && req.method === 'GET') return end(200, '{"ok":true,"v":1}', { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
    // For a website that lets people sign in with a device, and has to know if the device was removed since.
    const who = at.searchParams.get('records');
    if (who !== null && req.method === 'GET') {
      if (!isId(who)) return end(400);
      if (!this.rate.take(this.ipOf(req), 2)) return end(429, '', { 'Retry-After': '10' });
      return end(200, `{${this.recordsOf([who])}}`, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
    }
    if (!isCid(cid)) return end(404);
    if (req.method === 'OPTIONS') return end(204, '', { 'Access-Control-Allow-Methods': 'GET, HEAD, PUT', 'Access-Control-Allow-Headers': 'Authorization', 'Access-Control-Max-Age': '86400' });
    if (!this.fileRate.take(this.ipOf(req))) return end(429, '', { 'Retry-After': '10' });
    if (req.method === 'GET' || req.method === 'HEAD') {
      const bytes = this.store.getFile(cid);
      if (!bytes) return end(404);
      if (this.count(0) + bytes.length > this.limits.traffic) return end(503, '', { 'Retry-After': '3600' });
      if (req.method === 'GET') this.count(bytes.length);
      // Whatever these bytes are, they must never run or open as a page on this address.
      return end(200, req.method === 'GET' ? bytes : '', { 'Content-Type': 'application/octet-stream', 'Content-Length': bytes.length, 'Content-Disposition': 'attachment',
        'Content-Security-Policy': "default-src 'none'; sandbox", 'Cross-Origin-Resource-Policy': 'cross-origin', 'Cache-Control': 'public, max-age=86400' });
    }
    if (req.method !== 'PUT') return end(405);
    const token = /^Bearer ([A-Za-z0-9_-]{43})$/.exec(req.headers.authorization || '')?.[1], t = token && this.tickets.get(token);
    if (!t || t.cid !== cid || t.end < this.clock()) return end(403);
    this.tickets.delete(token);
    const parts = []; let size = 0;
    for await (const p of req) { size += p.length; if (size > t.size) return end(413, '', { Connection: 'close' }); parts.push(p); }
    const bytes = Buffer.concat(parts);
    if (bytes.length !== t.size || cidOf(bytes) !== cid) return end(422);
    if (this.in.blocked(cid, t.id) || !this.room('file')) return end(403);
    this.store.putFile(cid, bytes, t.id, t.until, this.clock());
    this.usedAt = 0;
    return end(201);
  }
}

const FRAMES = {
  put: { async run(c, m, re, no) { const r = await this.put(m.item); return r === 'ok' || r === 'have' ? re({ r }) : no(r); } },

  get: { cost: 2, run(c, m, re, no) {
    const f = filterOf(m), limit = m.limit ?? 50, b = m.before;
    if (!f || !isInt(limit) || limit < 1 || limit > 200 || (b !== undefined && !(isInt(b?.ts) && isHash(b.id)))) return no('shape');
    const found = this.find(f, { limit, before: b, current: m.current === true, heads: m.heads === true }).map(eventText);
    let size = 0, n = 0;
    while (n < found.length && size < 1_000_000) size += found[n++].length;
    c.say(`{"t":"re","q":${m.q},"more":${n < found.length || found.length === limit},"items":[${found.slice(0, n).join()}]}`);
  } },
  sub: { cost: 2, run(c, m, re, no) {             // live from now on; ask `get` afterwards for what came before
    const f = filterOf(m);
    if (!f) return no('shape');
    if (c.subs.size >= this.limits.subs && !c.subs.has(m.q)) return no('limit');
    c.subs.set(m.q, f); re({ r: 'ok' });
  } },
  unsub: { run(c, m, re) { c.subs.delete(m.of); re({ r: 'ok' }); } },

  records: { cost: 2, run(c, m, re, no) {         // everything needed to judge whose devices these are
    if (!listOf(m.ids, 100, isId)) return no('shape');
    // Few people can have so much that a hundred don't fit in one answer: the rest is asked again.
    let text = '', n = 0;
    for (let take = m.ids.length; ; take = Math.ceil(take / 2)) { n = take; text = this.recordsOf(m.ids.slice(0, n)); if (text.length < 2_000_000 || n === 1) break; }
    c.say(`{"t":"re","q":${m.q},"left":${m.ids.length - n},${text}}`);
  } },
  /** For moving an identity or bringing it back: every approval and removal we have, also by earlier wallets, and each device's newest event. */
  past: { cost: 5, run(c, m, re, no) {
    if (!isId(m.id)) return no('shape');
    const items = this.store.all('SELECT item FROM records WHERE id=? ORDER BY ts DESC LIMIT 1000', m.id).map((r) => r.item);
    const last = this.store.all('SELECT head,sig FROM (SELECT head,sig,dev,ts,row_number() OVER (PARTITION BY dev ORDER BY seq DESC, eid) n FROM events WHERE id=?) WHERE n=1 ORDER BY ts DESC LIMIT 1000', m.id).map((e) => `{"head":${e.head},"sig":"${e.sig}"}`);
    c.say(`{"t":"re","q":${m.q},"items":[${items.join()}],"last":[${last.join()}]}`);
  } },
  peers: { run(c, m) {
    const now = this.clock(), seen = new Map();
    for (const e of this.store.all("SELECT dev,head,sig,body FROM events WHERE kind='relay' AND live=1 AND ts>? AND body IS NOT NULL ORDER BY ts DESC, eid LIMIT 1000", now - 604800)) {
      if (!seen.has(e.dev)) seen.set(e.dev, eventText(e));
    }
    c.say(`{"t":"re","q":${m.q},"items":[${[...seen.values()].join()}]}`);
  } },

  auth: { cost: 2, async run(c, m, re, no) {
    const now = this.clock(), nonce = c.nonce;
    c.nonce = b64u(randomBytes(24));              // one try for each challenge
    const fail = (why) => c.say(JSON.stringify({ t: 're', q: m.q, no: why, nonce: c.nonce }));
    if (!isId(m.id) || typeof m.dev !== 'string' || typeof m.sig !== 'string' || !isInt(m.ts)) return fail('shape');
    if (Math.abs(m.ts - now) > AHEAD) return fail('time');
    const standing = this.in.standing(m.id, m.dev, now);
    if (standing !== 'ok') return fail(standing);
    const key = await subtle.importKey('raw', Buffer.from(m.dev, 'base64url'), { name: 'ECDSA', namedCurve: 'P-256' }, false, ['verify']);
    const good = await subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, key, Buffer.from(m.sig, 'base64url'), Buffer.from(authText(this.url, nonce, m.ts, m.id, m.dev)));
    if (!good) return fail('signature');
    c.who = { id: m.id, dev: m.dev };
    this.store.run('UPDATE boxes SET seen=? WHERE dev=?', now, m.dev);
    re({ r: 'ok' });
  } },

  // A mailbox's name is made from the device's key and a word only the two sides know, so nobody can claim another's.
  box: { signed: true, async run(c, m, re, no) {
    if (typeof m.salt !== 'string' || !/^[A-Za-z0-9_-]{0,64}$/.test(m.salt)) return no('shape');
    const box = await boxOf(c.who.dev, m.salt);
    if (m.shut === true) { this.store.tx(() => { this.store.run('DELETE FROM boxes WHERE box=?', box); this.store.run('DELETE FROM drops WHERE box=?', box); }); return re({ r: 'ok', box }); }
    const had = this.store.one('SELECT count(*) n, coalesce(sum(box=?),0) mine FROM boxes WHERE dev=?', box, c.who.dev);
    if (!had.mine && had.n >= this.limits.boxes) return no('limit');
    this.store.run('INSERT OR IGNORE INTO boxes VALUES (?,?,?)', box, c.who.dev, this.clock());
    re({ r: 'ok', box });
  } },
  take: { signed: true, cost: 2, run(c, m) {      // oldest first, from all of this device's mailboxes; `done` removes them
    if (m.live === true) c.live = true;
    const all = this.store.all('SELECT d.did, d.item, d.size FROM drops d JOIN boxes b ON b.box=d.box WHERE b.dev=? ORDER BY d.at, d.did LIMIT 100', c.who.dev);
    let size = 0, n = 0;
    while (n < all.length && size < 1_000_000) size += all[n++].size;
    c.say(`{"t":"re","q":${m.q},"more":${n < all.length || all.length === 100},"items":[${all.slice(0, n).map((d) => `{"id":"${d.did}","item":${d.item}}`).join()}]}`);
  } },
  done: { signed: true, run(c, m, re, no) {
    if (!listOf(m.ids, 200, isHash)) return no('shape');
    this.store.tx(() => {
      for (const did of m.ids) {
        const d = this.store.one('SELECT d.exp FROM drops d JOIN boxes b ON b.box=d.box WHERE d.did=? AND b.dev=?', did, c.who.dev);
        if (!d) continue;
        this.store.run('DELETE FROM drops WHERE did=?', did);
        this.store.run('INSERT OR IGNORE INTO taken VALUES (?,?)', did, d.exp);
      }
    });
    re({ r: 'ok' });
  } },

  file: { signed: true, cost: 2, run(c, m, re, no) {       // asks to upload one piece: answers with a ticket that works once
    if (!isCid(m.cid) || !isInt(m.size) || m.size < 1 || m.size > PIECE || !['post', 'message'].includes(m.keep)) return no('shape');
    if (this.in.blocked(m.cid, c.who.id)) return no('blocked');
    if (!this.room('file')) return no('full');
    const now = this.clock(), open = [...this.tickets.values()].filter((t) => t.id === c.who.id);
    const today = this.store.one('SELECT coalesce(sum(size),0) s FROM files WHERE id=? AND at>?', c.who.id, now - 86400).s + open.reduce((s, t) => s + t.size, 0);
    if (today + m.size > this.limits.filesPerDay || open.length >= 200) return no('limit');
    const ticket = b64u(randomBytes(32));
    this.tickets.set(ticket, { cid: m.cid, size: m.size, id: c.who.id, until: m.keep === 'message' ? now + FILE_KEEP : null, end: now + 600 });
    re({ r: 'ok', ticket });
  } },
  unfile: { signed: true, run(c, m, re, no) { if (!isCid(m.cid)) return no('shape'); this.store.dropFile(m.cid, c.who.id); re({ r: 'ok' }); } },

  report: { signed: true, cost: 20, run(c, m, re, no) {    // for this relay's operator only. Never copied, never readable over the network
    if (!(isHash(m.about) || isId(m.about) || isCid(m.about)) || !['spam', 'abuse', 'illegal', 'impersonation', 'other'].includes(m.reason)) return no('shape');
    if (m.note !== undefined && (typeof m.note !== 'string' || m.note.length > 1000)) return no('shape');
    if (!this.room('event')) return no('full');
    this.store.run('INSERT INTO reports VALUES (?,?,?,?,?) ON CONFLICT(about,id) DO UPDATE SET reason=excluded.reason, note=excluded.note', m.about, c.who.id, m.reason, m.note || '', this.clock());
    re({ r: 'ok' });
  } },

  // ---------- relay to relay. Anyone may ask: it is all public ----------
  since: { run(c, m, re, no) {                    // everything after a position. With nothing new, the answer waits until there is
    if (!isInt(m.after)) return no('shape');
    c.waiting = { q: m.q, after: m.after, at: Date.now() };
    if (this.store.top() > m.after) this.answerSince(c);
  } },
  digest: { cost: 5, run(c, m, re, no) {
    if (!isInt(m.before) || m.before > 1e8) return no('shape');
    re({ days: this.in.daysBefore(m.before, 30).map((d) => [d, this.in.digest(d)]) });
  } },
  ids: { cost: 5, run(c, m, re, no) {
    if (!isInt(m.day) || m.day > 1e8 || typeof m.after !== 'string' || !/^([0-9a-f]{64}-?)?$/.test(m.after)) return no('shape');
    re({ ids: this.in.ids(m.day, m.after, 5000) });
  } },
  items: { cost: 2, run(c, m, re, no) {
    if (!listOf(m.ids, 30, isHash)) return no('shape');
    const out = m.ids.map((id) => { const l = this.store.one('SELECT type FROM log WHERE id=?', id); return l && this.store.item(l.type, id); }).filter(Boolean);
    c.say(`{"t":"re","q":${m.q},"items":[${out.join()}]}`);
  } },
};
