// Doge Poker: No-Limit Texas Hold'em sit-and-go for 2–6 seats, played with FREE table chips.
// Chips are handed out fresh at every table, can't be bought, kept, sold or cashed out, and vanish when the table
// ends. Places (last one standing wins) are the only result. The server shuffles, deals, runs every bet and side pot,
// and only ever shows a player their own cards until showdown.

const RANKS = '23456789TJQKA', SUITS = 'shdc';
export const cardText = (c) => RANKS[c % 13] + SUITS[Math.floor(c / 13)];

// ---------- hand evaluation ----------
export function eval5(cs) {
  const r = cs.map((c) => c % 13).sort((a, b) => b - a), s = cs.map((c) => Math.floor(c / 13));
  const flush = s.every((x) => x === s[0]);
  const counts = new Map();
  for (const x of r) counts.set(x, (counts.get(x) || 0) + 1);
  const groups = [...counts.entries()].sort((a, b) => b[1] - a[1] || b[0] - a[0]);
  const uniq = [...new Set(r)];
  let straightHigh = -1;
  if (uniq.length === 5) {
    if (uniq[0] - uniq[4] === 4) straightHigh = uniq[0];
    else if (uniq[0] === 12 && uniq[1] === 3) straightHigh = 3;      // A-2-3-4-5
  }
  const score = (cat, ks) => [...ks, 0, 0, 0, 0, 0].slice(0, 5).reduce((acc, k) => acc * 15 + k, cat);
  if (straightHigh >= 0 && flush) return score(8, [straightHigh]);
  if (groups[0][1] === 4) return score(7, [groups[0][0], groups[1][0]]);
  if (groups[0][1] === 3 && groups[1][1] === 2) return score(6, [groups[0][0], groups[1][0]]);
  if (flush) return score(5, r);
  if (straightHigh >= 0) return score(4, [straightHigh]);
  if (groups[0][1] === 3) return score(3, groups.map((g) => g[0]));
  if (groups[0][1] === 2 && groups[1][1] === 2) return score(2, groups.map((g) => g[0]));
  if (groups[0][1] === 2) return score(1, groups.map((g) => g[0]));
  return score(0, r);
}
const CAT = ['High card', 'Pair', 'Two pair', 'Three of a kind', 'Straight', 'Flush', 'Full house', 'Four of a kind', 'Straight flush'];
export function best7(cs) {
  let best = -1;
  for (let a = 0; a < cs.length; a++) for (let b = a + 1; b < cs.length; b++) {
    const five = cs.filter((_, i) => i !== a && i !== b);
    if (five.length === 5) { const v = eval5(five); if (v > best) best = v; }
  }
  if (cs.length === 5) best = eval5(cs);
  return best;
}
const nameOf = (v) => CAT[Math.min(8, Math.floor(v / 15 ** 5))];

const BLINDS = [[10, 20], [15, 30], [25, 50], [50, 100], [75, 150], [100, 200], [150, 300], [200, 400], [300, 600], [500, 1000], [1000, 2000]];

export class PokerGame {
  static key = 'poker';
  static seats = { min: 2, max: 6 };
  static rules = { chips: 1000, handsPerLevel: 6, actMs: 25000, betweenHandsMs: 4500, botMs: [900, 1800] };

  constructor({ seats, emit, finish, now = () => Date.now(), rules = {}, rand = Math.random }) {
    this.emit = emit; this.finish = finish; this.now = now; this.rand = rand;
    this.rules = { ...PokerGame.rules, ...rules };
    this.p = seats.map((s) => ({ name: s.name, bot: !!s.bot, chips: this.rules.chips, out: false, cards: [], folded: false,
                                 allin: false, bet: 0, contrib: 0, acted: false }));
    this.button = Math.floor(rand() * this.p.length);
    this.hand = 0; this.board = []; this.street = 'idle'; this.toAct = -1; this.deadline = 0; this.nextAt = 0;
    this.bustOrder = []; this.over = null; this.lastAction = ''; this.showdown = null; this.botAt = 0;
  }

