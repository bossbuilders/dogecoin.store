// DogeWorld Arcade: runs every table game (chess, blocks, poker, and any game added to GAMES) for the live server.
// It handles invitations, poker table lobbies, DogeAI seats, spectators, and the signed store calls that
// spend Game Pass entries (ranked only) and record results. Games are switched on/off by the store (Admin):
// a player's ticket lists the games open to them, and the store refuses to start a closed game.
import crypto from 'node:crypto';
import { ChessGame } from './games/chess.mjs';
import { BlocksGame } from './games/blocks.mjs';
import { PokerGame } from './games/poker.mjs';
import { signedPost } from './fight.mjs';

export const GAMES = { chess: ChessGame, blocks: BlocksGame, poker: PokerGame };
export const ARCADE = { zone: 'genesis-plaza', x: -54, z: 6 };     // the Doge Arcade building
const INVITE_MS = 20000, KEEP_ENDED_MS = 30000, MAX_LOBBIES = 8;
const DOGEAI = 'DogeAI';
// Cards are dealt from this. Math.random can be worked out from numbers the games show, and then so can the next deck.
export const secureRandom = () => crypto.randomBytes(6).readUIntBE(0, 6) / 2 ** 48;

export class Arcade {
  constructor({ secret, storeUrl = 'http://127.0.0.1:5080', storeCall = null, players, send, broadcast, log = () => {},
                now = () => Date.now(), rand = secureRandom, rules = {} }) {
    this.players = players; this.send = send; this.broadcast = broadcast; this.log = log; this.now = now; this.rand = rand;
    this.rules = rules;                 // per-game rule overrides (tests)
    this.storeCall = storeCall || ((path, body) => signedPost(storeUrl + path, body, secret));
    this.matches = new Map();           // id -> match
    this.invites = new Map();           // inviteId -> {from, to, game, ranked, at}
    this.lobbies = new Map();           // tableId -> {id, game, host, pids[], bots, ranked, zone}
    this.lastSnap = new Map();
  }

  open(p, key) {
    if (!GAMES[key]) return null;
    if (!Array.isArray(p.gamesOpen)) return { ranked: true };               // older tickets: store still checks
    return p.gamesOpen.find((g) => g.key === key) || null;
  }

  busy(p) { return !!(p.fightId || p.matchId || p.tableId); }

  err(p, code, message) { this.send(p, { t: 'error', code, message }); }

  handle(p, m) {
    switch (m.t) {
      case 'arcade_play': return this.play(p, String(m.game || ''), m.vs, !!m.ranked, m.bots);
      case 'arcade_accept': return this.accept(p, String(m.invite || ''));
      case 'arcade_decline': return this.decline(p, String(m.invite || ''));
      case 'arcade_table_open': return this.tableOpen(p, String(m.game || 'poker'), !!m.ranked);
      case 'arcade_table_join': return this.tableJoin(p, String(m.table || ''));
      case 'arcade_table_bot': return this.tableBot(p);
      case 'arcade_table_start': return this.tableStart(p);
      case 'arcade_table_leave': return this.tableLeave(p);
      case 'arcade_act': return this.act(p, m.data);
      case 'arcade_leave': return this.leaveMatch(p);
      case 'arcade_watch': return this.watch(p, String(m.id || ''), true);
      case 'arcade_unwatch': return this.watch(p, String(m.id || ''), false);
      default: return undefined;
    }
  }

