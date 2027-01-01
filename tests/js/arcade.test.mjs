// DogeWorld Arcade: invitations, entries via the store, DogeAI seats, poker lobbies, closed games, spectators.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Arcade } from '../../dogeworld/realtime/arcade.mjs';
import { legal, initial, sq } from '../../dogeworld/realtime/games/chess.mjs';

function rig({ store = async () => ({ ok: true }), open = null } = {}) {
  let clock = 1_000_000;
  const sent = [], calls = [], players = new Map();
  let seed = 7; const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const arcade = new Arcade({ secret: 's'.repeat(20), players, now: () => clock, rand,
    rules: { chess: { botDelayMs: 10 }, poker: { botMs: [5, 10], betweenHandsMs: 20, actMs: 500 } },
    storeCall: async (path, body) => { calls.push([path, body]); return store(path, body); },
    send: (p, m) => sent.push([p.pid, m]), broadcast: () => {} });
  const add = (pid, uid) => { const p = { pid, uid, name: pid, zone: 'genesis-plaza', gamesOpen: open || [
    { key: 'chess', ranked: true }, { key: 'blocks', ranked: true }, { key: 'poker', ranked: true }] }; players.set(pid, p); return p; };
  const step = (ms) => { for (let i = 0; i < ms / 50; i++) { clock += 50; arcade.tick(); } };
  const flush = () => new Promise((r) => setImmediate(r));
  const of = (pid, t) => sent.filter(([to, m]) => to === pid && m.t === t).map(([, m]) => m);
  return { arcade, sent, calls, add, step, flush, of, players };
}

test('ranked chess: invite, accept, store spends entries, result reported by seat', async () => {
  const r = rig();
  const a = r.add('pa', 1), b = r.add('pb', 2);
  r.arcade.handle(a, { t: 'arcade_play', game: 'chess', vs: 'pb', ranked: true });
  const inv = r.of('pb', 'arcade_invite')[0];
  assert.equal(inv.game, 'chess');
  await r.arcade.handle(b, { t: 'arcade_accept', invite: inv.invite });
  assert.deepEqual(r.calls[0][1].uids, [1, 2]);
  assert.equal(r.calls[0][1].ranked, true);
  const st = r.of('pa', 'arcade_state').at(-1).data;
  assert.equal(st.you, 0);
  assert.equal(st.moves.length, 20);
  r.arcade.handle(a, { t: 'arcade_act', data: { from: 'e2', to: 'e4' } });
  assert.equal(r.of('pb', 'arcade_state').at(-1).data.moves.length, 20);
  r.arcade.handle(b, { t: 'arcade_act', data: { resign: true } });
  await r.flush();
  const res = r.calls.find(([p]) => p.endsWith('/result'))[1];
  assert.deepEqual(res.places, { 0: 1, 1: 2 });
  assert.equal(res.method, 'resign');
  assert.equal(a.matchId, null);
});

test('ranked match does not start without entries; nothing is held', async () => {
  const r = rig({ store: async () => ({ ok: false, code: 'no_credits' }) });
  const a = r.add('pa', 1), b = r.add('pb', 2);
  r.arcade.handle(a, { t: 'arcade_play', game: 'blocks', vs: 'pb', ranked: true });
  await r.arcade.handle(b, { t: 'arcade_accept', invite: r.of('pb', 'arcade_invite')[0].invite });
  assert.equal(r.of('pa', 'arcade_start').length, 0);
  assert.ok(r.of('pa', 'error').some((m) => m.code === 'no_credits'));
  assert.equal(a.matchId, null); assert.equal(b.matchId, null);
});

test('games closed in Admin cannot be played, and DogeAI games are never ranked', async () => {
  const r = rig({ open: [{ key: 'chess', ranked: false }] });
  const a = r.add('pa', 1);
  r.arcade.handle(a, { t: 'arcade_play', game: 'poker', vs: 'dogeai' });
  assert.equal(r.of('pa', 'error').at(-1).code, 'closed');
  r.arcade.handle(a, { t: 'arcade_play', game: 'chess', vs: 'pb', ranked: true });
  assert.equal(r.of('pa', 'error').at(-1).code, 'closed');
  await r.arcade.handle(a, { t: 'arcade_play', game: 'chess', vs: 'dogeai', ranked: true });
  assert.equal(r.of('pa', 'error').at(-1).code, 'closed');
  await r.arcade.handle(a, { t: 'arcade_play', game: 'chess', vs: 'dogeai' });
  assert.equal(r.calls.at(-1)[1].ranked, false);
  assert.deepEqual(r.calls.at(-1)[1].uids, [1, null]);
});