  get blinds() { return BLINDS[Math.min(BLINDS.length - 1, Math.floor(this.hand / this.rules.handsPerLevel))]; }
  alive() { return this.p.map((x, i) => i).filter((i) => !this.p[i].out); }
  next(i, pred = (j) => !this.p[j].out) { for (let k = 1; k <= this.p.length; k++) { const j = (i + k) % this.p.length; if (pred(j)) return j; } return -1; }
  inHand() { return this.p.map((x, i) => i).filter((i) => !this.p[i].out && !this.p[i].folded); }
  canAct(i) { const x = this.p[i]; return !x.out && !x.folded && !x.allin; }
  pot() { return this.p.reduce((a, x) => a + x.contrib, 0); }
  currentBet() { return Math.max(...this.p.map((x) => x.bet)); }

  start() { this.startHand(); }

  startHand() {
    const alive = this.alive();
    if (alive.length < 2) return this.end();
    this.hand++; this.board = []; this.showdown = null; this.lastAction = '';
    const deck = [...Array(52).keys()];
    for (let i = deck.length - 1; i > 0; i--) { const j = Math.floor(this.rand() * (i + 1)); [deck[i], deck[j]] = [deck[j], deck[i]]; }
    this.deck = deck;
    for (const x of this.p) Object.assign(x, { cards: [], folded: x.out, allin: false, bet: 0, contrib: 0, acted: false, startChips: x.chips });
    this.button = this.next(this.button);
    const heads = alive.length === 2;
    const sb = heads ? this.button : this.next(this.button), bb = this.next(sb);
    const [s, b] = this.blinds;
    this.post(sb, s); this.post(bb, b);
    for (const i of alive) this.p[i].cards = [this.deck.pop(), this.deck.pop()];
    this.minRaise = b; this.street = 'preflop';
    this.toAct = this.next(bb, (j) => this.canAct(j));
    this.afterAction(true);
  }

  post(i, amt) {
    const x = this.p[i], a = Math.min(amt, x.chips);
    x.chips -= a; x.bet += a; x.contrib += a;
    if (!x.chips) x.allin = true;
  }

  legalFor(i) {
    const x = this.p[i], toCall = Math.min(this.currentBet() - x.bet, x.chips);
    const maxTo = x.bet + x.chips;
    const minTo = Math.min(maxTo, this.currentBet() + this.minRaise);
    return { toCall, canCheck: toCall === 0, minTo, maxTo, canRaise: maxTo > this.currentBet() && !this.raiseClosed(i) };
  }

  raiseClosed(i) { return this.p[i].acted && this.p[i].bet === this.currentBet(); }

  act(seat, m) {
    if (this.over || seat !== this.toAct || this.street === 'idle' || this.street === 'showdown') return;
    const x = this.p[seat], L = this.legalFor(seat), cur = this.currentBet();
    const a = m.a;
    if (a === 'fold') { x.folded = true; this.lastAction = `${x.name} folds`; }
    else if (a === 'check') { if (!L.canCheck) return; this.lastAction = `${x.name} checks`; }
    else if (a === 'call') { if (L.toCall <= 0) return; this.post(seat, L.toCall); this.lastAction = `${x.name} calls ${L.toCall}`; }
    else if (a === 'raise' || a === 'allin') {
      if (!L.canRaise) return;
      let to = a === 'allin' ? L.maxTo : Math.floor(Number(m.to));
      if (!(to >= L.minTo || to === L.maxTo) || to > L.maxTo) return;
      const raiseBy = to - cur;
      if (raiseBy >= this.minRaise) { this.minRaise = raiseBy; for (const o of this.p) if (o !== x) o.acted = false; }
      this.post(seat, to - x.bet);
      this.lastAction = x.allin ? `${x.name} is all in (${x.bet})` : `${x.name} ${cur ? 'raises to' : 'bets'} ${to}`;
    } else return;
    x.acted = true;
    this.afterAction();
  }

  afterAction(fresh = false) {
    const live = this.inHand();
    if (live.length === 1) return this.award([[this.pot(), live]], false);
    const cur = this.currentBet();
    const actors = live.filter((i) => this.canAct(i));
    const settled = actors.length === 0 || (actors.length === 1 && this.p[actors[0]].bet >= cur && (fresh || this.p[actors[0]].acted || live.length > 1))
      && actors.every((i) => this.p[i].bet >= cur);
    const allActed = actors.every((i) => this.p[i].acted && this.p[i].bet === cur);
    if (fresh ? actors.length === 0 || (actors.length === 1 && this.p[actors[0]].bet >= cur) : allActed || settled) return this.nextStreet();
    if (!fresh) this.toAct = this.next(this.toAct, (j) => this.canAct(j) && !(this.p[j].acted && this.p[j].bet === cur));
    if (this.toAct < 0) return this.nextStreet();
    this.deadline = this.now() + this.rules.actMs;
    this.botAt = this.p[this.toAct].bot ? this.now() + this.botDelay() : 0;
    this.broadcast();
  }