  play(p, key, vs, ranked, bots) {
    const G = GAMES[key], g = this.open(p, key);
    if (!G || !g) return this.err(p, 'closed', 'That game is closed right now.');
    if (this.busy(p)) return this.err(p, 'busy', "Finish what you're playing first.");
    if (ranked && !g.ranked) return this.err(p, 'closed', 'Ranked play is closed for this game right now.');
    if (vs === 'solo') {
      if (G.seats.min > 1) return this.err(p, 'bad_request', 'This game needs an opponent.');
      return this.begin(key, [p], 0, false);
    }
    if (vs === 'dogeai') {
      if (ranked) return this.err(p, 'bad_request', 'Ranked matches are against players. DogeAI games are free practice.');
      const nb = Math.max(1, Math.min(G.seats.max - 1, Math.floor(Number(bots) || 1)));
      return this.begin(key, [p], nb, false);
    }
    if (key === 'poker') return this.err(p, 'bad_request', 'Open a poker table and invite players to sit down.');
    const target = this.players.get(String(vs || ''));
    if (!target || target.zone !== p.zone || target === p) return this.err(p, 'not_here', "That player isn't here.");
    if (this.busy(target)) return this.err(p, 'busy', "They're already playing.");
    const id = 'i' + crypto.randomBytes(5).toString('hex');
    this.invites.set(id, { from: p.pid, to: target.pid, game: key, ranked, at: this.now() });
    this.send(target, { t: 'arcade_invite', invite: id, from: p.pid, name: p.name, game: key, ranked });
    this.send(p, { t: 'arcade_invited', to: target.pid, name: target.name, game: key });
  }

  accept(p, id) {
    const inv = this.invites.get(id);
    if (!inv || inv.to !== p.pid) return this.err(p, 'expired', 'That challenge has expired.');
    this.invites.delete(id);
    const from = this.players.get(inv.from);
    if (!from || from.zone !== p.zone) return this.err(p, 'not_here', 'They left.');
    if (this.busy(from) || this.busy(p)) return this.err(p, 'busy', 'Someone is already playing.');
    return this.begin(inv.game, [from, p], 0, inv.ranked);
  }

  decline(p, id) {
    const inv = this.invites.get(id);
    if (!inv || inv.to !== p.pid) return;
    this.invites.delete(id);
    const from = this.players.get(inv.from);
    if (from) this.send(from, { t: 'arcade_declined', name: p.name });
  }

  // ---------- poker-style tables (any game with more than 2 seats) ----------
  tableOpen(p, key, ranked) {
    const G = GAMES[key], g = this.open(p, key);
    if (!G || !g || G.seats.max <= 2) return this.err(p, 'closed', 'That table game is closed right now.');
    if (ranked && !g.ranked) return this.err(p, 'closed', 'Ranked play is closed for this game right now.');
    if (this.busy(p)) return this.err(p, 'busy', "Finish what you're playing first.");
    if ([...this.lobbies.values()].filter((l) => l.zone === p.zone).length >= MAX_LOBBIES) return this.err(p, 'full', 'All tables are taken. Join one!');
    const id = 't' + crypto.randomBytes(4).toString('hex');
    this.lobbies.set(id, { id, game: key, host: p.pid, pids: [p.pid], bots: 0, ranked, zone: p.zone, max: G.seats.max });
    p.tableId = id;
    this.lobbyChanged(p.zone);
  }

  tableJoin(p, id) {
    const l = this.lobbies.get(id);
    if (!l || l.zone !== p.zone) return this.err(p, 'gone', 'That table closed.');
    if (this.busy(p)) return this.err(p, 'busy', "Finish what you're playing first.");
    if (!this.open(p, l.game)) return this.err(p, 'closed', 'That game is closed right now.');
    if (l.pids.length + l.bots >= l.max) return this.err(p, 'full', 'That table is full.');
    l.pids.push(p.pid); p.tableId = id;
    this.lobbyChanged(p.zone);
  }

  tableBot(p) {
    const l = this.lobbies.get(p.tableId);
    if (!l || l.host !== p.pid) return;
    if (l.ranked) return this.err(p, 'bad_request', 'Ranked tables are players only.');
    if (l.pids.length + l.bots >= l.max) return;
    l.bots++; this.lobbyChanged(p.zone);
  }

  tableStart(p) {
    const l = this.lobbies.get(p.tableId);
    if (!l || l.host !== p.pid) return;
    const seats = l.pids.map((pid) => this.players.get(pid)).filter(Boolean);
    if (seats.length + l.bots < 2) return this.err(p, 'bad_request', 'Add a player or DogeAI first.');
    if (l.ranked && seats.length < 2) return this.err(p, 'bad_request', 'Ranked tables need two or more players.');
    this.lobbies.delete(l.id);
    for (const q of seats) q.tableId = null;
    this.lobbyChanged(p.zone);
    return this.begin(l.game, seats, l.bots, l.ranked);
  }

