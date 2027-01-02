// What a relay keeps, in one SQLite file, and files named by their hash in a folder beside it.
// No wallet key, device private key or readable private message ever reaches this code.
import { DatabaseSync } from 'node:sqlite';
import { randomBytes, createHash } from 'node:crypto';
import { mkdirSync, writeFileSync, readFileSync, renameSync, unlinkSync, existsSync } from 'node:fs';
import { join } from 'node:path';

const SCHEMA = `
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL) STRICT;
-- everything that gets copied between relays, in the order it arrived here
CREATE TABLE IF NOT EXISTS log (n INTEGER PRIMARY KEY AUTOINCREMENT, type TEXT NOT NULL, id TEXT NOT NULL UNIQUE) STRICT;
-- wallet-signed device approvals and removals, kept in full by every relay. need: where a removed device's chain breaks off.
-- live: signed by the wallet that is in control now
CREATE TABLE IF NOT EXISTS records (
  rid TEXT PRIMARY KEY, id TEXT NOT NULL, dev TEXT NOT NULL, action TEXT NOT NULL,
  ts INTEGER NOT NULL, exp INTEGER, last TEXT, need TEXT, item TEXT NOT NULL, by TEXT NOT NULL, live INTEGER NOT NULL DEFAULT 1) STRICT;
CREATE INDEX IF NOT EXISTS records_id ON records(id, dev, action);
CREATE INDEX IF NOT EXISTS records_dev ON records(dev);
CREATE INDEX IF NOT EXISTS records_ts ON records(ts);
-- A header is kept after its body is gone, because the device's chain runs through it.
-- live: 0 until it is known to lead up to a removed device's last genuine event.  gone: 1 body never seen, 2 removed for good.
-- off: since when it can't count any more, unless the identity is brought back
CREATE TABLE IF NOT EXISTS events (
  eid TEXT PRIMARY KEY, id TEXT NOT NULL, dev TEXT NOT NULL, seq INTEGER NOT NULL, prev TEXT, kind TEXT NOT NULL, ts INTEGER NOT NULL,
  re TEXT, place TEXT, live INTEGER NOT NULL, gone INTEGER NOT NULL, head TEXT NOT NULL, sig TEXT NOT NULL, body TEXT, off INTEGER) STRICT;
CREATE INDEX IF NOT EXISTS events_id ON events(id, kind, ts);
CREATE INDEX IF NOT EXISTS events_kind ON events(kind, ts);
CREATE INDEX IF NOT EXISTS events_dev ON events(dev, id);
CREATE INDEX IF NOT EXISTS events_re ON events(re, ts) WHERE re IS NOT NULL;
CREATE INDEX IF NOT EXISTS events_place ON events(place, ts) WHERE place IS NOT NULL;
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
-- recovery records, as ÐAWG read them from Dogecoin. counted: this one changed something
CREATE TABLE IF NOT EXISTS chain (height INTEGER NOT NULL, place INTEGER NOT NULL, rid TEXT NOT NULL, id TEXT NOT NULL, item TEXT NOT NULL, counted INTEGER NOT NULL, PRIMARY KEY (height, place)) STRICT;
CREATE INDEX IF NOT EXISTS chain_id ON chain(id, height, place);
-- who is in control of an identity that has any, and the devices it kept when it moved
CREATE TABLE IF NOT EXISTS control (id TEXT PRIMARY KEY, controller TEXT NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS kept (id TEXT NOT NULL, dev TEXT NOT NULL, last TEXT NOT NULL, need TEXT, PRIMARY KEY (id, dev, last)) STRICT;
-- a mailbox belongs to one device. Nobody else can ask for it
CREATE TABLE IF NOT EXISTS boxes (box TEXT PRIMARY KEY, dev TEXT NOT NULL, seen INTEGER NOT NULL) STRICT;
CREATE INDEX IF NOT EXISTS boxes_dev ON boxes(dev);
CREATE TABLE IF NOT EXISTS drops (did TEXT PRIMARY KEY, box TEXT NOT NULL, exp INTEGER NOT NULL, size INTEGER NOT NULL, item TEXT NOT NULL, at INTEGER NOT NULL) STRICT;
CREATE INDEX IF NOT EXISTS drops_box ON drops(box, at);
CREATE INDEX IF NOT EXISTS drops_exp ON drops(exp);
-- a collected drop is remembered until it would have ended, so nobody can send it again
CREATE TABLE IF NOT EXISTS taken (did TEXT PRIMARY KEY, exp INTEGER NOT NULL) STRICT;
-- a file stays while anyone who uploaded it still wants it
CREATE TABLE IF NOT EXISTS files (cid TEXT NOT NULL, id TEXT NOT NULL, size INTEGER NOT NULL, until INTEGER, at INTEGER NOT NULL, PRIMARY KEY (cid, id)) STRICT;
CREATE INDEX IF NOT EXISTS files_id ON files(id, at);
CREATE TABLE IF NOT EXISTS peers (url TEXT PRIMARY KEY, epoch TEXT, n INTEGER NOT NULL DEFAULT 0) STRICT;
CREATE TABLE IF NOT EXISTS blocked (what TEXT PRIMARY KEY, at INTEGER NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS reports (about TEXT NOT NULL, id TEXT NOT NULL, reason TEXT NOT NULL, note TEXT NOT NULL, at INTEGER NOT NULL, PRIMARY KEY (about, id)) STRICT;
`;