  botDelay() { const [a, b] = this.rules.botMs; return a + this.rand() * (b - a); }

  nextStreet() {
    for (const x of this.p) { x.bet = 0; x.acted = false; }
    this.minRaise = this.blinds[1];
    const order = { preflop: 'flop', flop: 'turn', turn: 'river', river: 'showdown' };
    this.street = order[this.street];
    if (this.street === 'flop') this.board.push(this.deck.pop(), this.deck.pop(), this.deck.pop());
    else if (this.street === 'turn' || this.street === 'river') this.board.push(this.deck.pop());
    if (this.street === 'showdown') return this.doShowdown();
    const actors = this.inHand().filter((i) => this.canAct(i));
    if (actors.length <= 1) return this.nextStreet();          // everyone's all in: run the board out
    this.toAct = this.next(this.button, (j) => this.canAct(j));
    this.deadline = this.now() + this.rules.actMs;
    this.botAt = this.p[this.toAct].bot ? this.now() + this.botDelay() : 0;
    this.broadcast();
  }

  pots() {
    const levels = [...new Set(this.p.map((x) => x.contrib).filter((c) => c > 0))].sort((a, b) => a - b);
    const out = []; let prev = 0;
    for (const lv of levels) {
      const amount = this.p.reduce((a, x) => a + Math.max(0, Math.min(x.contrib, lv) - prev), 0);
      const elig = this.p.map((x, i) => i).filter((i) => !this.p[i].folded && !this.p[i].out && this.p[i].contrib >= lv);
      if (amount > 0) { if (elig.length) out.push([amount, elig]); else if (out.length) out[out.length - 1][0] += amount; }
      prev = lv;
    }
    return out;
  }

  doShowdown() { this.award(this.pots(), true); }

  award(pots, show) {
    const results = {};
    const value = (i) => best7([...this.p[i].cards, ...this.board]);
    const wins = [];
    for (const [amount, elig] of pots) {
      let winners = elig;
      if (show && elig.length > 1) {
        const vals = elig.map((i) => [i, value(i)]);
        const top = Math.max(...vals.map((v) => v[1]));
        winners = vals.filter((v) => v[1] === top).map((v) => v[0]);
      }
      const share = Math.floor(amount / winners.length);
      let odd = amount - share * winners.length;
      for (const i of [...winners].sort((a, b) => ((a - this.button + this.p.length) % this.p.length) - ((b - this.button + this.p.length) % this.p.length))) {
        const got = share + (odd-- > 0 ? 1 : 0);
        this.p[i].chips += got; results[i] = (results[i] || 0) + got;
      }
      wins.push(...winners);
    }
    this.showdown = {
      show, winners: [...new Set(wins)].map((i) => ({ seat: i, won: results[i], hand: show ? nameOf(value(i)) : null })),
      cards: show ? Object.fromEntries(this.inHand().map((i) => [i, this.p[i].cards.map(cardText)])) : {},
    };
    this.lastAction = this.showdown.winners.map((w) => `${this.p[w.seat].name} wins ${w.won}${w.hand ? ' with ' + w.hand.toLowerCase() : ''}`).join(' · ');
    for (const x of this.p) { x.contrib = 0; x.bet = 0; }
    const busted = this.p.map((x, i) => i).filter((i) => !this.p[i].out && this.p[i].chips <= 0);
    busted.sort((a, b) => this.p[a].startChips - this.p[b].startChips);         // smaller stack busts "first"
    for (const i of busted) { this.p[i].out = true; this.bustOrder.push(i); }
    this.street = 'idle'; this.toAct = -1; this.botAt = 0;
    this.nextAt = this.now() + this.rules.betweenHandsMs;
    this.broadcast();
    if (this.alive().length < 2) this.end();
  }

  tick() {
    if (this.over) return;
    const now = this.now();
    if (this.street === 'idle') { if (this.nextAt && now >= this.nextAt) { this.nextAt = 0; this.startHand(); } return; }
    if (this.toAct < 0) return;
    if (this.botAt && now >= this.botAt) { this.botAt = 0; return this.act(this.toAct, this.botDecide(this.toAct)); }
    if (now >= this.deadline) {
      const L = this.legalFor(this.toAct);
      this.act(this.toAct, { a: L.canCheck ? 'check' : 'fold' });
    }
  }

