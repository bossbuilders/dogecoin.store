// Talking to several relays at once, and believing none of them.
import { parse, canon } from '../rules/rules.mjs';
import { agreed, controlOf } from './chain.mjs';

const ENOUGH = 2;                                 // an item counts as sent when this many relays have it
const freeze = (v) => { if (v && typeof v === 'object') { Object.values(v).forEach(freeze); Object.freeze(v); } return v; };

/** One relay: connects when needed, comes back after a break, signs in when asked to. */
export class RelayLine {
  constructor(url, pool) { Object.assign(this, { url, pool, n: 0, asked: new Map(), subs: new Map(), wait: 1000, state: 'off', signed: false }); }
  open() {
    if (this.ws && this.ws.readyState < 2) return this.ready;
    clearTimeout(this.timer);
    this.state = 'connecting'; this.signed = false;
    const ws = this.ws = new this.pool.WebSocket(this.url);
    this.ready = new Promise((ok, bad) => {
      const late = setTimeout(() => ws.close(), 10000);
      ws.onmessage = ({ data }) => {
        let m; try { if (typeof data !== 'string' || data.length > 4e6) throw 0; m = parse(data, 36); } catch { ws.close(); return; }
        if (m?.t === 'hello' && !this.hello) {
          if (m.v !== 1) return ws.close();
          clearTimeout(late); this.hello = m; this.state = 'open'; this.wait = 1000;
          for (const [q, { filter }] of this.subs) ws.send(canon({ t: 'sub', q, ...filter }));
          this.pool.changed(); return ok(this);
        }
        if (m?.t === 're') { const a = this.asked.get(m.q); this.asked.delete(m.q); return a?.(m); }
        if (m?.t === 'event') return this.subs.get(m.q)?.heard(m.item, this);
        if (m?.t === 'drop') return this.pool.ondrop(m, this);
      };
      ws.onclose = () => {
        clearTimeout(late); if (this.ws !== ws) return;
        this.state = 'off'; this.signed = false; this.hello = null;
        for (const a of this.asked.values()) a({ no: 'offline' }); this.asked.clear();
        bad(new Error('offline')); this.pool.changed();
        if (!this.pool.stopped) { this.timer = setTimeout(() => this.open().catch(() => {}), this.wait * (0.75 + Math.random() / 2)); this.wait = Math.min(this.wait * 2, 60000); }
      };
      ws.onerror = () => {};
    });
    this.ready.catch(() => {});
    return this.ready;
  }
  /** Always answers. {no: 'offline'} when it can't. */
  async ask(t, fields = {}, ms = 15000) {
    try { await this.open(); } catch { return { no: 'offline' }; }
    const q = ++this.pool.q;
    return new Promise((ok) => {
      const timer = setTimeout(() => { this.asked.delete(q); ok({ no: 'offline' }); this.ws.close(); }, ms);
      this.asked.set(q, (m) => { clearTimeout(timer); ok(m); });
      this.ws.send(canon({ t, q, ...fields }));
    });
  }
  /** 'ok', or why not: removed, expired, device, offline… */
  async signIn(me) {
    if (this.signed && this.state === 'open') return 'ok';
    try { await this.open(); } catch { return 'offline'; }
    // The address we dialled goes in the signature, not the one it claims, so a relay can't pass our answer on to another.
    const a = await this.ask('auth', await me.relayAuth(this.url, this.hello.nonce));
    if (a.nonce && this.hello) this.hello.nonce = a.nonce;
    this.signed = a.r === 'ok';
    return a.r || a.no;
  }
  close() { clearTimeout(this.timer); this.ws?.close(); }
}

export class Pool {
  constructor({ urls, rules, WebSocket = globalThis.WebSocket, now = () => Math.floor(Date.now() / 1000) }) {
    Object.assign(this, { rules, WebSocket, now, q: 0, stopped: false, people: new Map(), unknown: new Map(), onchange: () => {}, ondrop: () => {} });
    this.lines = [...new Set(urls)].map((u) => new RelayLine(u, this));
  }
  start() { for (const l of this.lines) l.open(); return this; }
  stop() { this.stopped = true; this.lines.forEach((l) => l.close()); }
  get online() { return this.lines.filter((l) => l.state === 'open').length; }
  changed() { this.onchange(this.online); }