/** Kinds whose text is not kept: seconds until only the header stays. */
export const ENDS = { story: 86400, relay: 604800 };
const BOX_IDLE = 90 * 86400, OFF_KEEP = 60 * 86400;

const B32 = 'abcdefghijklmnopqrstuvwxyz234567';
/** The same ID BossOS (utils/content_store.py) gives these bytes. */
export function cidOf(bytes) {
  const raw = Buffer.concat([Buffer.from([1, 0x55, 0x12, 0x20]), createHash('sha256').update(bytes).digest()]);
  let out = 'b', acc = 0, bits = 0;
  for (const b of raw) { acc = (acc << 8 | b) & 0xffff; bits += 8; while (bits >= 5) { bits -= 5; out += B32[acc >> bits & 31]; } }
  return bits ? out + B32[acc << (5 - bits) & 31] : out;
}
export const isCid = (s) => typeof s === 'string' && /^bafkrei[a-z2-7]{52}$/.test(s);

export class Store {
  constructor(dir) {
    if (dir !== ':memory:') mkdirSync(join(dir, 'files'), { recursive: true, mode: 0o700 });
    this.dir = dir;
    this.held = new Map();                        // files, when everything is kept in memory (tests)
    this.db = new DatabaseSync(dir === ':memory:' ? dir : join(dir, 'relay.sqlite'));
    this.db.exec('PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA busy_timeout=5000; PRAGMA secure_delete=ON;');
    this.db.exec(SCHEMA);
    this.ready = new Map();
    this.epoch = this.one("SELECT v FROM meta WHERE k='epoch'")?.v;
    if (!this.epoch) { this.epoch = randomBytes(8).toString('hex'); this.run("INSERT INTO meta VALUES ('epoch',?)", this.epoch); }
  }
  q(sql) { let s = this.ready.get(sql); if (!s) this.ready.set(sql, s = this.db.prepare(sql)); return s; }
  one(sql, ...a) { return this.q(sql).get(...a); }
  all(sql, ...a) { return this.q(sql).all(...a); }
  run(sql, ...a) { return Number(this.q(sql).run(...a).changes); }
  /** Everything in f happens, or nothing does. f must not wait for anything. */
  tx(f) {
    this.db.exec('BEGIN IMMEDIATE');
    try { const r = f(); this.db.exec('COMMIT'); return r; } catch (e) { this.db.exec('ROLLBACK'); throw e; }
  }
  close() { this.db.close(); }

