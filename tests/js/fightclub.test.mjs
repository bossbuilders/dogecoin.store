// Doge Fight Club engine: deterministic unit tests (fake clock) + one live WebSocket spar.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { FightClub, MOVES, OCTAGON } from '../../dogeworld/realtime/fight.mjs';
import { createWorldServer, signTicket } from '../../dogeworld/realtime/server.mjs';

function rig({ store = async () => ({ ok: true }), rules = {} } = {}) {
  let clock = 1_000_000;
  const sent = [], cast = [], calls = [];
  const players = new Map();
  const club = new FightClub({ secret: 's'.repeat(20), players, now: () => clock, rules: { introMs: 100, roundMs: 5000, breakMs: 100, ...rules },
    storeCall: async (path, body) => { calls.push([path, body]); return store(path, body); },
    send: (p, m) => sent.push([p.pid, m]), broadcast: (_z, m) => cast.push(m) });
  const add = (pid, uid, x = 0, z = 30) => { const p = { pid, uid, name: pid, zone: OCTAGON.zone, x, z }; players.set(pid, p); return p; };
  const step = (ms) => { for (let i = 0; i < ms / 50; i++) { clock += 50; club.tick(); } };
  return { club, sent, cast, calls, add, step, players, now: () => clock };
}

test('ranked fight needs the store to confirm both Fight Pass fights', async () => {
  const r = rig({ store: async () => ({ ok: false, code: 'no_credits' }) });
  const a = r.add('pa', 1), b = r.add('pb', 2);
  r.club.challenge(a, 'pb', true);
  assert.equal(r.sent.find(([to, m]) => to === 'pb' && m.t === 'fight_invite').at(1).ranked, true);
  await r.club.accept(b, 'pa');
  assert.equal(r.calls[0][0], '/dogeworld/internal/fight/start');
  assert.deepEqual([r.calls[0][1].a_uid, r.calls[0][1].b_uid, r.calls[0][1].ranked], [1, 2, true]);
  assert.ok(r.sent.filter(([, m]) => m.code === 'no_credits').length === 2);
  assert.equal(r.cast.filter((m) => m.t === 'fight_start').length, 0);
  assert.equal(a.fightId, null); assert.equal(b.fightId, null);
});

test('challenges expire and only the invited player can accept', async () => {
  const r = rig();
  const a = r.add('pa', 1), b = r.add('pb', 2), c = r.add('pc', 3);
  r.club.challenge(a, 'pb', false);
  await r.club.accept(c, 'pa');                         // not invited
  assert.equal(r.cast.filter((m) => m.t === 'fight_start').length, 0);
  r.step(21000);
  await r.club.accept(b, 'pa');                         // too late
  assert.ok(r.sent.some(([to, m]) => to === 'pb' && m.code === 'expired'));
});

async function startFight(r, ranked = false) {
  const a = r.add('pa', 1), b = r.add('pb', 2);
  r.club.challenge(a, 'pb', ranked);
  const f = await r.club.accept(b, 'pa');
  r.step(150);                                          // past the intro: round 1 live
  return { a, b, f };
}

function closeIn(f, a, b) {                             // put them toe to toe
  a.x = OCTAGON.x - 0.7; a.z = OCTAGON.z; b.x = OCTAGON.x + 0.7; b.z = OCTAGON.z;
}

test('fighters start in opposite corners inside the cage', async () => {
  const r = rig();
  const { a, b, f } = await startFight(r);
  const s = r.cast.find((m) => m.t === 'fight_start');
  assert.ok(s && s.a.id === 'pa' && s.b.id === 'pb');
  for (const p of [a, b]) assert.ok(Math.hypot(p.x - OCTAGON.x, p.z - OCTAGON.z) < OCTAGON.r);
  assert.equal(f.phase, 'live');
});

test('a jab lands after its wind-up, in range only, and costs stamina', async () => {
  const r = rig();
  const { a, b, f } = await startFight(r);
  r.club.act(a, 'jab');                                 // out of range (5 m apart)
  r.step(MOVES.jab.wind + MOVES.jab.rec + 50);
  assert.equal(r.cast.filter((m) => m.t === 'fight_hit').at(-1).result, 'miss');
  closeIn(f, a, b);
  const st = f.f[0].st;
  r.club.act(a, 'jab');
  assert.ok(f.f[0].st < st);
  r.step(MOVES.jab.wind - 50);
  assert.equal(f.f[1].hp, 100);                         // not yet
  r.step(100);
  assert.equal(f.f[1].hp, 100 - MOVES.jab.dmg);
});