  /**
   * Gives an item to every relay. told(n) hears how many have it. Ends with {have, sent, why}: why holds each refusal.
   * sent means at least two. Nothing that fewer relays took may be shown as sent.
   */
  async put(item, { told = () => {}, first = [] } = {}) {
    let have = 0; const why = {};
    await Promise.all(this.lines.map(async (l) => {
      let a = {};
      for (let i = 0; i < 3; i++) {
        for (const x of first) await l.ask('put', { item: x });      // an approval the relay may not have yet
        a = await l.ask('put', { item });
        if (a.no !== 'slow') break;
        await new Promise((ok) => setTimeout(ok, 1500));
      }
      if (a.r === 'ok' || a.r === 'have') told(++have); else why[l.url] = a.no || 'offline';
    }));
    return { have, sent: have >= ENOUGH, why };
  }
  /** Sends everything that is waiting, in order. */
  flush(me, told = () => {}) {
    return (this.flushing ||= (async () => {
      const out = [];
      for (const { k, id, item } of await me.outbox()) {
        const r = await this.put(item, { told: (n) => told(id, n), first: me.approval ? [me.approval] : [] });
        if (r.sent) await me.sent(k);
        out.push({ id, ...r });
        if (!r.have) break;                       // no relay answers: the rest would only wait as well
      }
      return out;
    })().finally(() => { this.flushing = null; }));
  }

  /** The device approvals and removals of these people, and what the chain says about them, from every relay. Kept for five minutes. */
  async records(ids, fresh = false) {
    const need = [...new Set(ids)].filter((i) => fresh || !(this.people.get(i)?.at > Date.now() - 300000));
    for (let i = 0; i < need.length; i += 100) {
      const some = need.slice(i, i + 100), all = await Promise.all(this.lines.map((l) => this.recordsFrom(l, some)));
      const got = new Map(some.map((id) => [id, { list: new Map((this.people.get(id)?.list || []).map((r) => [canon(r), r])), chains: new Map(this.people.get(id)?.chains) }]));
      for (const { url, items, chain, asked } of all) {
        for (const r of items) { const m = got.get(r?.id)?.list; if (m && m.size < 500) { const k = canon(r); if (!m.has(k)) m.set(k, freeze(r)); } }
        for (const id of asked) got.get(id).chains.delete(url);
        for (const [id, c] of chain) got.get(id).chains.set(url, c);
      }
      if (all.some((a) => a.asked.length)) for (const [id, { list, chains }] of got) this.people.set(id, { at: Date.now(), list: [...list.values()], chains });
    }
  }
  /** One relay's answer. Someone with very much gets an answer of their own. */
  async recordsFrom(line, ids) {
    const out = { url: line.url, items: [], chain: new Map(), asked: [] };
    for (let left = ids; left.length;) {
      const a = await line.ask('records', { ids: left });
      if (!Array.isArray(a.items)) break;
      const n = Number.isSafeInteger(a.left) && a.left > 0 && a.left < left.length ? left.length - a.left : left.length, did = left.slice(0, n);
      out.items.push(...a.items); out.asked.push(...did);
      if (Number.isSafeInteger(a.chain?.at) && Array.isArray(a.chain.entries)) for (const id of did) out.chain.set(id, { at: a.chain.at, entries: a.chain.entries.filter((e) => e?.rec?.id === id) });
      left = left.slice(n);
    }
    return out;
  }
  /**
   * Who controls an identity, by what the relays said last. moved: no longer the wallet its ID came from.
   * sure: at least two relays that read Dogecoin agree. Without that, only the first wallet can be meant.
   */
  async control(id) {
    const p = this.people.get(id);
    if (!p) return { controller: null, kept: [], counted: [], moved: false, sure: false };
    if (p.control) return p.control;
    const said = agreed([...(p.chains?.values() || [])]), c = said && await controlOf(this.rules, id, said.entries, said.at);
    if (c) return (p.control = { ...c, at: said.at, moved: c.controller !== c.first, sure: true });
    let controller = null;
    for (const r of p.list) if (typeof r.by === 'string' && await this.rules.identity(r.by).catch(() => null) === id) { controller = r.by; break; }
    return (p.control = { controller, first: controller, tip: null, seq: 0, recovery: null, pending: null, kept: [], counted: [], at: said?.at, moved: false, sure: !!said });
  }
  /**
   * What became of a record that was sent to Dogecoin: 'counts', 'wait' (not read yet, or too few relays say), or 'lost': something else
   * got there first, so it can't count any more. Before sending, 'wait' means it would count if it came next.
   */
  async fate(id, rec) {
    await this.records([id], true);
    const c = await this.control(id), same = canon(rec);
    if (!c.sure) return 'wait';
    if (c.counted.some((e) => canon(e.rec) === same)) return 'counts';
    const next = await controlOf(this.rules, id, [...c.counted, { height: c.at, place: 0, rec }], c.at);
    return next?.counted.some((e) => canon(e.rec) === same) ? 'wait' : 'lost';
  }