  tableLeave(p) {
    const l = this.lobbies.get(p.tableId);
    p.tableId = null;
    if (!l) return;
    l.pids = l.pids.filter((x) => x !== p.pid);
    if (l.host === p.pid || !l.pids.length) {
      this.lobbies.delete(l.id);
      for (const pid of l.pids) { const q = this.players.get(pid); if (q) { q.tableId = null; this.send(q, { t: 'arcade_table_closed' }); } }
    }
    this.lobbyChanged(l.zone);
  }

  lobbyChanged(zone) { this.lastSnap.delete(zone); }

  // ---------- matches ----------
  async begin(key, humans, bots, ranked) {
    const G = GAMES[key];
    const id = 'm' + crypto.randomBytes(6).toString('hex');
    const seats = [...humans.map((p) => ({ pid: p.pid, uid: p.uid, name: p.name, bot: false })),
                   ...Array.from({ length: bots }, (_, i) => ({ pid: null, uid: null, name: bots > 1 ? `${DOGEAI} ${i + 1}` : DOGEAI, bot: true }))];
    for (const p of humans) p.matchId = id;                     // hold the seats while the store answers
    let res;
    try { res = await this.storeCall('/dogeworld/internal/match/start', { ts: Math.floor(this.now() / 1000), match_id: id, game: key, uids: seats.map((s) => s.uid), ranked }); }
    catch (e) { res = { ok: false, error: String(e.message || e) }; }
    if (!res?.ok && (ranked || res?.code === 'closed')) {
      for (const p of humans) if (p.matchId === id) p.matchId = null;
      const msg = res?.code === 'no_credits' ? 'Someone has no Game Pass entries left. Ranked matches use one entry each.'
        : res?.code === 'closed' ? (res.error || 'That game is closed right now.') : "Couldn't start the ranked match. Try again in a moment.";
      for (const p of humans) this.send(p, { t: 'error', code: res?.code || 'store', message: msg });
      return;
    }
    if (!res?.ok) this.log('arcade_store_unavailable', { id, game: key, error: res?.error });
    if (humans.some((p) => !this.players.has(p.pid) || p.matchId !== id)) {           // someone left while we waited
      for (const p of humans) if (p.matchId === id) p.matchId = null;
      if (res?.ok) this.report(id, { places: {}, method: 'void' });
      return;
    }
    const match = { id, key, ranked, seats, watchers: new Set(), zone: humans[0].zone, ended: null, startedAt: this.now() };
    const emit = (to, data) => {
      const pack = (seat) => ({ t: 'arcade_state', id, game: key, seat, data });
      if (to === 'watch' || to === 'all') for (const pid of match.watchers) { const q = this.players.get(pid); if (q) this.send(q, pack(-1)); }
      if (to === 'watch') return;
      const list = to === 'all' ? seats.map((_, i) => i) : [to];
      for (const i of list) { const s = seats[i]; const q = s && !s.bot && this.players.get(s.pid); if (q && q.matchId === id) this.send(q, pack(i)); }
    };
    match.game = new G({ seats, emit, finish: (r) => this.finish(match, r), now: this.now, rand: this.rand, rules: this.rules[key] || {} });
    this.matches.set(id, match);
    for (const p of humans) this.send(p, { t: 'arcade_start', id, game: key, ranked, seat: seats.findIndex((s) => s.pid === p.pid),
                                            names: seats.map((s) => s.name), entries: res?.entries?.[String(p.uid)] });
    this.log('arcade_start', { id, game: key, ranked, humans: humans.length, bots });
    match.game.start();
  }

  act(p, data) {
    const match = this.matches.get(p.matchId);
    if (!match || match.ended || !data || typeof data !== 'object') return;
    const seat = match.seats.findIndex((s) => s.pid === p.pid);
    if (seat < 0) return;
    const now = this.now();
    p.arcadeWindow = p.arcadeWindow && now - p.arcadeWindow.at < 1000 ? p.arcadeWindow : { at: now, n: 0 };
    if (++p.arcadeWindow.n > 25) return;
    match.game.act(seat, data);
  }

