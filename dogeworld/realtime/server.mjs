// DogeWorld live server: presence, movement, chat, emotes and player-to-player interactions.
//
// Zero dependencies (Node 18+). Runs next to the store behind nginx at /dogeworld/ws.
// Trust model:
//   * A player joins only with a ticket signed by the store (HMAC-SHA256, 2-minute expiry, single use).
//     The ticket fixes who they are, their name, their look and which emotes they own.
//   * The server never touches DOGE, wallets or inventory. It can't grant, sell or change items.
//   * Positions are checked (world bounds, top speed); chat is length- and rate-limited.
//   * Nothing is stored. Restarting the server only drops live presence.
import http from 'node:http';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { FightClub, OCTAGON } from './fight.mjs';
import { Arcade, ARCADE } from './arcade.mjs';

const GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11';
export const LIMITS = {
  maxPayload: 16384,
  helloTimeoutMs: 5000,
  tickMs: 100,             // 10 state snapshots per second
  maxSpeed: 9,             // metres per second (run speed 7 + slack)
  worldRadius: 90,
  interactRange: 6,
  highfiveWindowMs: 10000,
  chatMax: 140,
  chatBurst: 3, chatRefillMs: 1500,
  emoteBurst: 3, emoteRefillMs: 1200,
  moveMaxPerSec: 20,
  idleKickMs: 120000,
};
const ANIMS = new Set(['idle', 'walk', 'run', 'sit']);
const INTERACTIONS = new Set(['wave', 'highfive', 'follow']);

// ---------- tickets ----------
const b64u = (buf) => buf.toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const unb64u = (s) => Buffer.from(s.replace(/-/g, '+').replace(/_/g, '/'), 'base64');

export function verifyTicket(ticket, secret, nowSec = Math.floor(Date.now() / 1000)) {
  if (typeof ticket !== 'string' || ticket.length > 12000) return null;
  const parts = ticket.split('.');
  if (parts.length !== 2) return null;
  const raw = unb64u(parts[0]);
  const sig = unb64u(parts[1]);
  const want = crypto.createHmac('sha256', secret).update(raw).digest();
  if (sig.length !== want.length || !crypto.timingSafeEqual(sig, want)) return null;
  let body;
  try { body = JSON.parse(raw.toString('utf8')); } catch { return null; }
  if (body.v !== 1 || typeof body.exp !== 'number' || body.exp < nowSec) return null;
  if (typeof body.pid !== 'string' || typeof body.zone !== 'string' || typeof body.nonce !== 'string') return null;
  return body;
}

export function signTicket(body, secret) {   // for tests and local tools only; the store issues real tickets
  const raw = Buffer.from(JSON.stringify(body), 'utf8');
  return b64u(raw) + '.' + b64u(crypto.createHmac('sha256', secret).update(raw).digest());
}

// ---------- minimal RFC 6455 framing ----------
function encodeFrame(text, opcode = 1) {
  const payload = Buffer.from(text, 'utf8');
  const n = payload.length;
  let head;
  if (n < 126) head = Buffer.from([0x80 | opcode, n]);
  else if (n < 65536) { head = Buffer.alloc(4); head[0] = 0x80 | opcode; head[1] = 126; head.writeUInt16BE(n, 2); }
  else { head = Buffer.alloc(10); head[0] = 0x80 | opcode; head[1] = 127; head.writeBigUInt64BE(BigInt(n), 2); }
  return Buffer.concat([head, payload]);
}