  /**
   * Every device these wallets approved for an identity, also when another wallet is in control now: [{dev, by, ts, exp, removed, last, seen}].
   * last: its newest genuine event, which a move names to keep its posts. seen: when that was. Removed ones have the last their removal named.
   */
  async devices(id, wallets) {
    const all = await Promise.all(this.lines.map((l) => l.ask('past', { id }))), recs = new Map(), heads = new Map(), devs = new Map();
    for (const a of all) {
      for (const r of (Array.isArray(a.items) ? a.items : []).slice(0, 1000)) if (r?.id === id && wallets.includes(r.by) && await this.rules.checkValue(freeze(r)).catch(() => null)) recs.set(canon(r), r);
      for (const e of (Array.isArray(a.last) ? a.last : []).slice(0, 1000)) { const ok = e?.head?.id === id && await this.rules.checkValue(freeze(e)).catch(() => null); if (ok) heads.set(ok.id, e.head); }
    }
    for (const r of recs.values()) if (r.action === 'social.device.add') {
      const d = devs.get(r.dev) || { dev: r.dev, by: r.by, ts: r.ts, exp: 0, removed: false, last: null, seen: null, adds: [] };
      d.ts = Math.min(d.ts, r.ts); d.exp = Math.max(d.exp, r.exp); d.adds.push(r); devs.set(r.dev, d);
    }
    for (const r of recs.values()) { const d = devs.get(r.dev); if (d && r.action === 'social.device.revoke') { d.removed = true; d.last = r.last; d.seen = heads.get(r.last)?.ts ?? null; } }
    for (const d of devs.values()) {
      if (!d.removed) for (const [eid, h] of heads) if (h.dev === d.dev && (!d.seq || h.seq > d.seq) && d.adds.some((a) => h.ts >= a.ts - 600 && h.ts <= a.exp)) Object.assign(d, { last: eid, seen: h.ts, seq: h.seq });
      delete d.adds; delete d.seq;
    }
    return { list: [...devs.values()].sort((a, b) => (b.seen ?? b.ts) - (a.seen ?? a.ts)), answered: all.filter((a) => a.items).length };
  }

  /** Out of these events, the ones that are truly from the people they name. Returns {id, item, from}. */
  async judge(found) {
    const byId = new Map();
    for (const e of found) { const id = e.item?.head?.id; if (typeof id === 'string') byId.set(id, [...(byId.get(id) || []), e]); }
    await this.records([...byId.keys()]);
    // A device we've never heard of may have been approved a moment ago. Ask again, but not for the same one over and over.
    const strange = [...byId].filter(([id, list]) => list.some(({ item: { head: { dev } } }) => {
      if ((this.people.get(id)?.list || []).some((r) => r.dev === dev && r.action === 'social.device.add') || this.unknown.get(dev) > Date.now() - 30000) return false;
      this.unknown.set(dev, Date.now()); return true;
    })).map(([id]) => id);
    if (this.unknown.size > 5000) this.unknown.clear();
    await this.records(strange, true);
    const good = [];
    for (const [id, list] of byId) {
      const { controller, kept } = await this.control(id), records = this.people.get(id)?.list || [];
      if (!controller) continue;
      let events = list.map((e) => e.item);
      const ended = new Set([...records.filter((r) => r.action === 'social.device.revoke'), ...kept].map((r) => r.dev));
      if (events.some((e) => ended.has(e.head.dev))) {                // show that each leads up to the device's last genuine event
        const heads = await Promise.all(this.lines.map((l) => this.chain(l, id)));
        events = [...events, ...heads.flat()];
      }
      const counted = new Set((await this.rules.history({ id, controller, kept, records, events })).counted);
      for (const e of list) if (counted.has(e.id) && e.item.head.ts <= this.now() + 600) good.push(e);
    }
    return good;
  }
  async chain(line, id) {
    const out = []; let before;
    for (let i = 0; i < 50; i++) {
      const a = await line.ask('get', { authors: [id], heads: true, limit: 200, ...(before ? { before } : {}) });
      if (!a.items?.length) break;
      out.push(...a.items.map(freeze));
      if (!a.more) break;
      const last = a.items.at(-1); before = { ts: last.head.ts, id: (await this.rules.checkValue(last).catch(() => ({}))).id || '0'.repeat(64) };
    }
    return out;
  }