test('blocking cuts damage, takedowns go through blocks, dodges avoid everything', async () => {
  const r = rig();
  const { a, b, f } = await startFight(r);
  closeIn(f, a, b);
  r.club.act(b, 'block_on');
  r.club.act(a, 'cross'); r.step(MOVES.cross.wind + MOVES.cross.rec + 50);
  assert.equal(r.cast.filter((m) => m.t === 'fight_hit').at(-1).result, 'blocked');
  assert.equal(f.f[1].hp, 100 - Math.ceil(MOVES.cross.dmg * 0.2));
  const hp = f.f[1].hp;
  r.club.act(a, 'takedown'); r.step(MOVES.takedown.wind + MOVES.takedown.rec + 50);
  assert.equal(f.f[1].hp, hp - MOVES.takedown.dmg);
  r.club.act(b, 'block_off'); r.step(1000);
  r.club.act(a, 'kick'); r.step(100); r.club.act(b, 'dodge'); r.step(MOVES.kick.wind + 100);
  assert.equal(r.cast.filter((m) => m.t === 'fight_hit').at(-1).result, 'dodged');
});

test('no stamina, no strikes; spam is limited by recovery time', async () => {
  const r = rig();
  const { a, b, f } = await startFight(r);
  closeIn(f, a, b);
  f.f[0].st = 3;
  r.club.act(a, 'jab'); r.step(400);
  assert.equal(f.f[1].hp, 100);
  f.f[0].st = 100;
  for (let i = 0; i < 20; i++) r.club.act(a, 'jab');  // 20 requests at once = one jab
  r.step(400);
  assert.equal(f.f[1].hp, 100 - MOVES.jab.dmg);
});

test('knockout ends the fight and reports the winner to the store', async () => {
  const r = rig();
  const { a, b, f } = await startFight(r, true);
  closeIn(f, a, b);
  f.f[1].hp = 4;
  r.club.act(a, 'jab'); r.step(300);
  await new Promise((res) => setImmediate(res));
  const end = r.cast.find((m) => m.t === 'fight_end');
  assert.deepEqual([end.winner, end.method, end.ranked], ['pa', 'ko', true]);
  const result = r.calls.find(([p]) => p.endsWith('/result'))[1];
  assert.deepEqual([result.winner_uid, result.method], [1, 'ko']);
  assert.equal(a.fightId, null); assert.equal(b.fightId, null);
});

test('decision on points after the last round; walking out is a forfeit', async () => {
  const r = rig({ rules: { rounds: 1, roundMs: 1000 } });
  const { a, b, f } = await startFight(r);
  closeIn(f, a, b);
  r.club.act(b, 'cross'); r.step(1200);
  assert.deepEqual([r.cast.find((m) => m.t === 'fight_end').winner, r.cast.find((m) => m.t === 'fight_end').method], ['pb', 'points']);
  const r2 = rig();
  const s2 = await startFight(r2, true);
  r2.club.leave(s2.b);
  await new Promise((res) => setImmediate(res));
  assert.deepEqual([r2.cast.find((m) => m.t === 'fight_end').winner, r2.cast.find((m) => m.t === 'fight_end').method], ['pa', 'forfeit']);
});

test('leaving before the bell is no contest (fights given back)', async () => {
  const r = rig({ rules: { introMs: 3000 } });
  const a = r.add('pa', 1), b = r.add('pb', 2);
  r.club.challenge(a, 'pb', true); await r.club.accept(b, 'pa');
  r.club.leave(a);
  await new Promise((res) => setImmediate(res));
  assert.equal(r.calls.find(([p]) => p.endsWith('/result'))[1].method, 'void');
});

test('one fight in the octagon at a time', async () => {
  const r = rig();
  await startFight(r);
  const c = r.add('pc', 3); r.add('pd', 4);
  r.club.challenge(c, 'pd', false);
  assert.ok(r.sent.some(([to, m]) => to === 'pc' && m.code === 'octagon_busy'));
});

test('DogeAI spars and actually fights back', async () => {
  const r = rig({ rules: { roundMs: 15000 } });
  const a = r.add('pa', 1);
  r.club.challenge(a, 'dogeai', false);
  await new Promise((res) => setImmediate(res));
  const f = [...r.club.fights.values()][0];
  assert.ok(f && f.f[1].bot && !f.ranked);
  r.step(150);
  a.x = OCTAGON.x - 2.6; a.z = OCTAGON.z;               // stand still; DogeAI walks over and swings
  r.step(6000);
  const hits = r.cast.filter((m) => m.t === 'fight_hit' && m.by === 'dogeai');
  assert.ok(hits.length >= 2, `DogeAI threw ${hits.length} strikes`);
  assert.ok(f.f[0].hp < 100);
});

