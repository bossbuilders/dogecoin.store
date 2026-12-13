// Doge Fight Club: server-authoritative MMA in the Genesis Plaza octagon.
//
// Clients only ask ("jab", "block on", "move here"). The server decides timing, range, stamina, blocks, dodges,
// damage, rounds and the winner. Ranked fights are confirmed by the store (one Game Pass entry from each
// fighter) before the bell; results go back to the store, which updates rankings. No money changes hands.
import crypto from 'node:crypto';
import http from 'node:http';

export const OCTAGON = { zone: 'genesis-plaza', x: 0, z: 40, r: 5.4 };
export const RULES = { rounds: 3, roundMs: 45000, introMs: 3500, breakMs: 5000, inviteMs: 20000, regen: 14, blockRegen: 5, maxSpeed: 6 };
export const MOVES = {
  jab:      { dmg: 5,  st: 5,  range: 1.8, wind: 140, rec: 220 },
  cross:    { dmg: 9,  st: 9,  range: 1.9, wind: 260, rec: 320 },
  kick:     { dmg: 13, st: 15, range: 2.3, wind: 380, rec: 460 },
  takedown: { dmg: 12, st: 22, range: 1.5, wind: 420, rec: 700, unblockable: true, stun: 900 },
  special:  { dmg: 22, st: 0,  range: 2.4, wind: 520, rec: 650, stun: 700 },          // "Moon Kick": needs a full special meter
};
// Fighter styles: small trade-offs, picked before a fight. Multipliers on damage per move.
export const STYLES = {
  balanced: { name: 'Balanced' },
  boxer:    { name: 'Boxer',    jab: 1.15, cross: 1.15, kick: 0.85, takedown: 0.9 },
  kicker:   { name: 'Kicker',   kick: 1.2, jab: 0.9, cross: 0.9 },
  wrestler: { name: 'Wrestler', takedown: 1.3, stun: 1.25, jab: 0.9, cross: 0.9 },
};
export const COMBO = { windowMs: 1300, bonusPerHit: 2, maxBonus: 8 };
const CHEER = { everyMs: 1500 };
const DODGE = { st: 12, ms: 350, cooldown: 750 };

export class FightClub {
  constructor({ secret, storeUrl = 'http://127.0.0.1:5080', send, broadcast, players, log = () => {}, storeCall = null, now = () => Date.now(), rules = null }) {
    this.rules = { ...RULES, ...(rules || {}) };
    this.secret = secret; this.storeUrl = storeUrl; this.send = send; this.broadcast = broadcast; this.players = players;
    this.log = log; this.now = now; this.fights = new Map(); this.invites = new Map();
    this.storeCall = storeCall || ((path, body) => signedPost(this.storeUrl + path, body, this.secret));
  }

  busy(p) { return !!(p.fightId || p.matchId || p.tableId); }

  // ---------- invitations ----------
  styleOf(s) { return STYLES[s] ? s : 'balanced'; }

  cheer(p, side) {          // spectators only: cosmetic, no effect on the fight
    const now = this.now();
    if (p.fightId || now - (p.lastCheer || 0) < CHEER.everyMs) return;
    for (const f of this.fights.values()) {
      if (f.zone !== p.zone || f.phase === 'over') continue;
      const who = f.f.find((x) => x.pid === side) || f.f[0];
      p.lastCheer = now; f.cheers = (f.cheers || 0) + 1; who.cheers = (who.cheers || 0) + 1;
      return this.broadcast(f.zone, { t: 'fight_cheer', id: f.id, for: who.pid, by: p.name, total: f.cheers });
    }
  }

