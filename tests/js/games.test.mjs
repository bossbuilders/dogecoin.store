// Game rules: chess move generation (perft), poker hand ranking and chip conservation, blocks scoring.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { initial, legal, apply } from '../../dogeworld/realtime/games/chess.mjs';
import { PokerGame, eval5 } from '../../dogeworld/realtime/games/poker.mjs';
import { BlocksGame, POINTS } from '../../dogeworld/realtime/games/blocks.mjs';

function fen(f) {
  const [pos, turn, cas, ep] = f.split(' '); const b = Array(64).fill('');
  pos.split('/').forEach((row, ri) => { let fi = 0; for (const c of row) { if (/\d/.test(c)) fi += +c; else b[(7 - ri) * 8 + fi++] = c; } });
  return { b, turn, castle: { K: cas.includes('K'), Q: cas.includes('Q'), k: cas.includes('k'), q: cas.includes('q') },
           ep: ep === '-' ? -1 : (ep.charCodeAt(0) - 97) + (+ep[1] - 1) * 8, half: 0, full: 1 };
}
const perft = (s, d) => (d === 0 ? 1 : legal(s).reduce((n, m) => n + perft(apply(s, m), d - 1), 0));

test('chess perft matches the reference counts (castling, en passant, promotion, pins)', () => {
  assert.equal(perft(initial(), 3), 8902);
  assert.equal(perft(fen('r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq -'), 2), 2039);
  assert.equal(perft(fen('8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - -'), 3), 2812);
  assert.equal(perft(fen('r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq -'), 2), 264);
});

test('poker hands rank in the right order', () => {
  const c = (s) => '23456789TJQKA'.indexOf(s[0]) + 13 * 'shdc'.indexOf(s[1]);
  const h = (...x) => eval5(x.map(c));
  const order = [h('As', 'Ks', 'Qs', 'Js', 'Ts'), h('9h', '9d', '9s', '9c', '2h'), h('9h', '9d', '9s', '2c', '2h'), h('Ah', 'Kh', '3h', '5h', '7h'),
    h('6s', '5d', '4c', '3h', '2s'), h('As', '2d', '3c', '4h', '5s'), h('Ks', 'Kd', 'Kc', '4h', '5s'), h('Ks', 'Kd', '4c', '4h', '5s'),
    h('Ks', 'Kd', '4c', '3h', '5s'), h('As', 'Jd', '4c', '3h', '5s')];
  for (let i = 1; i < order.length; i++) assert.ok(order[i - 1] > order[i], `rank ${i}`);
});

test('poker tables never create or lose chips and always finish with every place given', () => {
  let seed = 3; const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  for (let g = 0; g < 12; g++) {
    const n = 2 + (g % 5); let t = 0, result = null;
    const game = new PokerGame({ seats: Array.from({ length: n }, (_, i) => ({ name: 'b' + i, bot: true })), emit: () => {}, finish: (r) => { result = r; },
      now: () => t, rand, rules: { botMs: [1, 2], betweenHandsMs: 5 } });
    game.start();
    for (let k = 0; k < 400000 && !result; k++) {
      t += 3; game.tick();
      assert.equal(game.p.reduce((a, x) => a + x.chips + x.contrib, 0), n * 1000);
    }
    assert.ok(result);
    assert.deepEqual(Object.values(result.places).sort(), Array.from({ length: n }, (_, i) => i + 1));
  }
});

test('blocks: score is the server\'s, junk goes to the rival', () => {
  let t = 0; const sent = [];
  const game = new BlocksGame({ seats: [{ name: 'a' }, { name: 'b' }], emit: (to, m) => sent.push([to, m]), finish: () => {}, now: () => t });
  game.start(); t += 1000;
  game.act(0, { ev: 'lines', n: 4 });
  assert.equal(game.st[0].score, POINTS[4]);
  assert.ok(sent.some(([to, m]) => to === 1 && m.ev === 'junk' && m.n === 4));
  game.act(0, { ev: 'lines', n: 4 });                         // too soon after the last clear
  assert.equal(game.st[0].lines, 4);
});
