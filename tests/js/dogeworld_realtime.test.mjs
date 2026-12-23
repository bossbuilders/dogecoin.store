// Live DogeWorld server tests: real WebSocket clients against a real server on a random port.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { createWorldServer, signTicket, verifyTicket } from '../../dogeworld/realtime/server.mjs';

const SECRET = 'test-dogeworld-ticket-secret';
const ZONES = { 'genesis-plaza': { name: 'Genesis Plaza', spawn: [0, 0, 18], max_players: 3 } };
let server, url, seq = 0;

before(async () => {
  server = createWorldServer({ secret: SECRET, zones: ZONES, allowNoOrigin: true, log: () => {} });
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  url = `ws://127.0.0.1:${server.address().port}/dogeworld/ws`;
});
after(() => { for (const p of server.players.values()) p.conn.close(); server.close(); });

const now = () => Math.floor(Date.now() / 1000);
function ticket(uid, extra = {}) {
  return signTicket({ v: 1, uid, pid: `p${uid}`, name: `Doge ${uid}`, look: { character: { key: 'shiba-classic', spec: {} } },
    emotes: ['emote-wave', 'emote-highfive'], zone: 'genesis-plaza', role: 'customer', exp: now() + 60, nonce: `n${uid}-${++seq}`, ...extra }, SECRET);
}

function client(t) {
  const ws = new WebSocket(url);
  const inbox = [];
  const waiters = [];
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    const i = waiters.findIndex((w) => w.pred(m));
    if (i >= 0) waiters.splice(i, 1)[0].resolve(m); else inbox.push(m);
  };
  const closed = new Promise((r) => { ws.onclose = (e) => r(e); });
  const opened = new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
  const next = (pred, ms = 2000) => {
    const i = inbox.findIndex(pred);
    if (i >= 0) return Promise.resolve(inbox.splice(i, 1)[0]);
    return new Promise((resolve, reject) => {
      const w = { pred, resolve };
      waiters.push(w);
      setTimeout(() => { const k = waiters.indexOf(w); if (k >= 0) { waiters.splice(k, 1); reject(new Error('timeout')); } }, ms);
    });
  };
  const send = (o) => ws.send(JSON.stringify(o));
  const hello = async () => { await opened; send({ t: 'hello', ticket: t }); return next((m) => m.t === 'welcome'); };
  return { ws, send, next, hello, closed, opened, close: () => ws.close() };
}

test('ticket signature, expiry and tampering', () => {
  const t = ticket(1);
  assert.equal(verifyTicket(t, SECRET).uid, 1);
  assert.equal(verifyTicket(t, 'wrong-secret-wrong-secret'), null);
  assert.equal(verifyTicket(ticket(1, { exp: now() - 1 }), SECRET), null);
  const [a, b] = t.split('.');
  const forged = Buffer.from(JSON.stringify({ ...JSON.parse(Buffer.from(a, 'base64url')), role: 'admin' })).toString('base64url');
  assert.equal(verifyTicket(`${forged}.${b}`, SECRET), null);
});

test('bad ticket is refused and a ticket works only once', async () => {
  const bad = client('nope.nope');
  await bad.opened; bad.send({ t: 'hello', ticket: 'nope.nope' });
  assert.equal((await bad.closed).code, 4003);
  const t = ticket(2);
  const a = client(t); await a.hello();
  const replay = client(t); await replay.opened; replay.send({ t: 'hello', ticket: t });
  assert.equal((await replay.closed).code, 4003);
  a.close();
});

test('players see each other join, move, chat and leave', async () => {
  const a = client(ticket(10)); await a.hello();
  const b = client(ticket(11)); const wb = await b.hello();
  assert.ok(wb.players.some((p) => p.id === 'p10'));
  assert.equal((await a.next((m) => m.t === 'join')).p.id, 'p11');
  const you = wb.you;
  b.send({ t: 'move', x: you.x + 0.3, z: you.z, ry: 1, anim: 'walk' });
  const st = await a.next((m) => m.t === 'state' && m.ps.some((r) => r[0] === 'p11'));
  assert.equal(st.ps.find((r) => r[0] === 'p11')[4], 'walk');
  b.send({ t: 'chat', text: '  much wow\u0000‮  ' });
  const c = await a.next((m) => m.t === 'chat');
  assert.equal(c.text, 'much wow'); assert.equal(c.id, 'p11');
  b.close();
  assert.equal((await a.next((m) => m.t === 'leave')).id, 'p11');
  a.close();
});

