// Ðnode hub: relays the store's read-only questions to people's nodes.
//
// Zero dependencies (Node 18+). Runs next to the store on 127.0.0.1:5082; nginx forwards only /network/hub/*.
//   * Nodes connect OUTWARD with long-polls (POST /network/hub/poll), so their owners never open a port.
//     Each node proves who it is with its token (HMAC by the store, secret shared by the store and this hub only).
//   * The store asks through POST /internal/ask (this machine only, HMAC-signed body). Only whitelisted read-only
//     paths are relayed; the agent checks them again before touching its local indexer.
//   * Every 15 seconds (and when a node connects) the hub tells the store who is connected (heights, indexer) and learns which nodes were removed.
//   * Nothing is stored. Restarting the hub just makes nodes reconnect.
import http from 'node:http';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';

export const PATH_RE = /^\/(output\/[0-9a-f]{64}:\d{1,5}|inscription\/[0-9a-f]{64}i\d{1,6}|content\/[0-9a-f]{64}i\d{1,6}|blockcount)$/;
const b64u = (buf) => buf.toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');

export function checkToken(token, secret, nowSec = Math.floor(Date.now() / 1000)) {
  const parts = String(token || '').split('.');
  if (parts.length !== 3) return null;
  const [pid, exp, sig] = parts;
  const want = b64u(crypto.createHmac('sha256', secret).update(`${pid}.${exp}`).digest());
  const a = Buffer.from(sig), b = Buffer.from(want);
  if (a.length !== b.length || !crypto.timingSafeEqual(a, b) || Number(exp) < nowSec) return null;
  return pid;
}