  challenge(p, to, ranked, style) {
    p.fightStyle = this.styleOf(style);
    if (this.busy(p)) return this.send(p, { t: 'error', code: 'busy', message: "You're already in a fight." });
    if (p.zone !== OCTAGON.zone) return this.send(p, { t: 'error', code: 'zone', message: 'Fights happen at the Doge Fight Club in Genesis Plaza.' });
    if (this.fightsInZone() >= 1 && to !== 'dogeai') return this.send(p, { t: 'error', code: 'octagon_busy', message: 'The octagon is busy. Watch, then challenge next!' });
    if (to === 'dogeai') {
      if (this.fightsInZone() >= 1) return this.send(p, { t: 'error', code: 'octagon_busy', message: 'The octagon is busy. Watch, then challenge next!' });
      return this.begin(p, null, false);
    }
    const target = this.players.get(to);
    if (!target || target.zone !== p.zone || target === p) return this.send(p, { t: 'error', code: 'not_here', message: "That player isn't here." });
    if (this.busy(target)) return this.send(p, { t: 'error', code: 'busy', message: 'They are already fighting.' });
    this.invites.set(`${p.pid}>${target.pid}`, { at: this.now(), ranked: !!ranked });
    this.send(target, { t: 'fight_invite', from: p.pid, name: p.name, ranked: !!ranked });
    this.send(p, { t: 'fight_invited', to: target.pid, ranked: !!ranked });
  }

  accept(p, from, style) {
    p.fightStyle = this.styleOf(style);
    const key = `${from}>${p.pid}`, inv = this.invites.get(key);
    this.invites.delete(key);
    const a = this.players.get(from);
    if (!inv || this.now() - inv.at > this.rules.inviteMs || !a) return this.send(p, { t: 'error', code: 'expired', message: 'That challenge expired.' });
    if (this.busy(a) || this.busy(p)) return this.send(p, { t: 'error', code: 'busy', message: 'Someone is already fighting.' });
    if (this.fightsInZone() >= 1) return this.send(p, { t: 'error', code: 'octagon_busy', message: 'The octagon is busy.' });
    return this.begin(a, p, inv.ranked);
  }

  decline(p, from) {
    this.invites.delete(`${from}>${p.pid}`);
    const a = this.players.get(from);
    if (a) this.send(a, { t: 'fight_declined', by: p.pid, name: p.name });
  }

  fightsInZone() { let n = 0; for (const f of this.fights.values()) if (f.phase !== 'over') n++; return n; }

  // ---------- fight lifecycle ----------
  async begin(a, b, ranked) {
    const id = 'f' + crypto.randomBytes(6).toString('hex');
    a.fightId = id; if (b) b.fightId = id;               // reserve both while the store answers
    let res;
    try { res = await this.storeCall('/dogeworld/internal/fight/start', { fight_id: id, a_uid: a.uid, b_uid: b ? b.uid : null, ranked }); }
    catch (e) { res = { ok: false, code: 'store_down', error: String(e.message || e) }; }
    if (!res?.ok && (ranked || res?.code !== 'store_down')) {
      a.fightId = null; if (b) b.fightId = null;
      const msg = res?.code === 'no_credits' ? 'Ranked fights use a Game Pass entry from both fighters. Spar for free, or get a Game Pass in the shop.'
        : "The Fight Club couldn't start this fight. Try again in a moment.";
      for (const p of [a, b]) if (p) this.send(p, { t: 'error', code: res?.code || 'start_failed', message: msg });
      return null;
    }
    if (!res?.ok) this.log('fight_store_unreachable', { id });      // sparring still works if the store is briefly down
    const t = this.now();
    const mk = (p, side) => ({
      pid: p ? p.pid : 'dogeai', uid: p ? p.uid : null, name: p ? p.name : 'DogeAI', player: p, bot: !p,
      hp: 100, st: 100, x: OCTAGON.x + 2.6 * side, z: OCTAGON.z, ry: side < 0 ? Math.PI / 2 : -Math.PI / 2,
      act: null, blocking: false, dodgeUntil: 0, dodgeReady: 0, stunUntil: 0, landed: [0, 0, 0, 0], aiNext: t + 1500,
      style: p ? this.styleOf(p.fightStyle) : Object.keys(STYLES)[Math.floor((t / 7) % 4)], special: 0, combo: 0, lastLand: 0, cheers: 0,
    });
    const f = { id, ranked, zone: a.zone, phase: 'intro', round: 1, phaseEnds: t + this.rules.introMs, f: [mk(a, -1), mk(b, 1)], credits: res?.credits };
    this.fights.set(id, f);
    for (const x of f.f) if (x.player) { x.player.x = x.x; x.player.z = x.z; x.player.ry = x.ry; x.player.dirty = true; x.player.lastMoveAt = t; }
    this.broadcast(f.zone, { t: 'fight_start', id, ranked, octagon: OCTAGON, a: { id: f.f[0].pid, name: f.f[0].name, x: f.f[0].x, z: f.f[0].z, style: f.f[0].style }, b: { id: f.f[1].pid, name: f.f[1].name, x: f.f[1].x, z: f.f[1].z, style: f.f[1].style },
                             credits: f.credits || null });
    this.log('fight_start', { id, ranked, a: f.f[0].pid, b: f.f[1].pid });
    return f;
  }