class Conn {
  constructor(socket, onMessage, onClose) {
    this.socket = socket; this.buf = Buffer.alloc(0); this.closed = false;
    this.onMessage = onMessage; this.onClose = onClose;
    socket.setNoDelay(true);
    socket.on('data', (d) => this._data(d));
    socket.on('close', () => this._closed());
    socket.on('error', () => this._closed());
  }
  send(obj) {
    if (this.closed) return;
    if (this.socket.writableLength > 512 * 1024) return this.close(1008, 'too slow');   // don't buffer forever
    this.socket.write(encodeFrame(typeof obj === 'string' ? obj : JSON.stringify(obj)));
  }
  close(code = 1000, reason = '') {
    if (this.closed) return;
    const r = Buffer.from(reason.slice(0, 100));
    const p = Buffer.alloc(2 + r.length); p.writeUInt16BE(code, 0); r.copy(p, 2);
    try { this.socket.end(Buffer.concat([Buffer.from([0x88, p.length]), p])); } catch { /* ignore */ }
    this._closed();
  }
  _closed() { if (!this.closed) { this.closed = true; this.onClose(this); this.socket.destroy(); } }
  _data(chunk) {
    this.buf = Buffer.concat([this.buf, chunk]);
    while (this.buf.length >= 2) {
      const b0 = this.buf[0], b1 = this.buf[1];
      const fin = b0 & 0x80, opcode = b0 & 0x0f, masked = b1 & 0x80;
      let len = b1 & 0x7f, off = 2;
      if (len === 126) { if (this.buf.length < 4) return; len = this.buf.readUInt16BE(2); off = 4; }
      else if (len === 127) { if (this.buf.length < 10) return; const big = this.buf.readBigUInt64BE(2); if (big > BigInt(LIMITS.maxPayload)) return this.close(1009, 'too big'); len = Number(big); off = 10; }
      if (!masked) return this.close(1002, 'unmasked');
      if (len > LIMITS.maxPayload) return this.close(1009, 'too big');
      if (this.buf.length < off + 4 + len) return;
      const mask = this.buf.subarray(off, off + 4);
      const data = Buffer.from(this.buf.subarray(off + 4, off + 4 + len));
      for (let i = 0; i < data.length; i++) data[i] ^= mask[i & 3];
      this.buf = this.buf.subarray(off + 4 + len);
      if (!fin || opcode === 0) return this.close(1003, 'fragments not supported');
      if (opcode === 8) return this.close(1000);
      if (opcode === 9) { this.socket.write(Buffer.concat([Buffer.from([0x8a, data.length]), data])); continue; }
      if (opcode === 10) continue;
      if (opcode !== 1) return this.close(1003, 'text only');
      this.onMessage(this, data.toString('utf8'));
      if (this.closed) return;
    }
  }
}

// ---------- helpers ----------
const CONTROL = new RegExp('[\\u0000-\\u001f\\u007f\\u2028\\u2029\\u202a-\\u202e\\u2066-\\u2069]', 'g');
const clean = (s, max) => String(s ?? '').replace(CONTROL, '').trim().slice(0, max);
const num = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const round = (v) => Math.round(v * 100) / 100;

class Bucket {
  constructor(burst, refillMs) { this.burst = burst; this.refillMs = refillMs; this.tokens = burst; this.at = Date.now(); }
  take() {
    const now = Date.now();
    this.tokens = Math.min(this.burst, this.tokens + (now - this.at) / this.refillMs); this.at = now;
    if (this.tokens < 1) return false;
    this.tokens -= 1; return true;
  }
}