function readBody(req, max) {
  return new Promise((resolve, reject) => {
    const chunks = []; let n = 0;
    req.on('data', (c) => { n += c.length; if (n > max) { reject(new Error('too large')); req.destroy(); } else chunks.push(c); });
    req.on('end', () => resolve(Buffer.concat(chunks)));
    req.on('error', reject);
  });
}
const send = (res, code, obj) => { if (res.writableEnded) return; res.writeHead(code, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' }); res.end(JSON.stringify(obj)); };

export function createHub({ secret, storeUrl = 'http://127.0.0.1:5080', pollMs = 25000, syncMs = 15000, log = () => {} }) {
  if (!secret) throw new Error('NETWORK_HUB_SECRET is required');
  const agents = new Map();      // pid -> { waiting, queue, info, lastSeen }
  const pending = new Map();     // job id -> { pid, resolve }
  let removed = new Set();       // node ids the store has removed (their tokens are refused)
  let syncs = 0, soon = null;

  const height = (v) => (Number.isSafeInteger(v) && v >= 0 ? v : null);
  const agent = (pid) => { if (!agents.has(pid)) agents.set(pid, { waiting: null, queue: [], info: {}, lastSeen: 0 }); return agents.get(pid); };
  function flush(a) {
    if (!a.waiting || !a.queue.length) return;
    const res = a.waiting; a.waiting = null; clearTimeout(res._t);
    send(res, 200, { jobs: a.queue.splice(0, 20) });
  }
  const connected = (pid, at = Date.now()) => { const a = agents.get(pid); return !!a && at - a.lastSeen < 60000; };

  function ask(nodes, path, timeoutMs) {
    const out = {};
    const waits = [];
    for (const pid of nodes) {
      if (!connected(pid)) continue;
      const id = crypto.randomBytes(9).toString('hex');
      waits.push(new Promise((resolve) => {
        const t = setTimeout(() => { pending.delete(id); resolve(); }, timeoutMs);
        pending.set(id, { pid, resolve: (rep) => { clearTimeout(t); pending.delete(id); out[pid] = rep; resolve(); } });
      }));
      const a = agent(pid); a.queue.push({ id, path }); flush(a);
    }
    return Promise.all(waits).then(() => out);
  }

  async function handle(req, res) {
    const url = req.url.split('?')[0];
    const local = ['127.0.0.1', '::1', '::ffff:127.0.0.1'].includes(req.socket.remoteAddress);
    if (req.method === 'GET' && url === '/network/hub/healthz') return send(res, 200, { ok: true, nodes: [...agents.keys()].filter((p) => connected(p)).length });
    if (req.method !== 'POST') return send(res, 404, { ok: false });

    if (url === '/internal/ask') {
      if (!local) return send(res, 404, { ok: false });
      let raw; try { raw = await readBody(req, 64 * 1024); } catch { return send(res, 413, { ok: false }); }
      const sig = String(req.headers['x-hub-signature'] || '');
      const want = crypto.createHmac('sha256', secret).update(raw).digest('hex');
      if (sig.length !== want.length || !crypto.timingSafeEqual(Buffer.from(sig), Buffer.from(want))) return send(res, 403, { ok: false });
      let b; try { b = JSON.parse(raw); } catch { return send(res, 400, { ok: false }); }
      if (!PATH_RE.test(String(b.path)) || !Array.isArray(b.nodes)) return send(res, 400, { ok: false });
      const replies = await ask(b.nodes.slice(0, 20).map(String), b.path, Math.min(Math.max(Number(b.timeout_ms) || 4000, 500), 10000));
      return send(res, 200, { ok: true, replies });
    }

    const pid = checkToken((req.headers.authorization || '').replace(/^Bearer\s+/i, ''), secret);
    if (!pid) return send(res, 401, { ok: false, error: 'Unknown node. Run the installer again to re-pair.' });
    if (removed.has(pid)) return send(res, 403, { ok: false, error: 'This node was removed from the network.' });

    if (url === '/network/hub/poll') {
      let b; try { const raw = await readBody(req, 4096); b = raw.length ? JSON.parse(raw) : {}; } catch { return send(res, 400, { ok: false }); }
      const fresh = !agents.has(pid) || !connected(pid);
      const a = agent(pid);
      a.lastSeen = Date.now();
      if (fresh && syncMs) { clearTimeout(soon); soon = setTimeout(sync, 500); }   // tell the store right away
      a.info = { height: height(b.height), index_height: height(b.index_height), indexer: !!b.indexer, version: String(b.version || '').slice(0, 20) };
      if (a.waiting) { const old = a.waiting; clearTimeout(old._t); send(old, 200, { jobs: [] }); }
      a.waiting = res;
      res._t = setTimeout(() => { if (a.waiting === res) { a.waiting = null; send(res, 200, { jobs: [] }); } }, pollMs);
      req.on('close', () => { if (a.waiting === res) { a.waiting = null; clearTimeout(res._t); } });
      return flush(a);
    }
    if (url === '/network/hub/reply') {
      let b; try { b = JSON.parse(await readBody(req, 7 * 1024 * 1024)); } catch { return send(res, 400, { ok: false }); }
      const p = pending.get(String(b.id));
      if (p && p.pid === pid) p.resolve({ status: Number(b.status) || 0, ctype: String(b.ctype || '').slice(0, 100), body: String(b.body || '') });
      agent(pid).lastSeen = Date.now();
      return send(res, 200, { ok: true });
    }
    return send(res, 404, { ok: false });
  }

  async function sync() {
    const online = {};
    for (const [pid, a] of agents) if (connected(pid)) online[pid] = a.info;
    const raw = JSON.stringify({ ts: Math.floor(Date.now() / 1000), online, check: ++syncs % 40 === 0 });
    try {
      const r = await fetch(storeUrl + '/network/internal/sync', { method: 'POST', body: raw, headers: {
        'Content-Type': 'application/json', 'X-Hub-Signature': crypto.createHmac('sha256', secret).update(raw).digest('hex') } });
      const j = await r.json();
      if (j.ok && Array.isArray(j.removed)) {
        removed = new Set(j.removed);
        for (const pid of [...agents.keys()]) if (removed.has(pid)) { const a = agents.get(pid); if (a.waiting) send(a.waiting, 403, { ok: false }); agents.delete(pid); }
      }
    } catch (e) { log('sync failed', { error: String(e.message || e) }); }
  }

  const server = http.createServer((req, res) => { handle(req, res).catch((e) => { log('error', { error: String(e) }); send(res, 500, { ok: false }); }); });
  const timer = syncMs ? setInterval(sync, syncMs) : null;
  server.on('close', () => timer && clearInterval(timer));
  return { server, ask, sync, agents, setRemoved: (list) => { removed = new Set(list); } };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const log = (msg, extra = {}) => console.log(JSON.stringify({ t: new Date().toISOString(), msg, ...extra }));
  const hub = createHub({ secret: process.env.NETWORK_HUB_SECRET, storeUrl: process.env.NETWORK_STORE_URL || 'http://127.0.0.1:5080', log });
  const port = Number(process.env.NETWORK_HUB_PORT || 5082);
  hub.server.listen(port, '127.0.0.1', () => { log('listening', { port }); hub.sync(); });
}
