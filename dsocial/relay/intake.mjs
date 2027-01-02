// What a relay lets in. Every item is checked here, whoever brings it: a person's app, another relay or the operator.
import { parse, canon, sha, rules, Refused, AHEAD } from '../rules/rules.mjs';
import * as core from '../../store/static/wallet/core.js';
import { ENDS } from './store.mjs';
import { createHash } from 'node:crypto';

export const R = rules(core);
export const DAY = 86400;
const isHash = (v) => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v);

/** True when the text holds a private key in the form wallets export. Nothing like that may be stored or passed on. */
export async function hasSecret(text) {
  if (/\b(?:[dxt]gp|[xyztuv]pr)v[1-9A-HJ-NP-Za-km-z]{100,}/.test(text)) return true;
  for (const [w] of text.matchAll(/(?<![A-Za-z0-9])[1-9A-HJ-NP-Za-km-z]{51,52}(?![A-Za-z0-9])/g)) {
    try { const b = await core.b58checkDecode(w); if (b.length === 33 || (b.length === 34 && b[33] === 1)) return true; } catch { /* not one */ }
  }
  return false;
}

const no = (why) => { throw new Refused(why); };

export class Intake {
  /** limits: perDay, perId (events of one identity), perBox (drops), boxes (per device). room(share) says if there is space. */
  constructor(store, limits, room = () => true) {
    Object.assign(this, { store, limits, room });
    this.days = new Map();                        // day -> hash of what we hold, until something in it changes
    this.onevent = this.ondrop = () => {};
  }
  blocked(...what) { return what.some((w) => this.store.one('SELECT 1 FROM blocked WHERE what=?', w)); }

  /** 'ok', 'have', or the reason it was refused. */
  async put(item, now) {
    try {
      if (item && typeof item === 'object' && item.head) {
        const known = await this.known(item);
        if (known) return 'have';
      }
      const { type, id } = await R.checkValue(item, now);
      if (await hasSecret(canon(item))) return 'secret';
      return type === 'event' ? this.event(item, id, now) : type === 'record' ? await this.record(item, id) : this.drop(item, id, now);
    } catch (e) {
      if (e instanceof Refused) return e.why;
      throw e;
    }
  }

  // Saves the signature check for something we already have and that adds nothing.
  async known({ head, body }) {
    let id; try { id = await sha(R.eventText(head)); } catch { return false; }
    const e = this.store.one('SELECT gone FROM events WHERE eid=?', id);
    return !!e && (e.gone !== 1 || body === undefined);
  }

  async record(r, rid) {
    const { store } = this;
    if (store.one('SELECT 1 FROM records WHERE rid=?', rid)) return 'have';
    // Names, recovery wallets and changed wallets count only as Dogecoin says, and this relay doesn't read the chain yet.
    if (r.action !== 'social.device.add' && r.action !== 'social.device.revoke') return 'chain';
    if (await R.identity(r.by) !== r.id) return 'owner';
    const add = r.action === 'social.device.add';
    if (add && this.blocked(r.id)) return 'blocked';
    if (add && !this.room('record')) return 'full';
    const had = store.one('SELECT count(*) n FROM records WHERE id=? AND action=?', r.id, r.action).n;
    if (had >= this.limits.records) return 'limit';
    if (store.one('SELECT 1 FROM records WHERE rid=?', rid)) return 'have';
    store.tx(() => {
      store.run('INSERT INTO records VALUES (?,?,?,?,?,?,?,?,?)', rid, r.id, r.dev, r.action, r.ts, add ? r.exp : null, add ? null : r.last, add ? null : r.last, canon(r));
      store.note('record', rid);
      if (!add) this.settle(r.id, r.dev);
    });
    this.days.delete(Math.floor(r.ts / DAY));
    return 'ok';
  }