  leave(seat) {
    const x = this.p[seat];
    if (!x || x.out || this.over) return;
    if (this.toAct === seat) this.act(seat, { a: 'fold' }); else x.folded = true;
    x.chips = 0;
    if (!x.out) { x.out = true; this.bustOrder.push(seat); }
    if (this.alive().length < 2) { if (this.street !== 'idle') { const w = this.alive(); if (w.length) this.p[w[0]].chips += this.pot(); } return this.end(); }
    if (this.street !== 'idle' && this.inHand().length === 1) this.award([[this.pot(), this.inHand()]], false);
    else this.broadcast();
  }

  equity(i, samples = 150) {
    const known = new Set([...this.p[i].cards, ...this.board]);
    const rest = [...Array(52).keys()].filter((c) => !known.has(c));
    const opp = this.inHand().length - 1;
    let won = 0;
    for (let s = 0; s < samples; s++) {
      const d = rest.slice();
      for (let k = d.length - 1; k > d.length - 1 - (opp * 2 + 5) && k > 0; k--) { const j = Math.floor(this.rand() * (k + 1)); [d[k], d[j]] = [d[j], d[k]]; }
      let ptr = d.length - 1;
      const board = this.board.concat(Array.from({ length: 5 - this.board.length }, () => d[ptr--]));
      const me = best7([...this.p[i].cards, ...board]);
      let best = true, tie = false;
      for (let o = 0; o < opp; o++) { const v = best7([d[ptr--], d[ptr--], ...board]); if (v > me) { best = false; break; } if (v === me) tie = true; }
      if (best) won += tie ? 0.5 : 1;
    }
    return won / samples;
  }

  botDecide(i) {
    const L = this.legalFor(i), pot = this.pot();
    const eq = this.equity(i);
    const odds = L.toCall / Math.max(1, pot + L.toCall);
    const r = this.rand();
    const raiseTo = (frac) => Math.max(L.minTo, Math.min(L.maxTo, this.currentBet() + Math.round(pot * frac)));
    if (L.canRaise && (eq > 0.72 || (eq > 0.55 && r < 0.4) || r < 0.06)) {
      const to = raiseTo(0.5 + r * 0.6);
      return to >= L.maxTo ? { a: 'allin' } : { a: 'raise', to };
    }
    if (L.canCheck) return { a: 'check' };
    if (eq > odds + 0.05 || (L.toCall <= this.blinds[1] && eq > 0.25)) return { a: 'call' };
    return { a: 'fold' };
  }

  view(seat) {
    const me = this.p[seat];
    const L = me && seat === this.toAct ? this.legalFor(seat) : null;
    return {
      you: seat, hand: this.hand, blinds: this.blinds, street: this.street, button: this.button, toAct: this.toAct,
      actIn: this.toAct >= 0 ? Math.max(0, this.deadline - this.now()) : 0, pot: this.pot() + 0, board: this.board.map(cardText),
      last: this.lastAction, over: this.over,
      seats: this.p.map((x, i) => ({ name: x.name, bot: x.bot, chips: x.chips, bet: x.bet, folded: x.folded, allin: x.allin, out: x.out,
        cards: i === seat ? x.cards.map(cardText) : this.showdown?.cards?.[i] || (x.cards.length && !x.folded ? ['??', '??'] : []) })),
      showdown: this.showdown,
      legal: L,
    };
  }

  broadcast() { this.p.forEach((_, i) => this.emit(i, this.view(i))); this.emit('watch', this.view(-1)); }

  end() {
    if (this.over) return;
    const n = this.p.length, places = {};
    const alive = this.alive().sort((a, b) => this.p[b].chips - this.p[a].chips);
    alive.forEach((seat, k) => { places[seat] = k + 1; });
    [...this.bustOrder].reverse().forEach((seat, k) => { places[seat] = alive.length + k + 1; });
    for (let i = 0; i < n; i++) if (!places[i]) places[i] = n;
    this.over = { places, method: 'bust' };
    this.street = 'idle'; this.toAct = -1;
    this.broadcast();
    this.finish({ places, method: 'bust', detail: { hands: this.hand } });
  }
}
