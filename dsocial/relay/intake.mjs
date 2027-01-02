// What a relay lets in. Every item is checked here, whoever brings it: a person's app, another relay or the operator.
import { parse, canon, sha, rules, Refused, AHEAD } from '../rules/rules.mjs';
import * as core from '../../store/static/wallet/core.js';
import { hasSecret } from '../client/secret.mjs';
import { ENDS } from './store.mjs';
import { createHash } from 'node:crypto';

export const R = rules(core);
export const DAY = 86400;
const isHash = (v) => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v);

const no = (why) => { throw new Refused(why); };

export class Intake {
  /** limits: perDay, perId (events of one identity), perBox (drops), boxes (per device). room(share) says if there is space,
   *  reads() if this relay follows Dogecoin. */
  constructor(store, limits, { room = () => true, clock = () => Math.floor(Date.now() / 1000), reads = () => false } = {}) {
    Object.assign(this, { store, limits, room, clock, reads, moves: 0 });
    this.days = new Map();                        // day -> hash of what we hold, until something in it changes
    this.onevent = this.ondrop = () => {};
  }
  blocked(...what) { return what.some((w) => this.store.one('SELECT 1 FROM blocked WHERE what=?', w)); }

  /** 'ok', 'have', or the reason it was refused. */
  async put(item, now) {
    try {
      if (item && typeof item === 'object' && item.head) {
        const known = await this.known(item);
        if (known) return known;
      }
      const { type, id } = await R.checkValue(item, now);
      if (await hasSecret(canon(item), core)) return 'secret';
      return type === 'event' ? this.event(item, id, now) : type === 'record' ? await this.record(item, id) : this.drop(item, id, now);
    } catch (e) {
      if (e instanceof Refused) return e.why;
      throw e;
    }
  }

  // Saves the signature check for something we already have and that adds nothing.
  async known({ head, body }) {
    let id; try { id = await sha(R.eventText(head)); } catch { return null; }
    const e = this.store.one('SELECT gone,off FROM events WHERE eid=?', id);
    return !e || (e.gone === 1 && body !== undefined) ? null : e.off === null ? 'have' : 'removed';
  }

  async record(r, rid) {
    const { store } = this;
    if (store.one('SELECT 1 FROM records WHERE rid=?', rid)) return 'have';
    // Names and moves count only as Dogecoin says: those come from ÐAWG (chain.mjs), never from a visitor.
    if (r.action !== 'social.device.add' && r.action !== 'social.device.revoke') return 'chain';
    const first = await R.identity(r.by) === r.id, now = this.controller(r.id);
    if (now ? r.by !== now : !first) return now ? 'moved' : this.reads() ? 'owner' : 'chain';
    const add = r.action === 'social.device.add';
    if (add && this.blocked(r.id)) return 'blocked';
    if (add && !this.room('record')) return 'full';
    const had = store.one('SELECT count(*) n FROM records WHERE id=? AND action=? AND by=?', r.id, r.action, r.by).n;
    if (had >= this.limits.records) return 'limit';
    store.tx(() => {
      store.run('INSERT INTO records VALUES (?,?,?,?,?,?,?,?,?,?,1)', rid, r.id, r.dev, r.action, r.ts, add ? r.exp : null, add ? null : r.last, add ? null : r.last, canon(r), r.by);
      store.note('record', rid);
      if (!add || store.one('SELECT 1 FROM events WHERE dev=? AND id=? AND live=0', r.dev, r.id)) this.settle(r.id, r.dev);
    });
    this.days.delete(Math.floor(r.ts / DAY));
    return 'ok';
  }

  /** The wallet that controls an identity, when something on Dogecoin says so. Without that, it's the one the ID came from. */
  controller(id) { return this.store.one('SELECT controller FROM control WHERE id=?', id)?.controller; }

  /** Dogecoin says something new about this identity. c: from controlOf(), or null. first: the wallet its ID came from, if we know it. */
  move(id, c, first) {
    const { store } = this, by = c?.controller ?? first;
    if (c) store.run('INSERT INTO control VALUES (?,?) ON CONFLICT(id) DO UPDATE SET controller=excluded.controller', id, by); else store.run('DELETE FROM control WHERE id=?', id);
    store.run('UPDATE records SET live=(by=?) WHERE id=?', by || '', id);
    store.run('DELETE FROM kept WHERE id=?', id);
    for (const { dev, last } of c?.kept || []) store.run('INSERT OR IGNORE INTO kept VALUES (?,?,?,?)', id, dev, last, last);
    for (const { dev } of store.all('SELECT DISTINCT dev FROM events WHERE id=?', id)) this.settle(id, dev);
    this.days.clear();
    this.moves++;
  }

  /** From `last` back, as far as we have it, and the event that is missing. */
  back(id, dev, last) {
    const chain = new Set();
    let need = last, above = null;
    while (need) {
      const e = this.store.one('SELECT id,dev,seq,prev FROM events WHERE eid=?', need);
      if (!e) break;
      if (e.id !== id || e.dev !== dev || (above && e.seq !== above - 1)) { need = null; break; }
      chain.add(need); above = e.seq; need = e.prev;
    }
    return { chain, need };
  }