test('DogeAI answers chess moves with legal moves', async () => {
  const r = rig();
  const a = r.add('pa', 1);
  await r.arcade.handle(a, { t: 'arcade_play', game: 'chess', vs: 'dogeai' });
  r.arcade.handle(a, { t: 'arcade_act', data: { from: 'd2', to: 'd4' } });
  r.step(200);
  const st = r.of('pa', 'arcade_state').at(-1).data;
  assert.equal(st.turn, 0);
  assert.equal(st.log.length, 2);
  assert.ok(st.moves.length > 0);
});

test('solo Doge Blocks keeps the server-side score and ends on top-out', async () => {
  const r = rig();
  const a = r.add('pa', 1);
  await r.arcade.handle(a, { t: 'arcade_play', game: 'blocks', vs: 'solo' });
  r.arcade.handle(a, { t: 'arcade_act', data: { ev: 'lines', n: 4 } });
  r.step(300);
  r.arcade.handle(a, { t: 'arcade_act', data: { ev: 'lines', n: 9 } });      // impossible: ignored
  r.arcade.handle(a, { t: 'arcade_act', data: { ev: 'topout' } });
  await r.flush();
  const res = r.calls.find(([p]) => p.endsWith('/result'))[1];
  assert.deepEqual(res.scores, { 0: 800 });
  assert.equal(res.method, 'score');
});

test('poker table: host opens, a player joins, DogeAI fills a seat, chips are table-only', async () => {
  const r = rig();
  const a = r.add('pa', 1), b = r.add('pb', 2);
  r.arcade.handle(a, { t: 'arcade_table_open', game: 'poker' });
  const lobby = r.arcade.current('genesis-plaza')[0].lobby[0];
  r.arcade.handle(b, { t: 'arcade_table_join', table: lobby.id });
  r.arcade.handle(a, { t: 'arcade_table_bot' });
  assert.deepEqual(r.arcade.current('genesis-plaza')[0].lobby[0].names, ['pa', 'pb', 'DogeAI']);
  await r.arcade.handle(a, { t: 'arcade_table_start' });
  assert.deepEqual(r.calls[0][1].uids, [1, 2, null]);
  const v = r.of('pb', 'arcade_state').at(-1).data;
  assert.equal(v.seats.length, 3);
  assert.ok(v.seats[1].cards.every((c) => c !== '??'));                       // my cards
  assert.ok(v.seats[0].cards.every((c) => c === '??'));                       // never someone else's
  // both humans walk away: the table plays out and reports places for all three seats
  r.arcade.leave(a); r.arcade.leave(b);
  r.step(2000);
  await r.flush();
  const res = r.calls.find(([p]) => p.endsWith('/result'));
  assert.ok(res, 'result reported');
  assert.deepEqual(Object.values(res[1].places).sort(), [1, 2, 3]);
  assert.equal(res[1].places[2], 1);
});

test('ranked tables are players only', async () => {
  const r = rig();
  const a = r.add('pa', 1);
  r.arcade.handle(a, { t: 'arcade_table_open', game: 'poker', ranked: true });
  r.arcade.handle(a, { t: 'arcade_table_bot' });
  assert.equal(r.of('pa', 'error').at(-1).code, 'bad_request');
  r.arcade.handle(a, { t: 'arcade_table_start' });
  assert.equal(r.calls.length, 0);
});

test('chess rules sanity: 20 opening moves, squares named', () => {
  assert.equal(legal(initial()).length, 20);
  assert.equal(sq(0), 'a1'); assert.equal(sq(63), 'h8');
});

test('cards are dealt from secure random numbers, never Math.random', async () => {
  const was = Math.random;
  Math.random = () => { throw new Error('guessable'); };
  try {
    const { secureRandom } = await import('../../dogeworld/realtime/arcade.mjs');
    const arcade = new Arcade({ secret: 's'.repeat(20), players: new Map(), send() {}, broadcast() {} });
    assert.equal(arcade.rand, secureRandom);
    for (let i = 0; i < 1000; i++) { const x = secureRandom(); assert.ok(x >= 0 && x < 1); }
  } finally { Math.random = was; }
});