  /** After a removal, only the chain back from the device's last genuine event counts. */
  settle(id, dev) {
    const { store } = this, ends = store.all("SELECT rid,last FROM records WHERE id=? AND dev=? AND action='social.device.revoke'", id, dev);
    let keep = null, whole = false;
    for (const { rid, last } of ends) {
      const chain = new Set();
      let need = last, above = null;
      while (need) {
        const e = store.one('SELECT id,dev,seq,prev FROM events WHERE eid=?', need);
        if (!e) break;
        if (e.id !== id || e.dev !== dev || (above && e.seq !== above - 1)) { need = null; break; }
        chain.add(need); above = e.seq; need = e.prev;
      }
      store.run('UPDATE records SET need=? WHERE rid=?', need, rid);
      if (!need) whole = true;
      keep = keep ? new Set([...keep].filter((x) => chain.has(x))) : chain;
    }
    for (const { eid, live, ts, kind, re } of store.all('SELECT eid,live,ts,kind,re FROM events WHERE dev=? AND id=?', dev, id)) {
      if (keep.has(eid)) {
        if (!live) store.run('UPDATE events SET live=1 WHERE eid=?', eid);
        if (!live && kind === 'delete' && re) this.remove(re, id);
        continue;
      }
      this.days.delete(Math.floor(ts / DAY));
      if (whole) { store.run('DELETE FROM events WHERE eid=?', eid); store.run('DELETE FROM log WHERE id=?', eid); }   // can never count: made by whoever had the device
      else if (live) store.run('UPDATE events SET live=0 WHERE eid=?', eid);
    }
  }

  event(e, eid, now) {
    const { store, limits } = this, h = e.head, body = e.body, day = Math.floor(h.ts / DAY);
    if (h.kind === 'report') return 'report';     // a report is for the operator, never for everyone to read
    if (this.blocked(h.id, eid)) return 'blocked';
    const had = store.one('SELECT gone,live FROM events WHERE eid=?', eid);
    if (had && (had.gone !== 1 || body === undefined)) return 'have';
    const erases = h.kind === 'delete';           // always room for taking something away
    if (!erases && !this.room('event')) return 'full';
    const re = isHash(body?.re) ? body.re : null, place = typeof body?.place === 'string' && body.place.length <= 80 ? body.place : null;
    if (erases && body && !re) return 'shape';
    let live = had?.live, needed = false;
    if (!had) {
      if (!store.one("SELECT 1 FROM records WHERE id=? AND dev=? AND action='social.device.add' AND ts<=? AND exp>=?", h.id, h.dev, h.ts + AHEAD, h.ts)) return 'device';
      const ends = store.all("SELECT need FROM records WHERE id=? AND dev=? AND action='social.device.revoke'", h.id, h.dev);
      if (ends.some((r) => r.need === null)) return 'removed';
      needed = ends.some((r) => r.need === eid);
      live = ends.length ? 0 : 1;
      if (!needed) {
        if (store.one('SELECT count(*) n FROM events WHERE id=? AND ts>=? AND ts<?', h.id, day * DAY, (day + 1) * DAY).n >= limits.perDay * (erases ? 2 : 1)) return 'limit';
        if (store.one('SELECT count(*) n FROM events WHERE id=?', h.id).n >= limits.perId * (erases ? 2 : 1)) return 'limit';
      }
    }
    // Deleted by its author before it got here, or past its time: keep the header only.
    const late = ENDS[h.kind] && h.ts <= now - ENDS[h.kind];
    const gone = late || store.one("SELECT 1 FROM events WHERE re=? AND kind='delete' AND id=? AND live=1", eid, h.id) ? 2 : body === undefined ? 1 : 0;
    const text = gone ? null : canon(body);
    store.tx(() => {
      if (had) {
        store.run('UPDATE events SET body=?, gone=?, re=?, place=? WHERE eid=?', text, gone, gone ? null : re, gone ? null : place, eid);
        store.run('DELETE FROM log WHERE id=?', eid);
      } else {
        store.run('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)', eid, h.id, h.dev, h.seq, h.prev, h.kind, h.ts,
          gone ? null : re, gone ? null : place, live, gone, canon(h), e.sig, text);
      }
      store.note('event', eid);
      if (needed) this.settle(h.id, h.dev);
      if (h.kind === 'delete' && re && store.one('SELECT live FROM events WHERE eid=?', eid).live) this.remove(re, h.id);
    });
    this.days.delete(day);
    if (!gone && store.one('SELECT live FROM events WHERE eid=?', eid)?.live) this.onevent(e, eid);
    return 'ok';
  }