// ---------- server ----------
export function createWorldServer({ secret, zones = {}, allowedOrigins = [], allowNoOrigin = false, path = '/dogeworld/ws', log = defaultLog,
                                   storeUrl = 'http://127.0.0.1:5080', storeCall = null, fightRules = null, gameRules = {} } = {}) {
  if (!secret || secret.length < 16) throw new Error('DOGEWORLD_TICKET_SECRET must be set (16+ characters)');
  const players = new Map();       // pid -> player
  const byUid = new Map();         // uid -> pid  (one live session per account)
  const usedNonces = new Map();    // nonce -> exp
  const pendingHighfives = new Map(); // `${from}>${to}` -> time
  // Founded cities are zones too ("city-<slug>"). The store only issues signed tickets for cities that exist.
  const CITY_ZONE = /^city-[a-z0-9][a-z0-9-]{1,30}[a-z0-9]$/;
  const zoneCfg = (z) => zones[z] || (CITY_ZONE.test(z) ? { name: z.slice(5).replace(/-/g, ' '), max_players: 40 } : null);
  const club = new FightClub({ secret, storeUrl, storeCall, players, log, rules: fightRules,
    send: (p, m) => p.conn.send(m), broadcast: (zone, m) => broadcast(zone, m) });
  const arcade = new Arcade({ secret, storeUrl, storeCall, players, log, rules: gameRules,
    send: (p, m) => p.conn.send(m), broadcast: (zone, m) => broadcast(zone, m) });

  const server = http.createServer((req, res) => {
    if (req.url === '/healthz' || req.url === path.replace(/\/ws$/, '/healthz')) {
      res.writeHead(200, { 'content-type': 'application/json', 'cache-control': 'no-store' });
      return res.end(JSON.stringify({ ok: true, service: 'dogeworld-realtime', players: players.size }));
    }
    res.writeHead(404); res.end();
  });

  server.on('upgrade', (req, socket) => {
    const origin = req.headers.origin;
    const okOrigin = origin ? allowedOrigins.includes(origin) : allowNoOrigin;
    const key = req.headers['sec-websocket-key'];
    if (req.url.split('?')[0] !== path || !okOrigin || !key || (req.headers.upgrade || '').toLowerCase() !== 'websocket') {
      socket.end('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n');
      return;
    }
    const accept = crypto.createHash('sha1').update(key + GUID).digest('base64');
    socket.write('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n' +
                 `Sec-WebSocket-Accept: ${accept}\r\n\r\n`);
    const conn = new Conn(socket, onMessage, onClose);
    conn.helloTimer = setTimeout(() => conn.close(4001, 'hello timeout'), LIMITS.helloTimeoutMs);
  });

  function publicPlayer(p) {
    return { id: p.pid, name: p.name, look: p.look, x: round(p.x), z: round(p.z), ry: round(p.ry), anim: p.anim, role: p.role === 'admin' ? 'admin' : undefined,
             fight: p.fight || null, fighting: !!p.fightId, playing: !!p.matchId, titles: titles(p) };
  }

  function titles(p) {
    const g = p.games?.games || {};
    return Object.keys(g).filter((k) => g[k]?.champion).slice(0, 8);
  }

  function zonePlayers(zone) { return [...players.values()].filter((p) => p.zone === zone); }

  function broadcast(zone, msg, exceptPid = null) {
    const s = JSON.stringify(msg);
    for (const p of players.values()) if (p.zone === zone && p.pid !== exceptPid) p.conn.send(s);
  }

  function admit(conn, body) {
    const now = Math.floor(Date.now() / 1000);
    for (const [n, exp] of usedNonces) if (exp < now) usedNonces.delete(n);
    if (usedNonces.has(body.nonce)) return conn.close(4003, 'ticket already used');
    usedNonces.set(body.nonce, body.exp);
    const cfg = zoneCfg(body.zone);
    if (!cfg) return conn.close(4004, 'unknown zone');
    if (zonePlayers(body.zone).length >= (cfg.max_players || 60)) return conn.close(4005, 'zone full');
    const old = byUid.get(body.uid);
    if (old && players.has(old)) players.get(old).conn.close(4006, 'signed in somewhere else');
    const [sx, , sz] = cfg.spawn || [0, 0, 0];
    const p = {
      pid: body.pid, uid: body.uid, name: clean(body.name, 20) || 'Doge', look: body.look || {}, role: body.role,
      emotes: new Set(Array.isArray(body.emotes) ? body.emotes : []), zone: body.zone, fight: body.fight || null, fightId: null,
      games: body.games || null, gamesOpen: Array.isArray(body.games_open) ? body.games_open : null, matchId: null, tableId: null,
      x: sx + (Math.random() - 0.5) * 4, z: sz + (Math.random() - 0.5) * 4, ry: Math.PI, anim: 'idle',
      lastMoveAt: Date.now(), lastActive: Date.now(), moveWindow: { at: Date.now(), n: 0 },
      chat: new Bucket(LIMITS.chatBurst, LIMITS.chatRefillMs), emote: new Bucket(LIMITS.emoteBurst, LIMITS.emoteRefillMs),
      conn, dirty: true,
    };
    conn.player = p;
    players.set(p.pid, p); byUid.set(p.uid, p.pid);
    conn.send({ t: 'welcome', you: publicPlayer(p), zone: { id: p.zone, name: cfg.name }, players: zonePlayers(p.zone).filter((q) => q !== p).map(publicPlayer), limits: { chatMax: LIMITS.chatMax, worldRadius: LIMITS.worldRadius }, octagon: OCTAGON, arcade: ARCADE });
    for (const m of club.snapshot(p.zone)) conn.send(m);
    for (const m of arcade.current(p.zone)) conn.send(m);
    broadcast(p.zone, { t: 'join', p: publicPlayer(p) }, p.pid);
    log('join', { pid: p.pid, zone: p.zone });
  }

  function onMessage(conn, text) {
    let m;
    try { m = JSON.parse(text); } catch { return conn.close(1007, 'bad json'); }
    if (!m || typeof m.t !== 'string') return;
    const p = conn.player;
    if (!p) {
      if (m.t !== 'hello') return conn.close(4002, 'hello first');
      clearTimeout(conn.helloTimer);
      const body = verifyTicket(m.ticket, secret);
      if (!body) return conn.close(4003, 'bad ticket');
      return admit(conn, body);
    }
    p.lastActive = Date.now();
    switch (m.t) {
      case 'move': return onMove(p, m);
      case 'chat': {
        const msg = clean(m.text, LIMITS.chatMax);
        if (!msg) return;
        if (!p.chat.take()) return p.conn.send({ t: 'error', code: 'slow_down', message: 'Slow down a little.' });
        return broadcast(p.zone, { t: 'chat', id: p.pid, name: p.name, text: msg });
      }
      case 'emote': {
        if (typeof m.key !== 'string' || !p.emotes.has(m.key)) return p.conn.send({ t: 'error', code: 'emote_locked', message: "You don't own that emote yet." });
        if (!p.emote.take()) return;
        return broadcast(p.zone, { t: 'emote', id: p.pid, key: m.key });
      }
      case 'interact': return onInteract(p, m);
      case 'look': {
        const body = verifyTicket(m.ticket, secret);
        if (!body || body.uid !== p.uid || usedNonces.has(body.nonce)) return p.conn.send({ t: 'error', code: 'bad_ticket' });
        usedNonces.set(body.nonce, body.exp);
        p.look = body.look || {}; p.name = clean(body.name, 20) || p.name; p.emotes = new Set(body.emotes || []); p.fight = body.fight || p.fight;
        p.games = body.games || p.games; if (Array.isArray(body.games_open)) p.gamesOpen = body.games_open;
        return broadcast(p.zone, { t: 'look', id: p.pid, name: p.name, look: p.look });
      }
      case 'report': {
        const target = players.get(m.id);
        if (target) log('report', { by: p.pid, about: target.pid, reason: clean(m.reason, 200) });
        return p.conn.send({ t: 'reported', id: m.id });
      }
      case 'kick': {
        if (p.role !== 'admin') return;
        const target = players.get(m.id);
        if (target) { log('kick', { by: p.pid, target: target.pid }); target.conn.close(4007, 'removed by a moderator'); }
        return;
      }
      case 'ping': return p.conn.send({ t: 'pong', at: m.at });
      case 'fight_challenge': return club.challenge(p, typeof m.to === 'string' ? m.to : '', !!m.ranked, String(m.style || ''));
      case 'fight_accept': return club.accept(p, String(m.from || ''), String(m.style || ''));
      case 'fight_cheer': return club.cheer(p, String(m.for || ''));
      case 'fight_decline': return club.decline(p, String(m.from || ''));
      case 'fight_act': return typeof m.move === 'string' && club.act(p, m.move);
      case 'fight_forfeit': return club.forfeit(p);
      default: if (m.t.startsWith('arcade_')) return arcade.handle(p, m); return;
    }
  }

  function onMove(p, m) {
    const now = Date.now();
    if (now - p.moveWindow.at > 1000) p.moveWindow = { at: now, n: 0 };
    if (++p.moveWindow.n > LIMITS.moveMaxPerSec) return;
    const x = num(m.x), z = num(m.z), ry = num(m.ry);
    if (x === null || z === null) return;
    const dt = Math.max(0.05, (now - p.lastMoveAt) / 1000);
    const dist = Math.hypot(x - p.x, z - p.z);
    const r = Math.hypot(x, z);
    if (dist > LIMITS.maxSpeed * dt + 0.5 || r > LIMITS.worldRadius) {
      p.conn.send({ t: 'correct', x: round(p.x), z: round(p.z) });
      return;
    }
    if (p.zone === OCTAGON.zone) {
      if (p.fightId) {                                   // fighters stay inside the cage
        const c = club.move(p, x, z);
        if (c) { p.x = c.x; p.z = c.z; p.lastMoveAt = now; p.dirty = true; p.conn.send({ t: 'correct', x: round(c.x), z: round(c.z) }); return; }
      } else if (Math.hypot(x - OCTAGON.x, z - OCTAGON.z) < OCTAGON.r + 0.6) {   // spectators stay outside
        const d = Math.hypot(x - OCTAGON.x, z - OCTAGON.z) || 1, k = (OCTAGON.r + 0.7) / d;
        p.x = OCTAGON.x + (x - OCTAGON.x) * k; p.z = OCTAGON.z + (z - OCTAGON.z) * k; p.lastMoveAt = now; p.dirty = true;
        p.conn.send({ t: 'correct', x: round(p.x), z: round(p.z) }); return;
      }
    }
    p.x = x; p.z = z; p.lastMoveAt = now;
    if (ry !== null) p.ry = ry;
    p.anim = ANIMS.has(m.anim) ? m.anim : 'idle';
    p.dirty = true;
  }

  function onInteract(p, m) {
    if (!INTERACTIONS.has(m.kind)) return;
    const target = players.get(m.to);
    if (!target || target.zone !== p.zone || target === p) return p.conn.send({ t: 'error', code: 'not_here', message: "That player isn't here." });
    if (Math.hypot(target.x - p.x, target.z - p.z) > LIMITS.interactRange && m.kind !== 'follow') {
      return p.conn.send({ t: 'error', code: 'too_far', message: 'Walk closer first.' });
    }
    if (!p.emote.take()) return;
    if (m.kind === 'highfive') {
      const now = Date.now();
      const back = pendingHighfives.get(`${target.pid}>${p.pid}`);
      if (back && now - back < LIMITS.highfiveWindowMs) {
        pendingHighfives.delete(`${target.pid}>${p.pid}`);
        return broadcast(p.zone, { t: 'highfive', a: target.pid, b: p.pid });
      }
      pendingHighfives.set(`${p.pid}>${target.pid}`, now);
      return target.conn.send({ t: 'interact', from: p.pid, name: p.name, kind: 'highfive' });
    }
    if (m.kind === 'wave') return broadcast(p.zone, { t: 'emote', id: p.pid, key: 'emote-wave', to: target.pid });
    if (m.kind === 'follow') return target.conn.send({ t: 'interact', from: p.pid, name: p.name, kind: 'follow' });
  }

  function onClose(conn) {
    clearTimeout(conn.helloTimer);
    const p = conn.player;
    if (!p || players.get(p.pid) !== p) return;
    club.leave(p);
    arcade.leave(p);
    players.delete(p.pid);
    if (byUid.get(p.uid) === p.pid) byUid.delete(p.uid);
    broadcast(p.zone, { t: 'leave', id: p.pid });
    log('leave', { pid: p.pid });
  }

  const tick = setInterval(() => {
    const now = Date.now();
    const byZone = new Map();
    for (const p of players.values()) {
      if (now - p.lastActive > LIMITS.idleKickMs) { p.conn.close(4008, 'idle'); continue; }
      if (!p.dirty) continue;
      p.dirty = false;
      if (!byZone.has(p.zone)) byZone.set(p.zone, []);
      byZone.get(p.zone).push([p.pid, round(p.x), round(p.z), round(p.ry), p.anim]);
    }
    for (const [zone, ps] of byZone) broadcast(zone, { t: 'state', ps });
    for (const zone of new Set([...players.values()].map((q) => q.zone))) {
      for (const m of club.snapshot(zone)) broadcast(zone, m);
      for (const m of arcade.snapshot(zone)) broadcast(zone, m);
    }
    for (const [k, at] of pendingHighfives) if (now - at > LIMITS.highfiveWindowMs) pendingHighfives.delete(k);
  }, LIMITS.tickMs);
  tick.unref();
  const fightTick = setInterval(() => { club.tick(); arcade.tick(); }, 50);   // hit timing, clocks, bots at 20 Hz
  fightTick.unref();

  server.on('close', () => { clearInterval(tick); clearInterval(fightTick); });
  server.club = club;
  server.arcade = arcade;
  server.players = players;
  return server;
}