  act(p, move) {
    const f = this.fights.get(p.fightId); if (!f || f.phase !== 'live') return;
    const me = f.f.find((x) => x.pid === p.pid); if (!me) return;
    this.doAct(f, me, move);
  }

  doAct(f, me, move) {
    const t = this.now();
    if (move === 'block_on') { me.blocking = !me.act && t >= me.stunUntil; return; }
    if (move === 'block_off') { me.blocking = false; return; }
    if (t < me.stunUntil || me.act) return;                       // busy or stunned
    if (move === 'dodge') {
      if (t < me.dodgeReady || me.st < DODGE.st) return;
      me.st -= DODGE.st; me.dodgeUntil = t + DODGE.ms; me.dodgeReady = t + DODGE.cooldown; me.blocking = false;
      this.broadcast(f.zone, { t: 'fight_act', id: f.id, by: me.pid, move: 'dodge' });
      return;
    }
    const m = MOVES[move]; if (!m || me.st < m.st) return;
    if (move === 'special') { if (me.special < 100) return; me.special = 0; }
    me.st -= m.st; me.blocking = false;
    me.act = { move, hitAt: t + m.wind, until: t + m.wind + m.rec, resolved: false };
    this.broadcast(f.zone, { t: 'fight_act', id: f.id, by: me.pid, move });
  }

  move(p, x, z) {          // returns corrected position for fighters (stay inside the cage)
    const d = Math.hypot(x - OCTAGON.x, z - OCTAGON.z);
    if (d <= OCTAGON.r - 0.5) return null;
    const k = (OCTAGON.r - 0.5) / d;
    return { x: OCTAGON.x + (x - OCTAGON.x) * k, z: OCTAGON.z + (z - OCTAGON.z) * k };
  }

  tick() {
    const t = this.now();
    for (const f of this.fights.values()) {
      if (f.phase === 'over') { this.fights.delete(f.id); continue; }
      const [A, B] = f.f;
      for (const x of f.f) if (x.player) { x.x = x.player.x; x.z = x.player.z; }
      // always face each other
      A.ry = Math.atan2(B.x - A.x, B.z - A.z); B.ry = Math.atan2(A.x - B.x, A.z - B.z);
      if (t >= f.phaseEnds) this.advance(f, t);
      if (f.phase === 'live') {
        for (const me of f.f) {
          const other = me === A ? B : A;
          if (me.bot) this.botThink(f, me, other, t);
          if (me.act && !me.act.resolved && t >= me.act.hitAt) { me.act.resolved = true; this.resolve(f, me, other, t); }
          if (me.act && t >= me.act.until) me.act = null;
          const dt = 0.05;
          me.st = Math.min(100, me.st + (me.blocking ? this.rules.blockRegen : this.rules.regen) * dt);
          if (f.phase !== 'live') break;
        }
      }
    }
  }