  /** Which of a device's events count (DSOCIAL-1, section 5): approved or kept, and for every removal, up to its last genuine one. */
  settle(id, dev) {
    const { store } = this, now = this.clock(), keeps = [], ends = [];
    const adds = store.all("SELECT ts,exp FROM records WHERE id=? AND dev=? AND action='social.device.add' AND live=1", id, dev);
    for (const { last } of store.all('SELECT last FROM kept WHERE id=? AND dev=?', id, dev)) {
      const b = this.back(id, dev, last); keeps.push(b);
      store.run('UPDATE kept SET need=? WHERE id=? AND dev=? AND last=?', b.need, id, dev, last);
    }
    for (const { rid, last } of store.all("SELECT rid,last FROM records WHERE id=? AND dev=? AND action='social.device.revoke' AND live=1", id, dev)) {
      const b = this.back(id, dev, last); ends.push(b);
      store.run('UPDATE records SET need=? WHERE rid=?', b.need, rid);
    }
    for (const { eid, live, ts, kind, re, off } of store.all('SELECT eid,live,ts,kind,re,off FROM events WHERE dev=? AND id=?', dev, id)) {
      const covered = adds.some((a) => a.ts - AHEAD <= ts && ts <= a.exp);
      const counts = (covered || keeps.some((b) => b.chain.has(eid))) && ends.every((b) => b.chain.has(eid));
      // It may still count once a missing event arrives.
      const open = !counts && (covered || keeps.some((b) => b.need || b.chain.has(eid))) && ends.every((b) => b.need || b.chain.has(eid));
      const gone = counts || open ? null : off ?? now;
      if (live !== +counts || off !== gone) { store.run('UPDATE events SET live=?, off=? WHERE eid=?', +counts, gone, eid); this.days.delete(Math.floor(ts / DAY)); }
      if (counts && !live && kind === 'delete' && re) this.remove(re, id);
    }
  }

  event(e, eid, now) {
    const { store, limits } = this, h = e.head, body = e.body, day = Math.floor(h.ts / DAY);
    if (h.kind === 'report') return 'report';     // a report is for the operator, never for everyone to read
    if (this.blocked(h.id, eid)) return 'blocked';
    const had = store.one('SELECT gone,live,off FROM events WHERE eid=?', eid);
    if (had && had.off !== null) return 'removed';
    if (had && (had.gone !== 1 || body === undefined)) return 'have';
    const erases = h.kind === 'delete';           // always room for taking something away
    if (!erases && !this.room('event')) return 'full';
    const re = isHash(body?.re) ? body.re : null, place = typeof body?.place === 'string' && body.place.length <= 80 ? body.place : null;
    if (erases && body && !re) return 'shape';
    let live = had?.live, needed = false;
    if (!had) {
      const covered = store.one("SELECT 1 FROM records WHERE id=? AND dev=? AND action='social.device.add' AND live=1 AND ts<=? AND exp>=?", h.id, h.dev, h.ts + AHEAD, h.ts);
      const keeps = covered ? [] : store.all('SELECT need FROM kept WHERE id=? AND dev=? AND need IS NOT NULL', h.id, h.dev);
      if (!covered && !keeps.length) return 'device';
      const ends = store.all("SELECT need FROM records WHERE id=? AND dev=? AND action='social.device.revoke' AND live=1", h.id, h.dev);
      if (ends.some((r) => r.need === null)) return 'removed';
      needed = [...ends, ...keeps].some((r) => r.need === eid);
      live = covered && !ends.length ? 1 : 0;
      if (!needed) {
        if (store.one('SELECT count(*) n FROM events WHERE id=? AND off IS NULL AND ts>=? AND ts<?', h.id, day * DAY, (day + 1) * DAY).n >= limits.perDay * (erases ? 2 : 1)) return 'limit';
        if (store.one('SELECT count(*) n FROM events WHERE id=? AND off IS NULL', h.id).n >= limits.perId * (erases ? 2 : 1)) return 'limit';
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
        store.run('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)', eid, h.id, h.dev, h.seq, h.prev, h.kind, h.ts,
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
    const had = (action) => this.store.one('SELECT max(live) m FROM records WHERE id=? AND dev=? AND action=?', id, dev, action);
    return had('social.device.revoke').m ? 'removed' : had('social.device.add').m !== null ? 'expired' : 'device';     // also when only an earlier wallet approved it
  }
  /** Is this device allowed to act for this identity right now? */
  approved(id, dev, now) {
    return !!this.store.one("SELECT 1 FROM records WHERE id=? AND dev=? AND action='social.device.add' AND live=1 AND ts<=? AND exp>?", id, dev, now + AHEAD, now)
      && !this.store.one("SELECT 1 FROM records WHERE id=? AND dev=? AND action='social.device.revoke' AND live=1", id, dev);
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
      const m = this.store.one('SELECT max(m) m FROM (SELECT max(ts) m FROM events WHERE off IS NULL AND ts<? UNION ALL SELECT max(ts) FROM records WHERE live=1 AND ts<?)', t, t).m;
      if (m === null) break;
      out.push(Math.floor(m / DAY)); t = out.at(-1) * DAY;
    }
    return out;
  }
  /** That day's IDs in order. One ending in '-' is an event whose body we never saw. */
  ids(day, after, n) {
    const a = day * DAY, b = a + DAY, from = after.slice(0, 64);
    return this.store.all(`SELECT rid i, 0 g FROM records WHERE live=1 AND ts>=? AND ts<? AND rid>? UNION ALL
      SELECT eid, gone=1 FROM events WHERE off IS NULL AND ts>=? AND ts<? AND eid>? ORDER BY i LIMIT ?`, a, b, from, a, b, from, n).map((r) => r.i + (r.g ? '-' : ''));
  }
}