test('live: spar DogeAI over WebSocket; spectators are kept out of the cage', async () => {
  const SECRET = 'test-dogeworld-ticket-secret';
  const calls = [];
  const server = createWorldServer({ secret: SECRET, allowNoOrigin: true, log: () => {},
    zones: { 'genesis-plaza': { name: 'Genesis Plaza', spawn: [0, 0, 30], max_players: 10 } },
    storeCall: async (p, b) => { calls.push([p, b]); return { ok: true }; }, fightRules: { introMs: 200, roundMs: 4000, rounds: 1 } });
  await new Promise((res) => server.listen(0, '127.0.0.1', res));
  const url = `ws://127.0.0.1:${server.address().port}/dogeworld/ws`;
  const now = Math.floor(Date.now() / 1000);
  const open = (uid) => new Promise((resolve) => {
    const ws = new WebSocket(url), inbox = [];
    ws.onmessage = (e) => inbox.push(JSON.parse(e.data));
    ws.onopen = () => ws.send(JSON.stringify({ t: 'hello', ticket: signTicket({ v: 1, uid, pid: `p${uid}`, name: `D${uid}`, look: {}, emotes: [], zone: 'genesis-plaza', role: 'customer', exp: now + 60, nonce: `n${uid}${Math.random()}`, fight: { rating: 1000 } }, SECRET) }));
    const wait = async (pred, ms = 3000) => { const t = Date.now(); while (Date.now() - t < ms) { const m = inbox.find(pred); if (m) return m; await new Promise((r) => setTimeout(r, 20)); } throw new Error('timeout'); };
    wait((m) => m.t === 'welcome').then((w) => resolve({ ws, inbox, wait, you: w.you, send: (o) => ws.send(JSON.stringify(o)) }));
  });
  const fighter = await open(1), fan = await open(2);
  assert.equal(fan.you.fight?.rating ?? null, 1000);
  fighter.send({ t: 'fight_challenge', to: 'dogeai' });
  const start = await fan.wait((m) => m.t === 'fight_start');
  assert.equal(start.b.id, 'dogeai');
  await fan.wait((m) => m.t === 'fight_state' && m.f.some((x) => x[0] === 'dogeai'));
  fan.send({ t: 'move', x: fan.you.x, z: fan.you.z + 4 });   // walk toward the cage edge...
  await new Promise((r) => setTimeout(r, 120));
  fan.send({ t: 'move', x: 0.2, z: OCTAGON.z - OCTAGON.r + 1 });  // ...and try to step in (small enough step to be legal speed-wise? corrected anyway)
  const c = await fan.wait((m) => m.t === 'correct');
  assert.ok(Math.hypot(c.x - OCTAGON.x, c.z - OCTAGON.z) >= OCTAGON.r);
  const end = await fighter.wait((m) => m.t === 'fight_end', 8000);
  assert.ok(['points', 'draw', 'ko'].includes(end.method));
  assert.ok(calls.some(([p]) => p.endsWith('/start')) && calls.some(([p]) => p.endsWith('/result')));
  fighter.ws.close(); fan.ws.close(); server.close();
});

test('styles change damage, clean hits in a row build combos, and a full meter unlocks the Moon Kick', async () => {
  const r = rig();
  const a = r.add('pa', 1), b = r.add('pb', 2);
  r.club.challenge(a, 'pb', false, 'boxer');
  const f = await r.club.accept(b, 'pa', 'kicker');
  r.step(150);
  assert.deepEqual(f.f.map((x) => x.style), ['boxer', 'kicker']);
  closeIn(f, a, b);
  const hits = () => r.cast.filter((m) => m.t === 'fight_hit' && m.by === 'pa' && m.result === 'hit');
  for (let i = 0; i < 4; i++) { r.club.act(a, 'jab'); r.step(MOVES.jab.wind + MOVES.jab.rec + 50); f.f[0].st = 100; closeIn(f, a, b); }
  const h = hits();
  assert.equal(h[0].dmg, Math.round(MOVES.jab.dmg * 1.15));          // boxer jab
  assert.equal(h[2].combo, 3);
  assert.ok(h[3].dmg > h[0].dmg);                                    // combo bonus
  assert.ok(f.f[0].special > 0);
  r.club.act(a, 'special'); r.step(50);
  assert.equal(f.f[0].act, null);                                    // meter not full yet
  f.f[0].special = 100; f.f[1].hp = 100;
  r.club.act(a, 'special'); r.step(MOVES.special.wind + 50);
  assert.equal(hits().at(-1).move, 'special');
  assert.equal(f.f[0].special, 0);
});

test('spectators can cheer (cosmetic), fighters cannot', async () => {
  const r = rig();
  const { a, f } = await startFight(r);
  const fan = r.add('pf', 9);
  r.club.cheer(fan, 'pa'); r.club.cheer(fan, 'pa');                   // second one too soon
  r.club.cheer(a, 'pa');                                             // fighters can't cheer
  const c = r.cast.filter((m) => m.t === 'fight_cheer');
  assert.equal(c.length, 1);
  assert.equal(c[0].for, 'pa'); assert.equal(f.cheers, 1);
});
