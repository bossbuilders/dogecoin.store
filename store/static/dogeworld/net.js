// Live connection: asks the store for a signed ticket, then talks to the realtime server.
// Reconnects with backoff. Works without three.js (unit-testable in Node).

export function csrfToken(doc = globalThis.document) {
  return doc?.querySelector('meta[name="csrf-token"]')?.content || '';
}

export async function api(path, body) {
  const opts = body === undefined
    ? { credentials: 'same-origin', headers: { Accept: 'application/json' } }
    : { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-CSRF-Token': csrfToken() }, body: JSON.stringify(body) };
  const r = await fetch(path, opts);
  let data = null;
  try { data = await r.json(); } catch { /* non-JSON error page */ }
  if (!r.ok) throw Object.assign(new Error(data?.error || `HTTP ${r.status}`), { status: r.status, data });
  return data;
}

// Actions with a platform fee: the store answers 402 with what to pay. ÐWallet pays it (the user approves),
// then we retry with the fee token until the store has seen the payment.
export async function paidApi(path, body, { pay, call = api, wait = (ms) => new Promise((r) => setTimeout(r, ms)), tries = 40, every = 3000, onPaying = () => {} } = {}) {
  try { return await call(path, body); } catch (e) {
    if (e.status !== 402 || !e.data?.pay) throw e;
    const p = e.data.pay;
    if (!pay) throw Object.assign(new Error('Open ÐWallet to pay the platform fee.'), { status: 402, data: e.data });
    await pay({ kind: 'pay', to: p.to, koinu: p.koinu, op_return: p.op_return, memo: `Dogecoin.Store fee · Ð${p.doge}` });
    onPaying(p);
    for (let i = 0; ; i++) {
      try { return await call(path, { ...body, fee_token: p.token }); } catch (e2) {
        if (e2.status !== 409 || !/hasn.t arrived/i.test(e2.data?.error || '') || i >= tries) throw e2;
        await wait(every);
      }
    }
  }
}

export function wsUrl(url, loc = globalThis.location) {
  if (/^wss?:\/\//.test(url)) return url;
  return `${loc.protocol === 'https:' ? 'wss:' : 'ws:'}//${loc.host}${url.startsWith('/') ? url : '/' + url}`;
}

export class Live {
  constructor({ url, zone, getTicket = (z) => api('/dogeworld/api/ticket', { zone: z }), WS = globalThis.WebSocket, onEvent = () => {}, onStatus = () => {} }) {
    this.url = url; this.zone = zone; this.getTicket = getTicket; this.WS = WS;
    this.onEvent = onEvent; this.onStatus = onStatus;
    this.ws = null; this.backoff = 1000; this.stopped = false; this.you = null;
    this.lastSent = 0; this.pending = null;
  }

  async connect() {
    if (this.stopped) return;
    this.onStatus('connecting');
    let t;
    try { t = await this.getTicket(this.zone); }
    catch (e) {
      if (e.status === 401) { this.onStatus('signed_out'); return; }
      return this._retry();
    }
    const ws = new this.WS(wsUrl(t.url || this.url));
    this.ws = ws;
    ws.onopen = () => ws.send(JSON.stringify({ t: 'hello', ticket: t.ticket }));
    ws.onmessage = (e) => {
      let m; try { m = JSON.parse(e.data); } catch { return; }
      if (m.t === 'welcome') { this.you = m.you; this.backoff = 1000; this.onStatus('live', m); }
      this.onEvent(m);
    };
    ws.onclose = (e) => {
      if (this.ws !== ws) return;
      this.ws = null; this.you = null;
      // 4003 bad/used ticket, 4006 replaced by another tab, 4007 kicked: don't fight it.
      if (e.code === 4006) return this.onStatus('elsewhere');
      if (e.code === 4007) return this.onStatus('removed');
      if (e.code === 4005) { this.onStatus('full'); return this._retry(15000); }
      this._retry();
    };
    ws.onerror = () => {};
  }

  _retry(ms) {
    if (this.stopped) return;
    this.onStatus('offline');
    const wait = ms || this.backoff;
    this.backoff = Math.min(this.backoff * 2, 30000);
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.connect(), wait + Math.random() * 500);
  }

  send(obj) {
    if (this.ws && this.ws.readyState === 1 && this.you) { this.ws.send(JSON.stringify(obj)); return true; }
    return false;
  }

  // Position updates are throttled to 10/s and only sent when something changed.
  move(x, z, ry, anim, now = Date.now()) {
    const key = `${x.toFixed(2)},${z.toFixed(2)},${ry.toFixed(2)},${anim}`;
    if (key === this.lastKey && now - this.lastSent < 1000) return;
    if (now - this.lastSent < 100) return;
    if (this.send({ t: 'move', x: +x.toFixed(2), z: +z.toFixed(2), ry: +ry.toFixed(2), anim })) {
      this.lastSent = now; this.lastKey = key;
    }
  }

  async refreshLook() {
    try { const t = await this.getTicket(this.zone); this.send({ t: 'look', ticket: t.ticket }); } catch { /* next reconnect carries it */ }
  }

  async switchZone(zone) {
    this.zone = zone;
    if (this.ws) { const ws = this.ws; this.ws = null; ws.close(1000); }
    this.backoff = 1000;
    await this.connect();
  }

  stop() { this.stopped = true; clearTimeout(this.timer); if (this.ws) this.ws.close(1000); }
}

// Smooth remote players: keep a short buffer of snapshots and render ~120 ms behind.
export class Interp {
  constructor(delay = 120) { this.delay = delay; this.buf = []; }
  push(x, z, ry, anim, t = performance.now()) {
    this.buf.push({ t, x, z, ry, anim });
    if (this.buf.length > 20) this.buf.shift();
  }
  sample(now = performance.now()) {
    const t = now - this.delay, b = this.buf;
    if (!b.length) return null;
    if (t <= b[0].t) return b[0];
    for (let i = b.length - 1; i > 0; i--) {
      if (b[i - 1].t <= t) {
        const a = b[i - 1], c = b[i], k = Math.min(1, (t - a.t) / Math.max(1, c.t - a.t));
        let dr = c.ry - a.ry; while (dr > Math.PI) dr -= Math.PI * 2; while (dr < -Math.PI) dr += Math.PI * 2;
        return { x: a.x + (c.x - a.x) * k, z: a.z + (c.z - a.z) * k, ry: a.ry + dr * k, anim: c.anim };
      }
    }
    return b[b.length - 1];
  }
}