test('teleporting and leaving the world are corrected', async () => {
  const a = client(ticket(20)); const w = await a.hello();
  a.send({ t: 'move', x: w.you.x + 50, z: w.you.z });
  const c = await a.next((m) => m.t === 'correct');
  assert.equal(c.x, w.you.x);
  a.close();
});

test('chat is rate limited and length capped', async () => {
  const a = client(ticket(30)); await a.hello();
  for (let i = 0; i < 6; i++) a.send({ t: 'chat', text: 'x'.repeat(500) });
  const first = await a.next((m) => m.t === 'chat');
  assert.equal(first.text.length, 140);
  assert.equal((await a.next((m) => m.t === 'error')).code, 'slow_down');
  a.close();
});

test('emotes must be owned (ownership comes from the store ticket)', async () => {
  const a = client(ticket(40)); await a.hello();
  a.send({ t: 'emote', key: 'emote-moon' });
  assert.equal((await a.next((m) => m.t === 'error')).code, 'emote_locked');
  a.send({ t: 'emote', key: 'emote-wave' });
  assert.equal((await a.next((m) => m.t === 'emote')).key, 'emote-wave');
  a.close();
});

test('high five needs both players, close together', async () => {
  const a = client(ticket(50)); const wa = await a.hello();
  const b = client(ticket(51)); const wb = await b.hello();
  // walk b next to a in small legal steps
  let x = wb.you.x, z = wb.you.z;
  for (let i = 0; i < 40 && Math.hypot(x - wa.you.x, z - wa.you.z) > 1; i++) {
    const dx = wa.you.x - x, dz = wa.you.z - z, d = Math.hypot(dx, dz), s = Math.min(0.4, d);
    x += (dx / d) * s; z += (dz / d) * s;
    b.send({ t: 'move', x, z }); await new Promise((r) => setTimeout(r, 60));
  }
  a.send({ t: 'interact', to: 'p51', kind: 'highfive' });
  const req = await b.next((m) => m.t === 'interact');
  assert.equal(req.kind, 'highfive'); assert.equal(req.from, 'p50');
  b.send({ t: 'interact', to: 'p50', kind: 'highfive' });
  const hf = await a.next((m) => m.t === 'highfive');
  assert.deepEqual([hf.a, hf.b], ['p50', 'p51']);
  a.close(); b.close();
});

test('one live session per account; zone capacity enforced', async () => {
  const a1 = client(ticket(60)); await a1.hello();
  const a2 = client(ticket(60)); await a2.hello();
  assert.equal((await a1.closed).code, 4006);
  const x = client(ticket(61)); await x.hello();
  const y = client(ticket(62)); await y.hello();
  const z = client(ticket(63)); await z.opened; z.send({ t: 'hello', ticket: ticket(63) });
  assert.equal((await z.closed).code, 4005);
  a2.close(); x.close(); y.close();
});

test('only admins can remove players; look refresh requires the same account', async () => {
  const u = client(ticket(70)); await u.hello();
  const v = client(ticket(71)); await v.hello();
  v.send({ t: 'kick', id: 'p70' });
  v.send({ t: 'look', ticket: ticket(70) });
  assert.equal((await v.next((m) => m.t === 'error')).code, 'bad_ticket');
  v.send({ t: 'look', ticket: ticket(71, { name: 'Gold Doge' }) });
  assert.equal((await u.next((m) => m.t === 'look')).name, 'Gold Doge');
  v.close();
  const mod = client(ticket(72, { role: 'admin' })); await mod.hello();
  mod.send({ t: 'kick', id: 'p70' });
  assert.equal((await u.closed).code, 4007);
  mod.close();
});

test('founded cities are their own zones; odd zone names are refused', async () => {
  const a = client(ticket(71, { zone: 'city-shibe-town' }));
  const w = await a.hello();
  assert.equal(w.t, 'welcome');
  const b = client(ticket(72, { zone: 'city-Bad_Name' }));
  await b.opened; b.send({ t: 'hello', ticket: ticket(72, { zone: 'city-Bad_Name' }) });
  assert.equal((await b.closed).code, 4004);
  a.close();
});