  /** Asks every relay, puts the answers together and drops what doesn't check. Newest first. `answered` says how many relays did. */
  async get(filter) {
    const all = await Promise.all(this.lines.map(async (l) => ({ l, a: await l.ask('get', filter) }))), found = new Map();
    for (const { l, a } of all) for (const item of Array.isArray(a.items) ? a.items : []) {
      let id; try { ({ id } = await this.rules.checkValue(freeze(item))); } catch { continue; }
      if (!item.head || !this.matches(filter, item)) continue;
      const e = found.get(id);
      if (!e) found.set(id, { id, item, from: [l.url] });
      else { e.from.push(l.url); if (!e.item.body && item.body) e.item = item; }
    }
    const items = (await this.judge([...found.values()])).sort((x, y) => y.item.head.ts - x.item.head.ts || (x.item.head.dev === y.item.head.dev ? y.item.head.seq - x.item.head.seq : x.id < y.id ? -1 : 1));
    return { items: items.slice(0, filter.limit || 200), answered: all.filter(({ a }) => a.items).length, asked: all.length };
  }
  matches(f, e) {
    return (!f.authors || f.authors.includes(e.head.id)) && (!f.kinds || f.kinds.includes(e.head.kind)) && (!f.re || f.re.includes(e.body?.re))
      && (f.place === undefined || e.body?.place === f.place) && !(f.since > e.head.ts) && !(f.until < e.head.ts);
  }
  /** Live from now on. heard({id, item}) is called once for each. Returns a way to stop. */
  listen(filter, heard) {
    const seen = new Set(), q = ++this.q, got = async (item) => {
      try {
        const { id } = await this.rules.checkValue(freeze(item), this.now());
        if (seen.has(id) || !item.head || !this.matches(filter, item)) return;
        seen.add(id);
        const [e] = await this.judge([{ id, item, from: [] }]);
        if (e) heard(e); else seen.delete(id);
      } catch { /* not genuine */ }
    };
    for (const l of this.lines) { l.subs.set(q, { filter, heard: got }); if (l.state === 'open') l.ws.send(canon({ t: 'sub', q, ...filter })); }
    return () => { for (const l of this.lines) { l.subs.delete(q); if (l.state === 'open') l.ws.send(canon({ t: 'unsub', q: ++this.q, of: q })); } };
  }

  /** The newest event any relay has from this device: what a removal names as its last. Null if it never said anything. */
  async lastOf(id, dev) {
    const all = (await Promise.all(this.lines.map((l) => this.chain(l, id)))).flat().filter((e) => e.head?.dev === dev && e.head.id === id).sort((a, b) => b.head.seq - a.head.seq);
    for (const e of all) { const ok = await this.rules.checkValue(e).catch(() => null); if (ok) return ok.id; }
    return null;
  }

  /** Where this device stands by everything the relays know: approved, expired, removed, moved (only an earlier wallet approved it) or unknown. */
  async standing(id, dev) {
    await this.records([id], true);
    const { controller, moved } = await this.control(id), t = this.now(), mine = [];
    for (const r of this.people.get(id)?.list || []) if (r.dev === dev && r.by === controller && await this.rules.checkValue(r).catch(() => null)) mine.push(r);
    if (mine.some((r) => r.action === 'social.device.revoke')) return 'removed';
    const adds = mine.filter((r) => r.action === 'social.device.add');
    return adds.some((r) => r.exp > t) ? 'approved' : adds.length ? 'expired' : moved ? 'moved' : 'unknown';
  }
}