  leaveMatch(p) {
    const match = this.matches.get(p.matchId);
    if (!match) { p.matchId = null; return; }
    const seat = match.seats.findIndex((s) => s.pid === p.pid);
    if (!match.ended && seat >= 0) match.game.leave(seat);       // may end the match: they get the result
    if (p.matchId === match.id) { p.matchId = null; if (this.players.get(p.pid) === p) this.send(p, { t: 'arcade_left', id: match.id }); }
  }

  watch(p, id, on) {
    const match = this.matches.get(id);
    if (!match || match.zone !== p.zone) return;
    if (on) { match.watchers.add(p.pid); this.send(p, { t: 'arcade_watching', id, game: match.key, names: match.seats.map((s) => s.name) }); match.game.broadcast?.(); }
    else match.watchers.delete(p.pid);
  }

  finish(match, r) {
    if (match.ended) return;
    match.ended = this.now();
    const out = { t: 'arcade_end', id: match.id, game: match.key, ranked: match.ranked, places: r.places, method: r.method, scores: r.scores || null,
                  names: match.seats.map((s) => s.name) };
    for (const s of match.seats) {
      const q = s.pid && this.players.get(s.pid);
      if (q && q.matchId === match.id) { q.matchId = null; this.send(q, out); }
    }
    for (const pid of match.watchers) { const q = this.players.get(pid); if (q) this.send(q, out); }
    this.report(match.id, r).then((res) => {
      if (!res?.ok || !res.cards) return;
      for (const s of match.seats) {
        const q = s.uid && [...this.players.values()].find((x) => x.uid === s.uid);
        if (q && res.cards[String(s.uid)]) { q.games = res.cards[String(s.uid)]; this.send(q, { t: 'arcade_card', card: q.games }); }
      }
    });
    this.log('arcade_end', { id: match.id, game: match.key, method: r.method });
  }

  async report(id, r) {
    try {
      return await this.storeCall('/dogeworld/internal/match/result', { ts: Math.floor(this.now() / 1000), match_id: id, places: r.places, method: r.method,
                                                                       scores: r.scores || null, detail: r.detail || {} });
    } catch (e) { this.log('arcade_store_unavailable', { id, error: String(e.message || e) }); return null; }
  }

  leave(p) {
    this.tableLeave(p);
    this.leaveMatch(p);
    for (const [id, inv] of this.invites) if (inv.from === p.pid || inv.to === p.pid) this.invites.delete(id);
    for (const m of this.matches.values()) m.watchers.delete(p.pid);
  }

  tick() {
    const now = this.now();
    for (const m of this.matches.values()) {
      if (!m.ended) { try { m.game.tick(); } catch (e) { this.log('arcade_error', { id: m.id, error: String(e.stack || e) }); this.finish(m, { places: {}, method: 'void' }); } }
      else if (now - m.ended > KEEP_ENDED_MS) this.matches.delete(m.id);
    }
    for (const [id, inv] of this.invites) if (now - inv.at > INVITE_MS) this.invites.delete(id);
  }

  current(zone) { this.lastSnap.delete(zone); return this.snapshot(zone); }

  snapshot(zone) {
    const tables = [...this.matches.values()].filter((m) => m.zone === zone && !m.ended)
      .map((m) => ({ id: m.id, game: m.key, ranked: m.ranked, names: m.seats.map((s) => s.name) }));
    const lobby = [...this.lobbies.values()].filter((l) => l.zone === zone)
      .map((l) => ({ id: l.id, game: l.game, ranked: l.ranked, host: l.host, max: l.max,
                     names: [...l.pids.map((pid) => this.players.get(pid)?.name || '…'), ...Array.from({ length: l.bots }, () => DOGEAI)] }));
    const msg = { t: 'arcade_tables', tables, lobby };
    const key = JSON.stringify(msg);
    if (this.lastSnap.get(zone) === key) return [];
    this.lastSnap.set(zone, key);
    return [msg];
  }
}
