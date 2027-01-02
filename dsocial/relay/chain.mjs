// What Dogecoin says about identities: who can bring one back, and which wallet it moved to. ÐAWG on this computer reads the
// blocks; the signatures are checked here, and apps check them again.
import { parse, canon } from '../rules/rules.mjs';
import { controlOf } from '../client/chain.mjs';
import { R } from './intake.mjs';

const AGAIN = 300;                               // blocks read again each time, in case the network replaced some
const STALE = 1800;                              // seconds without a good answer until this relay says it doesn't know
const MOST = 1e6;                                // characters of records counted for one identity

export class Chain {
  /** url: ÐAWG's own address, such as http://127.0.0.1:8090 */
  constructor(relay, url, { every = 60 } = {}) { Object.assign(this, { relay, url, every, at: null, good: 0 }); }
  start() {
    const turn = () => { this.turn = this.read().catch((e) => { if (this.why !== e.message) this.relay.log(`ÐAWG: ${this.why = e.message}`); }).finally(() => { if (!this.ended) this.timer = setTimeout(turn, this.every * 1000); }); };
    turn(); return this;
  }
  async stop() { this.ended = true; clearTimeout(this.timer); await this.turn; }

  /** The block this relay has read up to, or null when it can't say what the chain holds now. */
  get height() { return this.good > this.relay.clock() - STALE ? this.at : null; }

  async page(q) {
    const r = await fetch(`${this.url}/api/v1/social/records?limit=100&${q}`, { signal: AbortSignal.timeout(20000), redirect: 'error' }), j = await r.json().catch(() => ({}));
    if (!r.ok || !Array.isArray(j.records) || !Number.isSafeInteger(j.block_count)) throw new Error(typeof j.error === 'string' ? j.error.slice(0, 200) : `no answer (${r.status})`);
    return j;
  }

  async read() {
    const { store } = this.relay, was = Number(store.one("SELECT v FROM meta WHERE k='chain'")?.v || 0), from = Math.max(0, was - AGAIN);
    const rows = [];
    let j = await this.page(`from=${from}`); const { block_hash: tip, block_count: count } = j;
    for (;;) {
      for (const r of j.records) { const row = await this.check(r); if (row) rows.push(row); }
      if (!j.next_cursor) break;
      j = await this.page(`cursor=${encodeURIComponent(j.next_cursor)}`);
      if (j.block_hash !== tip) throw new Error('a new block came while reading. Trying again');
    }
    const at = count - 1, same = (r) => `${r.height}:${r.place}:${r.rid}`;
    const old = store.all('SELECT height,place,rid,id,item FROM chain WHERE height>=?', from), had = new Set(old.map(same)), has = new Set(rows.map(same)), moved = new Map();
    for (const id of new Set([...old.filter((r) => !has.has(same(r))), ...rows.filter((r) => !had.has(same(r)))].map((r) => r.id))) {
      const all = [...store.all('SELECT height,place,rid,id,item FROM chain WHERE id=? AND height<? ORDER BY height,place', id, from), ...rows.filter((r) => r.id === id)];
      const c = await this.judge(id, all, at);
      let first = c?.first;
      for (const { by } of first ? [] : store.all('SELECT DISTINCT by FROM records WHERE id=?', id)) if (await R.identity(by) === id) first = by;
      moved.set(id, { c, first, counted: new Set((c?.counted || []).map(same)) });
    }
    store.tx(() => {
      for (const r of old) if (!has.has(same(r))) store.run('DELETE FROM chain WHERE height=? AND place=?', r.height, r.place);
      for (const r of rows) if (!had.has(same(r))) store.run('INSERT INTO chain VALUES (?,?,?,?,?,0)', r.height, r.place, r.rid, r.id, r.item);
      for (const [id, { c, first, counted }] of moved) {
        for (const r of store.all('SELECT height,place,rid FROM chain WHERE id=?', id)) store.run('UPDATE chain SET counted=? WHERE height=? AND place=?', +counted.has(same(r)), r.height, r.place);
        this.relay.in.move(id, c, first);
      }
      store.run("INSERT INTO meta VALUES ('chain',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", String(at));
    });
    this.at = at; this.good = this.relay.clock(); this.why = null;
    return moved.size;
  }

  /** Who is in control, counting records up to the limit. Every relay stops at the same one. */
  async judge(id, rows, at) {
    const all = rows.map((r) => ({ ...r, rec: parse(r.item) })), c = await controlOf(R, id, all, at);
    let size = 0;
    const over = c?.counted.find((e) => (size += e.item.length) > MOST);
    return over ? controlOf(R, id, all.slice(0, all.indexOf(over)), at) : c;
  }

  /** Only properly signed recovery records are kept. */
  async check({ height, place, record }) {
    if (!Number.isSafeInteger(height) || !Number.isSafeInteger(place) || typeof record !== 'string') return null;
    const known = this.relay.store.one('SELECT height,place,rid,id,item FROM chain WHERE height=? AND place=? AND item=?', height, place, record);
    if (known) return known;
    try {
      const rec = parse(record), { type, id: rid } = await R.checkValue(rec);
      return type === 'record' && rec.action.startsWith('social.id.') && canon(rec) === record ? { height, place, rid, id: rec.id, item: record } : null;
    } catch { return null; }
  }

  /** What apps are given about these people, in chain order: only the records that count. */
  of(ids) {
    const at = this.height;
    if (at === null) return null;
    return { at, entries: this.relay.store.db.prepare(`SELECT height,place,item FROM chain WHERE counted=1 AND id IN (${ids.map(() => '?').join()}) ORDER BY height,place`).all(...ids) };
  }
}