  resolve(f, me, other, t) {
    if (f.phase !== 'live' || t < me.stunUntil) return;
    const m = MOVES[me.act.move], st = STYLES[me.style] || {};
    const dist = Math.hypot(other.x - me.x, other.z - me.z);
    let dmg = 0, blocked = false, result = 'miss', combo = 0;
    if (dist <= m.range && t >= other.dodgeUntil) {
      blocked = other.blocking && !m.unblockable && other.st > 0;
      const base = Math.round(m.dmg * (st[me.act.move] || 1));
      if (!blocked) {                                      // combos: clean hits landed in quick succession
        me.combo = t - me.lastLand <= COMBO.windowMs ? me.combo + 1 : 1; me.lastLand = t; combo = me.combo;
      } else me.combo = 0;
      const bonus = !blocked && combo >= 3 ? Math.min(COMBO.maxBonus, (combo - 2) * COMBO.bonusPerHit) : 0;
      dmg = blocked ? Math.ceil(base * (me.act.move === 'special' ? 0.5 : 0.2)) : base + bonus;
      if (me.act.move !== 'special') me.special = Math.min(100, me.special + dmg * 2.2);
      if (blocked) other.st = Math.max(0, other.st - m.dmg * 0.6);
      other.hp = Math.max(0, other.hp - dmg);
      if (!blocked) {                                        // a clean hit interrupts their wind-up
        if (other.act && !other.act.resolved) other.act = null;
        other.stunUntil = Math.max(other.stunUntil, t + Math.round((m.stun || 220) * (st.stun || 1)));
        other.combo = 0;
        other.blocking = false;
      }
      me.landed[f.round] += dmg;
      result = blocked ? 'blocked' : 'hit';
    } else if (dist <= m.range) result = 'dodged';
    this.broadcast(f.zone, { t: 'fight_hit', id: f.id, by: me.pid, to: other.pid, move: me.act.move, dmg, result, combo: combo >= 3 ? combo : 0 });
    if (other.hp <= 0) this.end(f, me, 'ko');
  }

  botThink(f, me, other, t) {
    // DogeAI sparring partner: closes distance, mixes strikes, blocks some incoming wind-ups, dodges kicks.
    const dx = other.x - me.x, dz = other.z - me.z, d = Math.hypot(dx, dz);
    if (other.act && !other.act.resolved && !me.act && t < other.act.hitAt) {
      const r = (other.pid.length + Math.floor(t / 97)) % 10;
      if (other.act.move === 'kick' && r < 4) return this.doAct(f, me, 'dodge');
      if (r < 5 && other.act.move !== 'takedown') { me.blocking = true; me.blockUntil = t + 450; return; }
    }
    if (me.blocking && t > (me.blockUntil || 0)) me.blocking = false;
    if (d > 1.6) {
      const s = Math.min(d - 1.5, 3.2 * 0.05); me.x += (dx / d) * s; me.z += (dz / d) * s;
      const c = this.move(null, me.x, me.z); if (c) { me.x = c.x; me.z = c.z; }
    }
    if (me.special >= 100 && !me.act && d < 2.3 && t >= me.aiNext) { me.aiNext = t + 900; return this.doAct(f, me, 'special'); }
    if (t >= me.aiNext && !me.act && d < 2.2) {
      const pick = ['jab', 'jab', 'cross', 'kick', 'jab', 'cross', 'takedown'][Math.floor((t / 37) % 7)];
      if (me.st > 30) this.doAct(f, me, pick);
      me.aiNext = t + 650 + ((t / 13) % 600);
    }
  }

  advance(f, t) {
    if (f.phase === 'intro') { f.phase = 'live'; f.phaseEnds = t + this.rules.roundMs; this.broadcast(f.zone, { t: 'fight_round', id: f.id, round: f.round }); return; }
    if (f.phase === 'live') {
      if (f.round >= this.rules.rounds) {
        const [A, B] = f.f, sa = A.landed.reduce((s, v) => s + v, 0), sb = B.landed.reduce((s, v) => s + v, 0);
        return this.end(f, sa === sb ? null : sa > sb ? A : B, sa === sb ? 'draw' : 'points');
      }
      f.phase = 'break'; f.phaseEnds = t + this.rules.breakMs;
      for (const x of f.f) { x.st = 100; x.act = null; x.blocking = false; }
      return;
    }
    if (f.phase === 'break') { f.round++; f.phase = 'live'; f.phaseEnds = t + this.rules.roundMs; this.broadcast(f.zone, { t: 'fight_round', id: f.id, round: f.round }); }
  }