  /** Takes an event's body away for good. A delete can't itself be deleted, or the post would come back from other relays. */
  remove(eid, id) {
    const e = this.store.one("SELECT ts FROM events WHERE eid=? AND id=? AND kind<>'delete'", eid, id);
    if (!e) return;
    this.store.run('UPDATE events SET body=NULL, gone=2, re=NULL, place=NULL WHERE eid=?', eid);
    this.days.delete(Math.floor(e.ts / DAY));
  }

  drop(d, did, now) {
    const { store, limits } = this;
    const box = store.one('SELECT dev FROM boxes WHERE box=?', d.to);
    if (!box) return 'box';
    if (store.one('SELECT 1 FROM drops WHERE did=? UNION SELECT 1 FROM taken WHERE did=?', did, did)) return 'have';
    if (!this.room('drop')) return 'full';
    if (store.one('SELECT count(*) n FROM drops WHERE box=?', d.to).n >= limits.perBox) return 'limit';
    const item = canon(d);
    store.run('INSERT INTO drops VALUES (?,?,?,?,?,?)', did, d.to, d.exp, item.length, item, now);
    this.ondrop(item, did, box.dev);
    return 'ok';
  }

  /** Why a device may not act for an identity: 'removed' is for good, 'expired' needs a new approval, 'device' never had one. */
  standing(id, dev, now) {
    if (this.approved(id, dev, now)) return 'ok';
    const had = (action) => this.store.one('SELECT 1 FROM records WHERE id=? AND dev=? AND action=?', id, dev, action);
    return had('social.device.revoke') ? 'removed' : had('social.device.add') ? 'expired' : 'device';
  }
  /** Is this device allowed to act for this identity right now? */
  approved(id, dev, now) {
    return !!this.store.one("SELECT 1 FROM records WHERE id=? AND dev=? AND action='social.device.add' AND ts<=? AND exp>?", id, dev, now + AHEAD, now)
      && !this.store.one("SELECT 1 FROM records WHERE id=? AND dev=? AND action='social.device.revoke'", id, dev);
  }

  /** What another relay compares with its own: one hash for everything dated on that day. */
  digest(day) {
    let h = this.days.get(day);
    if (h === undefined) {
      const x = createHash('sha256'), list = this.ids(day, '', 1e9);
      for (const s of list) x.update(s + '\n');
      this.days.set(day, h = list.length ? x.digest('hex') : '');
    }
    return h;
  }
  /** Up to n days before `day` that have something in them, newest first. */
  daysBefore(day, n) {
    const out = [];
    for (let t = day * DAY; out.length < n;) {
      const m = this.store.one('SELECT max(m) m FROM (SELECT max(ts) m FROM events WHERE ts<? UNION ALL SELECT max(ts) FROM records WHERE ts<?)', t, t).m;
      if (m === null) break;
      out.push(Math.floor(m / DAY)); t = out.at(-1) * DAY;
    }
    return out;
  }
  /** That day's IDs in order. One ending in '-' is an event whose body we never saw. */
  ids(day, after, n) {
    const a = day * DAY, b = a + DAY, from = after.slice(0, 64);
    return this.store.all(`SELECT rid i, 0 g FROM records WHERE ts>=? AND ts<? AND rid>? UNION ALL
      SELECT eid, gone=1 FROM events WHERE ts>=? AND ts<? AND eid>? ORDER BY i LIMIT ?`, a, b, from, a, b, from, n).map((r) => r.i + (r.g ? '-' : ''));
  }
}
