// Doge Chess: full rules on the server (castling, en passant, promotion, check, mate, stalemate,
// 50-move rule, threefold repetition, insufficient material), clocks, and a DogeAI opponent.
// Players only ever pick from the legal moves the server sends them.

const FILES = 'abcdefgh';
export const sq = (i) => FILES[i & 7] + ((i >> 3) + 1);
export const idx = (s) => (typeof s === 'string' && /^[a-h][1-8]$/.test(s) ? (s.charCodeAt(0) - 97) + (Number(s[1]) - 1) * 8 : -1);
const white = (p) => p && p === p.toUpperCase();
const colorOf = (p) => (!p ? null : white(p) ? 'w' : 'b');
const N = [[1, 2], [2, 1], [-1, 2], [-2, 1], [1, -2], [2, -1], [-1, -2], [-2, -1]];
const K = [[1, 0], [-1, 0], [0, 1], [0, -1], [1, 1], [1, -1], [-1, 1], [-1, -1]];
const ROOK = [[1, 0], [-1, 0], [0, 1], [0, -1]], BISHOP = [[1, 1], [1, -1], [-1, 1], [-1, -1]];

export function initial() {
  const b = Array(64).fill('');
  const back = 'RNBQKBNR';
  for (let f = 0; f < 8; f++) { b[f] = back[f]; b[8 + f] = 'P'; b[48 + f] = 'p'; b[56 + f] = back[f].toLowerCase(); }
  return { b, turn: 'w', castle: { K: true, Q: true, k: true, q: true }, ep: -1, half: 0, full: 1 };
}

const on = (f, r) => f >= 0 && f < 8 && r >= 0 && r < 8;

export function attacked(s, i, by) {
  const f = i & 7, r = i >> 3, b = s.b;
  const pawnDir = by === 'w' ? -1 : 1;                     // a white pawn attacks from one rank below
  for (const df of [-1, 1]) {
    const ff = f + df, rr = r + pawnDir;
    if (on(ff, rr) && b[rr * 8 + ff] === (by === 'w' ? 'P' : 'p')) return true;
  }
  for (const [df, dr] of N) { const ff = f + df, rr = r + dr; if (on(ff, rr) && b[rr * 8 + ff] === (by === 'w' ? 'N' : 'n')) return true; }
  for (const [df, dr] of K) { const ff = f + df, rr = r + dr; if (on(ff, rr) && b[rr * 8 + ff] === (by === 'w' ? 'K' : 'k')) return true; }
  const slide = (dirs, kinds) => {
    for (const [df, dr] of dirs) {
      let ff = f + df, rr = r + dr;
      while (on(ff, rr)) {
        const p = b[rr * 8 + ff];
        if (p) { if (colorOf(p) === by && kinds.includes(p.toUpperCase())) return true; break; }
        ff += df; rr += dr;
      }
    }
    return false;
  };
  return slide(ROOK, 'RQ') || slide(BISHOP, 'BQ');
}

function pseudo(s) {
  const out = [], b = s.b, me = s.turn, them = me === 'w' ? 'b' : 'w';
  for (let i = 0; i < 64; i++) {
    const p = b[i];
    if (!p || colorOf(p) !== me) continue;
    const f = i & 7, r = i >> 3, t = p.toUpperCase();
    const add = (to, extra = {}) => out.push({ f: i, t: to, ...extra });
    if (t === 'P') {
      const dir = me === 'w' ? 1 : -1, start = me === 'w' ? 1 : 6, last = me === 'w' ? 7 : 0;
      const push = (to, extra) => (to >> 3) === last ? 'QRBN'.split('').forEach((q) => add(to, { ...extra, promo: q })) : add(to, extra);
      const one = i + dir * 8;
      if (on(f, r + dir) && !b[one]) {
        push(one, {});
        const two = i + dir * 16;
        if (r === start && !b[two]) add(two, { double: true });
      }
      for (const df of [-1, 1]) {
        if (!on(f + df, r + dir)) continue;
        const to = (r + dir) * 8 + f + df;
        if (b[to] && colorOf(b[to]) === them) push(to, {});
        else if (to === s.ep) add(to, { ep: true });
      }
    } else if (t === 'N' || t === 'K') {
      for (const [df, dr] of t === 'N' ? N : K) {
        if (!on(f + df, r + dr)) continue;
        const to = (r + dr) * 8 + f + df;
        if (!b[to] || colorOf(b[to]) === them) add(to);
      }
      if (t === 'K') {
        const home = me === 'w' ? 4 : 60;
        if (i === home && !attacked(s, i, them)) {
          const [kk, qq, rook] = me === 'w' ? ['K', 'Q', 'R'] : ['k', 'q', 'r'];
          if (s.castle[kk] && !b[i + 1] && !b[i + 2] && b[i + 3] === rook && !attacked(s, i + 1, them) && !attacked(s, i + 2, them)) add(i + 2, { castle: 'k' });
          if (s.castle[qq] && !b[i - 1] && !b[i - 2] && !b[i - 3] && b[i - 4] === rook && !attacked(s, i - 1, them) && !attacked(s, i - 2, them)) add(i - 2, { castle: 'q' });
        }
      }
    } else {
      const dirs = t === 'R' ? ROOK : t === 'B' ? BISHOP : [...ROOK, ...BISHOP];
      for (const [df, dr] of dirs) {
        let ff = f + df, rr = r + dr;
        while (on(ff, rr)) {
          const to = rr * 8 + ff;
          if (b[to]) { if (colorOf(b[to]) === them) add(to); break; }
          add(to); ff += df; rr += dr;
        }
      }
    }
  }
  return out;
}