  async end(f, winner, method) {
    if (f.phase === 'over') return;
    f.phase = 'over';
    for (const x of f.f) if (x.player) x.player.fightId = null;
    const winnerPid = winner ? winner.pid : null;
    this.broadcast(f.zone, { t: 'fight_end', id: f.id, winner: winnerPid, method, ranked: f.ranked,
                             landed: Object.fromEntries(f.f.map((x) => [x.pid, x.landed.reduce((s, v) => s + v, 0)])) });
    this.log('fight_end', { id: f.id, winner: winnerPid, method });
    try {
      const res = await this.storeCall('/dogeworld/internal/fight/result', { fight_id: f.id, winner_uid: winner ? winner.uid : null, method,
        rounds: f.round, detail: { hp: f.f.map((x) => x.hp), landed: f.f.map((x) => x.landed) } });
      for (const x of f.f) {
        const card = x.uid && res?.cards?.[String(x.uid)];
        if (card && x.player) { x.player.fight = card; this.broadcast(f.zone, { t: 'fighter', id: x.pid, fight: card }); }
      }
    } catch (e) { this.log('fight_result_unsent', { id: f.id, error: String(e.message || e) }); }
  }

  leave(p) {               // disconnects: before the bell = no contest (fights returned); after = forfeit
    for (const k of [...this.invites.keys()]) if (k.startsWith(p.pid + '>') || k.endsWith('>' + p.pid)) this.invites.delete(k);
    const f = this.fights.get(p.fightId); if (!f || f.phase === 'over') return;
    const other = f.f.find((x) => x.pid !== p.pid);
    if (f.phase === 'intro') return this.end(f, null, 'void');
    return this.end(f, other, 'forfeit');
  }

  forfeit(p) { return this.leave(p); }

  snapshot(zone) {
    const out = [];
    const t = this.now();
    for (const f of this.fights.values()) {
      if (f.zone !== zone || f.phase === 'over') continue;
      out.push({ t: 'fight_state', id: f.id, phase: f.phase, round: f.round, left: Math.max(0, Math.round((f.phaseEnds - t) / 1000)),
                 f: f.f.map((x) => [x.pid, Math.round(x.hp), Math.round(x.st), x.act ? x.act.move : (x.blocking ? 'block' : (t < x.dodgeUntil ? 'dodge' : (t < x.stunUntil ? 'stun' : ''))),
                                    Math.round(x.x * 100) / 100, Math.round(x.z * 100) / 100, Math.round(x.ry * 100) / 100, Math.round(x.special), x.style]), cheers: f.cheers || 0 });
    }
    return out;
  }
}

export function signedPost(url, body, secret, timeoutMs = 5000) {
  const raw = JSON.stringify({ ts: Math.floor(Date.now() / 1000), ...body });
  const sig = crypto.createHmac('sha256', secret).update(raw).digest('hex');
  const u = new URL(url);
  return new Promise((resolve, reject) => {
    const req = http.request({ hostname: u.hostname, port: u.port || 80, path: u.pathname, method: 'POST', timeout: timeoutMs,
      headers: { 'content-type': 'application/json', 'content-length': Buffer.byteLength(raw), 'x-dogeworld-signature': sig } }, (res) => {
      let data = '';
      res.on('data', (c) => { data += c; if (data.length > 65536) req.destroy(); });
      res.on('end', () => { try { resolve(JSON.parse(data)); } catch { reject(new Error(`store answered ${res.statusCode}`)); } });
    });
    req.on('timeout', () => req.destroy(new Error('store timeout')));
    req.on('error', reject);
    req.end(raw);
  });
}
