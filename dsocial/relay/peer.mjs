// Following another relay: everything since our last position, then live, and a regular comparison to fill gaps.
// Nothing a peer says is believed. Every item goes through the same checks as one from a stranger.
import { parse, canon } from '../rules/rules.mjs';
import { FRAME_DEPTH } from './relay.mjs';

const FORGED = new Set(['json', 'size', 'shape', 'body', 'signature', 'secret', 'owner']);
const sleep = (ms, signal) => new Promise((ok) => { const t = setTimeout(ok, ms); signal?.addEventListener('abort', () => { clearTimeout(t); ok(); }, { once: true }); });

/** One WebSocket to a relay, with a question-and-answer call. Used here and by the tests. */
export class Link {
  constructor(url, { timeout = 60000 } = {}) {
    Object.assign(this, { url, timeout, n: 0, asked: new Map(), onpush: () => {} });
    this.ws = new WebSocket(url);
    this.closed = new Promise((ok) => this.ws.addEventListener('close', () => { for (const a of this.asked.values()) a.bad(new Error('closed')); this.asked.clear(); ok(); }));
    this.ready = new Promise((ok, bad) => {
      this.ws.addEventListener('error', () => bad(new Error('no connection')));
      this.ws.addEventListener('close', () => bad(new Error('closed')));
      this.ws.addEventListener('message', ({ data }) => {
        let m;
        try { if (typeof data !== 'string' || data.length > 4_000_000) throw 0; m = parse(data, FRAME_DEPTH); } catch { return this.ws.close(); }
        if (m?.t === 'hello') { this.hello = m; return ok(m); }
        if (m?.t !== 're') return this.onpush(m);
        const a = this.asked.get(m.q);
        if (a) { this.asked.delete(m.q); clearTimeout(a.timer); a.ok(m); }
      });
    });
    this.ready.catch(() => {});
  }
  ask(t, fields = {}, timeout = this.timeout) {
    const q = ++this.n;
    return new Promise((ok, bad) => {
      if (this.ws.readyState !== 1) return bad(new Error('closed'));
      const timer = setTimeout(() => { this.asked.delete(q); bad(new Error('no answer')); this.close(); }, timeout);
      this.asked.set(q, { ok, timer, bad: (e) => { clearTimeout(timer); bad(e); } });
      this.ws.send(canon({ t, q, ...fields }));
    });
  }
  close() { this.ws.close(); }
}

export class Peer {
  /** copy: 'all', 'records' (device approvals and relay notices only), or a list of identity IDs to keep as well. */
  constructor(relay, url, { copy = 'all', compareEvery = 3600, retry = 5 } = {}) {
    Object.assign(this, { relay, url, copy, compareEvery, retry, bad: 0, penalty: 60, refused: new Set(), older: Infinity, stopped: new AbortController(), state: 'off' });
  }
  start() { this.running = this.run(); return this; }
  async stop() { this.stopped.abort(); this.link?.close(); await this.running; }

  async run() {
    const { signal } = this.stopped;
    let wait = this.retry;
    while (!signal.aborted) {
      const began = Date.now();
      try { await this.follow(); } catch (e) { this.why = e.message; }
      this.link?.close();
      this.state = 'off';
      if (signal.aborted) break;
      if (this.bad >= 10) {                       // keeps sending rubbish: leave it alone, each time for longer
        this.relay.log(`a peer sent ${this.bad} bad items; not asking it again for ${this.penalty}s`);
        const rest = this.penalty;
        this.bad = 0; this.penalty = Math.min(rest * 2, 86400);
        await sleep(rest * 1000, signal);
      } else {
        if (Date.now() - began > 60000) wait = this.retry;
        await sleep(wait * 1000 * (0.75 + Math.random() / 2), signal);
        wait = Math.min(wait * 2, 300);
      }
    }
  }

  wants(item) { return this.copy === 'all' || !item?.head || item.head.kind === 'relay' || (Array.isArray(this.copy) && this.copy.includes(item.head.id)); }

  async pull(item) {
    if (!this.wants(item)) return;
    let r = await this.relay.put(item);
    if (r === 'device' && item.head) {            // its approval may not have reached us yet
      const got = await this.ask('records', { ids: [item.head.id] });
      for (const x of got.items || []) await this.relay.put(x);
      r = await this.relay.put(item);
    }
    if (FORGED.has(r) && ++this.bad >= 10) throw new Error('bad peer');
    return r;
  }
  async ask(t, fields) {
    for (let i = 0; ; i++) {
      const a = await this.link.ask(t, fields);
      if (a.no !== 'slow' || i > 60) return a;
      await sleep(1000, this.stopped.signal);
    }
  }