export function apply(s, m) {
  const b = s.b.slice(), p = b[m.f], me = s.turn;
  const castle = { ...s.castle };
  const capture = !!b[m.t] || !!m.ep;
  b[m.t] = m.promo ? (me === 'w' ? m.promo : m.promo.toLowerCase()) : p; b[m.f] = '';
  if (m.ep) b[m.t + (me === 'w' ? -8 : 8)] = '';
  if (m.castle === 'k') { b[m.t - 1] = b[m.t + 1]; b[m.t + 1] = ''; }
  if (m.castle === 'q') { b[m.t + 1] = b[m.t - 2]; b[m.t - 2] = ''; }
  if (p === 'K') castle.K = castle.Q = false;
  if (p === 'k') castle.k = castle.q = false;
  for (const [corner, key] of [[0, 'Q'], [7, 'K'], [56, 'q'], [63, 'k']]) if (m.f === corner || m.t === corner) castle[key] = false;
  return { b, turn: me === 'w' ? 'b' : 'w', castle, ep: m.double ? (m.f + m.t) / 2 : -1,
           half: p.toUpperCase() === 'P' || capture ? 0 : s.half + 1, full: s.full + (me === 'b' ? 1 : 0) };
}

const kingAt = (s, c) => s.b.indexOf(c === 'w' ? 'K' : 'k');
export const inCheck = (s, c = s.turn) => attacked(s, kingAt(s, c), c === 'w' ? 'b' : 'w');
export function legal(s) { return pseudo(s).filter((m) => !inCheck(apply(s, m), s.turn)); }
export const posKey = (s) => s.b.map((p) => p || '.').join('') + s.turn + Object.entries(s.castle).filter(([, v]) => v).map(([k]) => k).join('') + s.ep;

function insufficient(s) {
  const rest = s.b.filter((p) => p && p.toUpperCase() !== 'K');
  if (!rest.length) return true;
  return rest.length === 1 && 'BN'.includes(rest[0].toUpperCase());
}

export function san(s, m, moves = legal(s)) {
  const p = s.b[m.f].toUpperCase();
  if (m.castle) return m.castle === 'k' ? 'O-O' : 'O-O-O';
  const cap = s.b[m.t] || m.ep;
  let out = '';
  if (p === 'P') out = (cap ? FILES[m.f & 7] + 'x' : '') + sq(m.t) + (m.promo ? '=' + m.promo : '');
  else {
    const twins = moves.filter((o) => o.t === m.t && o.f !== m.f && s.b[o.f].toUpperCase() === p);
    let dis = '';
    if (twins.length) dis = twins.some((o) => (o.f & 7) === (m.f & 7)) ? (twins.some((o) => (o.f >> 3) === (m.f >> 3)) ? sq(m.f) : sq(m.f)[1]) : FILES[m.f & 7];
    out = p + dis + (cap ? 'x' : '') + sq(m.t);
  }
  const n = apply(s, m);
  if (inCheck(n)) out += legal(n).length ? '+' : '#';
  return out;
}

// ---------- DogeAI ----------
const VAL = { P: 100, N: 310, B: 330, R: 500, Q: 900, K: 0 };
const CENTER = [0, 1, 2, 3, 3, 2, 1, 0];
function evaluate(s) {          // from white's point of view
  let v = 0;
  for (let i = 0; i < 64; i++) {
    const p = s.b[i];
    if (!p) continue;
    const t = p.toUpperCase(), sign = white(p) ? 1 : -1, f = i & 7, r = i >> 3;
    let x = VAL[t];
    if (t === 'N' || t === 'B') x += (CENTER[f] + CENTER[r]) * 4;
    if (t === 'P') x += (white(p) ? r : 7 - r) * 6 + CENTER[f] * 3;
    v += sign * x;
  }
  return v;
}