  note(type, id) { return Number(this.q('INSERT INTO log(type,id) VALUES (?,?)').run(type, id).lastInsertRowid); }
  top() { return this.one('SELECT coalesce(max(n),0) n FROM log').n; }

  item(type, id) {
    if (type === 'record') return this.one('SELECT item FROM records WHERE rid=? AND live=1', id)?.item;
    const e = this.one('SELECT head,sig,body FROM events WHERE eid=? AND off IS NULL', id);
    return e && eventText(e);
  }

  filePath(cid) { return join(this.dir, 'files', cid); }
  hasFile(cid) { return !!this.one('SELECT 1 FROM files WHERE cid=?', cid); }
  putFile(cid, bytes, id, until, now) {
    if (!this.hasFile(cid)) {
      if (this.dir === ':memory:') this.held.set(cid, bytes);
      else { const p = this.filePath(cid), t = `${p}.${randomBytes(4).toString('hex')}`; writeFileSync(t, bytes, { mode: 0o600 }); renameSync(t, p); }
    }
    this.run(`INSERT INTO files VALUES (?,?,?,?,?) ON CONFLICT(cid,id) DO UPDATE SET
              until = CASE WHEN until IS NULL OR excluded.until IS NULL THEN NULL ELSE max(until, excluded.until) END`, cid, id, bytes.length, until, now);
  }
  getFile(cid) {
    if (!this.hasFile(cid)) return null;
    const bytes = this.dir === ':memory:' ? this.held.get(cid) : existsSync(this.filePath(cid)) ? readFileSync(this.filePath(cid)) : null;
    if (bytes && cidOf(bytes) === cid) return bytes;
    this.dropFile(cid);                           // missing or damaged on disk: say so instead of serving it
    return null;
  }
  /** One person no longer wants it, or with no id, nobody gets it any more. */
  dropFile(cid, id) {
    const n = id ? this.run('DELETE FROM files WHERE cid=? AND id=?', cid, id) : this.run('DELETE FROM files WHERE cid=?', cid);
    if (this.hasFile(cid)) return n;
    this.held.delete(cid);
    if (this.dir !== ':memory:' && existsSync(this.filePath(cid))) unlinkSync(this.filePath(cid));
    return n;
  }
  used() { return this.one('SELECT coalesce(sum(size),0) s FROM files').s + this.one('SELECT page_count*page_size s FROM pragma_page_count, pragma_page_size').s; }

  /** The operator's own decision, for this relay only. */
  block(what, now) {
    this.tx(() => {
      this.run('INSERT OR IGNORE INTO blocked VALUES (?,?)', what, now);
      this.run("UPDATE events SET body=NULL, gone=2, re=NULL, place=NULL WHERE id=? OR eid=?", what, what);
    });
    for (const { cid } of this.all('SELECT DISTINCT cid FROM files WHERE cid=? OR id=?', what, what)) this.dropFile(cid, cid === what ? undefined : what);
  }

  /** Takes away what has ended. */
  sweep(now) {
    this.run('DELETE FROM drops WHERE exp<=?', now);
    this.run('DELETE FROM taken WHERE exp<=?', now);
    this.run('DELETE FROM log WHERE id IN (SELECT eid FROM events WHERE off<=?)', now - OFF_KEEP);
    this.run('DELETE FROM events WHERE off<=?', now - OFF_KEEP);
    this.run('DELETE FROM boxes WHERE seen<=? AND box NOT IN (SELECT box FROM drops)', now - BOX_IDLE);
    for (const { cid, id } of this.all('SELECT cid,id FROM files WHERE until<=?', now)) this.dropFile(cid, id);
    for (const [kind, age] of Object.entries(ENDS)) this.run('UPDATE events SET body=NULL, gone=2 WHERE kind=? AND gone<2 AND ts<=?', kind, now - age);
  }
}

export const eventText = (e) => `{${e.body === null ? '' : `"body":${e.body},`}"head":${e.head},"sig":"${e.sig}"}`;