  async follow() {
    const { store } = this.relay, link = this.link = new Link(this.url, { timeout: 75000 });
    const late = setTimeout(() => link.close(), 20000);
    const hello = await link.ready.finally(() => clearTimeout(late));
    if (hello.v !== 1 || typeof hello.epoch !== 'string') throw new Error('not a relay we understand');
    if (this.relay.key && hello.relay === this.relay.key.dev) throw new Error('that is this relay itself');
    const row = store.one('SELECT epoch,n FROM peers WHERE url=?', this.url);
    let after = row?.epoch === hello.epoch ? row.n : 0;       // it started over, so do we
    this.state = 'catching up';
    let comparing;
    try {
      for (;;) {
        if (this.state !== 'live' && after >= hello.top) { this.state = 'live'; comparing = this.keepComparing(link); }
        const a = await this.ask('since', { after });         // with nothing new, this waits at their end
        if (!Array.isArray(a.items) || !Number.isSafeInteger(a.after) || a.after < after) throw new Error(a.no || 'odd answer');
        for (const item of a.items) await this.pull(item);
        if (a.after === after) continue;
        after = a.after;
        store.run('INSERT INTO peers VALUES (?,?,?) ON CONFLICT(url) DO UPDATE SET epoch=excluded.epoch, n=excluded.n', this.url, hello.epoch, after);
      }
    } finally { link.close(); await comparing; }
  }
  async keepComparing(link) {
    try {
      while (link.ws.readyState === 1 && !this.stopped.signal.aborted) {
        await this.compare();
        await Promise.race([sleep(this.compareEvery * 1000, this.stopped.signal), link.closed]);
      }
    } catch (e) { this.why = e.message; link.close(); }
  }

  /** The newest days that hold anything, and one older stretch each time, until all of history has been gone over. */
  async compare() {
    if (this.copy !== 'all') return;
    await this.stretch(Math.floor(this.relay.clock() / 86400) + 2);
    if (this.older !== Infinity) await this.stretch(this.older);
  }
  async stretch(before) {
    const a = await this.ask('digest', { before }), theirs = new Map(Array.isArray(a.days) ? a.days : []);
    const low = theirs.size < 30 ? -1 : Math.min(...theirs.keys());       // they have nothing else before this
    const days = new Set([...theirs.keys(), ...this.relay.in.daysBefore(before, 30).filter((d) => d >= low)]);
    for (const day of [...days].sort((x, y) => y - x)) {
      if (Number.isSafeInteger(day) && (theirs.get(day) || '') !== this.relay.in.digest(day)) await this.level(day);
    }
    this.older = low < 0 ? Infinity : low;
  }
  async level(day) {
    const theirs = new Set(), mine = new Set(this.relay.in.ids(day, '', 1e9));
    for (let after = ''; theirs.size < 200000;) {
      const a = await this.ask('ids', { day, after });
      if (!Array.isArray(a.ids) || !a.ids.length || !a.ids.every((x) => /^[0-9a-f]{64}-?$/.test(x)) || a.ids.at(-1) <= after) break;
      a.ids.forEach((x) => theirs.add(x)); after = a.ids.at(-1);
    }
    if (this.moves !== this.relay.in.moves) { this.moves = this.relay.in.moves; this.refused.clear(); }      // a wallet moved, so the answer may differ now
    const lacks = (have, x) => !have.has(x) && !(x.endsWith('-') && have.has(x.slice(0, -1)));
    const get = [...theirs].filter((x) => lacks(mine, x) && !this.refused.has(x)).map((x) => x.slice(0, 64));
    const give = [...mine].filter((x) => lacks(theirs, x)).map((x) => x.slice(0, 64));
    const first = (x, y) => (x.action ? 0 : 1) - (y.action ? 0 : 1) || (x.ts ?? x.head.ts) - (y.ts ?? y.head.ts);
    for (let i = 0; i < get.length; i += 30) {
      const a = await this.ask('items', { ids: get.slice(i, i + 30) });
      for (const item of (Array.isArray(a.items) ? a.items : []).sort(first)) await this.pull(item);
    }
    const now = new Set(this.relay.in.ids(day, '', 1e9));
    for (const x of theirs) if (lacks(now, x)) this.refused.add(x);       // don't ask for these again every hour
    if (this.refused.size > 100000) this.refused.clear();
    const { store } = this.relay, offer = give.map((id) => { const l = store.one('SELECT type FROM log WHERE id=?', id); return l && store.item(l.type, id); }).filter(Boolean).map((t) => parse(t)).sort(first);
    for (const item of offer) await this.ask('put', { item });
  }
}