function search(s, depth, alpha, beta, ply = 0) {
  const moves = legal(s);
  if (!moves.length) return inCheck(s) ? -100000 + ply : 0;
  if (depth === 0) return (s.turn === 'w' ? 1 : -1) * evaluate(s);
  moves.sort((a, b) => (s.b[b.t] ? VAL[s.b[b.t].toUpperCase()] : 0) - (s.b[a.t] ? VAL[s.b[a.t].toUpperCase()] : 0));
  for (const m of moves) {
    const v = -search(apply(s, m), depth - 1, -beta, -alpha, ply + 1);
    if (v >= beta) return beta;
    if (v > alpha) alpha = v;
  }
  return alpha;
}

export function botMove(s, { depth = 2, rand = Math.random } = {}) {
  const moves = legal(s);
  let best = null, bestV = -Infinity;
  for (const m of moves) {
    const v = -search(apply(s, m), depth - 1, -Infinity, Infinity, 1) + rand() * 18;   // a little variety
    if (v > bestV) { bestV = v; best = m; }
  }
  return best;
}

// ---------- the game as the live server runs it ----------
export class ChessGame {
  static key = 'chess';
  static seats = { min: 2, max: 2 };
  static rules = { clockMs: 10 * 60 * 1000, botDelayMs: 700 };

  constructor({ seats, emit, finish, now = () => Date.now(), rules = {}, rand = Math.random }) {
    this.seats = seats;                 // [{name, bot}] seat 0 = white
    this.emit = emit; this.finish = finish; this.now = now; this.rand = rand;
    this.rules = { ...ChessGame.rules, ...rules };
    this.s = initial();
    this.clock = [this.rules.clockMs, this.rules.clockMs];
    this.turnAt = now();
    this.history = []; this.reps = new Map([[posKey(this.s), 1]]);
    this.over = null; this.botAt = 0;
    this.moves = legal(this.s);
  }

  get seatToMove() { return this.s.turn === 'w' ? 0 : 1; }
  start() { this.broadcast(); this.planBot(); }

  view(seat) {
    const mine = seat === this.seatToMove && !this.over;
    const left = this.clock.slice();
    if (!this.over) left[this.seatToMove] = Math.max(0, left[this.seatToMove] - (this.now() - this.turnAt));
    return {
      board: this.s.b, turn: this.seatToMove, you: seat, check: inCheck(this.s), clocks: left,
      last: this.history.length ? this.history[this.history.length - 1] : null,
      moves: mine ? this.moves.map((m) => ({ from: sq(m.f), to: sq(m.t), promo: m.promo || undefined })) : [],
      log: this.history.slice(-12).map((h) => h.san),
    };
  }

  broadcast() { for (let i = 0; i < 2; i++) this.emit(i, this.view(i)); this.emit('watch', this.view(-1)); }

  act(seat, m) {
    if (this.over) return;
    if (m.resign) return this.end(seat === 0 ? [2, 1] : [1, 2], 'resign');
    if (seat !== this.seatToMove) return;
    const f = idx(m.from), t = idx(m.to);
    const mv = this.moves.find((x) => x.f === f && x.t === t && (!x.promo || x.promo === (m.promo || 'Q')));
    if (!mv) return this.emit(seat, { error: 'That move isn’t legal.' });
    this.play(mv);
  }

  play(mv) {
    const now = this.now(), seat = this.seatToMove;
    this.clock[seat] -= now - this.turnAt; this.turnAt = now;
    const text = san(this.s, mv, this.moves);
    this.s = apply(this.s, mv);
    this.history.push({ from: sq(mv.f), to: sq(mv.t), san: text });
    const key = posKey(this.s);
    this.reps.set(key, (this.reps.get(key) || 0) + 1);
    this.moves = legal(this.s);
    if (!this.moves.length) return inCheck(this.s) ? this.end(seat === 0 ? [1, 2] : [2, 1], 'checkmate') : this.end([1, 1], 'stalemate');
    if (this.s.half >= 100 || this.reps.get(key) >= 3 || insufficient(this.s)) return this.end([1, 1], 'draw');
    this.broadcast(); this.planBot();
  }

  planBot() { this.botAt = this.seats[this.seatToMove]?.bot ? this.now() + this.rules.botDelayMs : 0; }

  tick() {
    if (this.over) return;
    const seat = this.seatToMove;
    if (this.clock[seat] - (this.now() - this.turnAt) <= 0) return this.end(seat === 0 ? [2, 1] : [1, 2], 'timeout');
    if (this.botAt && this.now() >= this.botAt) { this.botAt = 0; this.play(botMove(this.s, { rand: this.rand })); }
  }

  leave(seat) { if (!this.over) this.end(seat === 0 ? [2, 1] : [1, 2], 'resign'); }

  end(places, method) {
    if (this.over) return;
    this.over = { places, method };
    this.broadcast();
    this.finish({ places: { 0: places[0], 1: places[1] }, method, detail: { moves: this.history.map((h) => h.san).join(' ').slice(0, 3000) } });
  }
}