function defaultLog(event, data) {
  process.stdout.write(JSON.stringify({ at: new Date().toISOString(), event, ...data }) + '\n');
}

// ---------- CLI ----------
if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const zones = JSON.parse(process.env.DOGEWORLD_ZONES || '{"genesis-plaza":{"name":"Genesis Plaza","spawn":[0,0,18],"max_players":60},"business-district":{"name":"Business District","spawn":[0,0,10],"max_players":60},"marketplace":{"name":"Marketplace","spawn":[0,0,10],"max_players":60},"doge-city":{"name":"Doge City","spawn":[0,0,14],"max_players":80}}');
  const server = createWorldServer({
    secret: process.env.DOGEWORLD_TICKET_SECRET,
    zones,
    allowedOrigins: (process.env.DOGEWORLD_ALLOWED_ORIGINS || 'https://dogecoin.store').split(',').map((s) => s.trim()).filter(Boolean),
    allowNoOrigin: process.env.DOGEWORLD_ALLOW_NO_ORIGIN === '1',
    storeUrl: process.env.DOGEWORLD_STORE_URL || 'http://127.0.0.1:5080',
  });
  const port = Number(process.env.DOGEWORLD_PORT || 5081);
  server.listen(port, process.env.DOGEWORLD_HOST || '127.0.0.1', () => defaultLog('listening', { port }));
  for (const sig of ['SIGINT', 'SIGTERM']) process.on(sig, () => { for (const p of server.players.values()) p.conn.close(1001, 'server restarting'); server.close(() => process.exit(0)); setTimeout(() => process.exit(0), 2000).unref(); });
}
