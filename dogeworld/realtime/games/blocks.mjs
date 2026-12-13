// Doge Blocks: falling-block puzzle, solo (high score) or 1v1 (clear lines to send junk rows to your rival).
// Each phone runs its own board for instant controls; the server deals the same pieces to everyone (seeded bag),
// keeps the score itself from the line clears it's told about (capped, rate-limited), passes junk rows between
// players and decides who wins. DogeAI plays a simulated board.

export const W = 10, H = 20;
export const POINTS = [0, 100, 300, 500, 800];
export const JUNK = [0, 0, 1, 2, 4];

export class BlocksGame {
  static key = 'blocks';
  static seats = { min: 1, max: 2 };
  static rules = { minClearGapMs: 180, boardEveryMs: 150, botEveryMs: [2200, 4200], maxMs: 20 * 60 * 1000 };

  constructor({ seats, emit, finish, now = () => Date.now(), rules = {}, rand = Math.random }) {
    this.seats = seats; this.emit = emit; this.finish = finish; this.now = now; this.rand = rand;
    this.rules = { ...BlocksGame.rules, ...rules };
    this.seed = Math.floor(rand() * 2 ** 31);
    this.st = seats.map((s) => ({ name: s.name, bot: !!s.bot, score: 0, lines: 0, out: false, lastClear: 0, lastBoard: 0,
                                  board: '0'.repeat(W * H), height: 0, botAt: 0 }));
    this.startedAt = now(); this.over = null; this.outOrder = [];
  }

  level(st) { return 1 + Math.floor(st.lines / 10); }

  start() {
    for (const st of this.st) if (st.bot) st.botAt = this.now() + this.botGap();
    this.broadcast();
  }

  botGap() { const [a, b] = this.rules.botEveryMs; return a + this.rand() * (b - a); }

  view(seat) {
    return { you: seat, seed: this.seed, versus: this.st.length > 1, over: this.over,
             players: this.st.map((s) => ({ name: s.name, bot: s.bot, score: s.score, lines: s.lines, level: this.level(s), out: s.out, board: s.board })) };
  }

  broadcast() { this.st.forEach((_, i) => this.emit(i, this.view(i))); this.emit('watch', this.view(-1)); }

  act(seat, m) {
    const st = this.st[seat];
    if (this.over || !st || st.out) return;
    const now = this.now();
    if (m.ev === 'lines') {
      const n = Math.floor(Number(m.n));
      if (!(n >= 1 && n <= 4) || now - st.lastClear < this.rules.minClearGapMs) return;
      st.lastClear = now;
      this.clear(seat, n);
    } else if (m.ev === 'board') {
      if (typeof m.cells !== 'string' || m.cells.length !== W * H || !/^[0-8]+$/.test(m.cells) || now - st.lastBoard < this.rules.boardEveryMs) return;
      st.lastBoard = now; st.board = m.cells;
      this.st.forEach((_, i) => i !== seat && this.emit(i, { ev: 'board', seat, cells: m.cells }));
      this.emit('watch', { ev: 'board', seat, cells: m.cells });
    } else if (m.ev === 'topout') {
      this.out(seat);
    }
  }

  clear(seat, n) {
    const st = this.st[seat];
    st.score += POINTS[n] * this.level(st); st.lines += n;
    const junk = JUNK[n];
    if (junk && this.st.length > 1) {
      this.st.forEach((o, i) => {
        if (i === seat || o.out) return;
        if (o.bot) o.height += junk;
        else this.emit(i, { ev: 'junk', n: junk, hole: Math.floor(this.rand() * W) });
      });
    }
    this.emit('all', { ev: 'score', seat, score: st.score, lines: st.lines, level: this.level(st), junk });
  }

  out(seat) {
    const st = this.st[seat];
    if (st.out) return;
    st.out = true; this.outOrder.push(seat);
    this.emit('all', { ev: 'out', seat });
    const alive = this.st.filter((s) => !s.out).length;
    if (this.st.length === 1 || alive <= 1) this.end(this.st.length === 1 ? 'score' : 'topout');
  }

  tick() {
    if (this.over) return;
    const now = this.now();
    if (now - this.startedAt > this.rules.maxMs) {            // very long games end on points
      const order = this.st.map((s, i) => i).sort((a, b) => this.st[b].score - this.st[a].score);
      for (const i of order.reverse()) if (!this.st[i].out) { this.st[i].out = true; this.outOrder.push(i); }
      return this.end('points');
    }
    this.st.forEach((st, seat) => {
      if (!st.bot || st.out || now < st.botAt) return;
      st.botAt = now + this.botGap() * Math.max(0.45, 1 - st.lines / 80);
      st.height += 1 + (this.rand() < 0.5 ? 1 : 0);              // pieces stack up
      const n = st.height >= 4 ? [1, 1, 1, 2, 2, 3, 4][Math.floor(this.rand() * 7)] : 0;
      if (n) { st.height = Math.max(0, st.height - n); this.clear(seat, n); }
      st.board = botBoard(st.height, this.rand);
      this.emit('all', { ev: 'board', seat, cells: st.board });
      if (st.height >= H) this.out(seat);
    });
  }

  leave(seat) { if (!this.over) this.out(seat); }

  end(method) {
    if (this.over) return;
    const n = this.st.length;
    const places = {};
    const order = [...this.outOrder];                  // first out = last place
    for (let i = 0; i < n; i++) if (!order.includes(i)) order.push(i);
    order.forEach((seat, k) => { places[seat] = n - k; });
    if (method === 'points') this.st.map((s, i) => i).sort((a, b) => this.st[b].score - this.st[a].score).forEach((seat, k) => { places[seat] = k + 1; });
    const scores = Object.fromEntries(this.st.map((s, i) => [i, s.score]));
    this.over = { places, method, scores };
    this.broadcast();
    this.finish({ places, method, scores, detail: { lines: this.st.map((s) => s.lines) } });
  }
}

function botBoard(height, rand) {
  let out = '';
  for (let r = 0; r < H; r++) {
    for (let c = 0; c < W; c++) out += r >= H - height && rand() < 0.85 ? String(1 + Math.floor(rand() * 7)) : '0';
  }
  return out;
}
