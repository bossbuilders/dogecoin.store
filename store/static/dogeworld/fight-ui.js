// Doge Fight Club in the browser: challenges, the fight HUD, controls, and the leaderboard.
// The live server decides every hit; this file only sends requests and shows what the server says.
import { OCTAGON } from './world.js';

const MOVES = [
  { move: 'jab', label: 'Jab', key: 'j' }, { move: 'cross', label: 'Cross', key: 'k' }, { move: 'kick', label: 'Kick', key: 'l' },
  { move: 'takedown', label: 'Takedown', key: 'o' }, { move: 'dodge', label: 'Dodge', key: ' ' }, { move: 'block', label: 'Block', key: 'i', hold: true },
  { move: 'special', label: 'Moon Kick', key: 'u' },
];
const STYLE_NAMES = { balanced: 'Balanced', boxer: 'Boxer', kicker: 'Kicker', wrestler: 'Wrestler' };
const HEAVY = new Set(['cross', 'kick', 'takedown', 'special']);
const METHOD = { ko: 'by knockout', points: 'on points', forfeit: 'by forfeit', draw: 'Draw', void: 'No contest' };

export function createFightUI(ctx) {
  const { $, api, toast, getLive, local, remotes, getNpc, me } = ctx;
  let fight = null;           // { id, a, b, mine, ranked }
  let club = null;            // last /api/fightclub
  let blocking = false;
  let style = (() => { try { return localStorage.getItem('dw-fight-style') || 'balanced'; } catch { return 'balanced'; } })();

  const avatarOf = (pid) => (pid === getLive()?.you?.id ? local : pid === 'dogeai' ? getNpc()?.avatar : remotes.get(pid)?.avatar);
  const nameOf = (pid) => (pid === 'dogeai' ? 'DogeAI' : pid === getLive()?.you?.id ? me.player.display_name : remotes.get(pid)?.name || 'Fighter');
  const send = (o) => getLive()?.send(o);

  // ---------- Fight Club panel ----------
  async function refresh() {
    try { club = await api('/dogeworld/api/fightclub'); } catch { return; }
    const m = club.me || {};
    $('#fc-record').textContent = `${m.wins || 0}W · ${m.losses || 0}L · rating ${m.rating || 1000}${m.champion ? ' · 🏆 Champion' : ''}`;
    $('#fc-credits').textContent = `${m.credits || 0} Game Pass entr${m.credits === 1 ? 'y' : 'ies'} left (1 per ranked match, any game)`;
    const pass = $('#fc-pass');
    if (club.pass_url) { pass.href = club.pass_url; pass.classList.remove('hidden'); } else pass.classList.add('hidden');
    const ol = $('#fc-board'); ol.textContent = '';
    if (!club.leaderboard.length) { const li = document.createElement('li'); li.className = 'dw-note'; li.textContent = 'No ranked fights yet. Be the first champion.'; ol.appendChild(li); }
    for (const r of club.leaderboard) {
      const li = document.createElement('li');
      li.textContent = `${r.champion ? '🏆 ' : ''}${r.name}`;
      const s = document.createElement('span'); s.textContent = `${r.rating} · ${r.wins}-${r.losses}${r.kos ? ` · ${r.kos} KO` : ''}`;
      li.appendChild(s); ol.appendChild(li);
    }
  }
  $('#fc-spar').addEventListener('click', () => { if (!send({ t: 'fight_challenge', to: 'dogeai', style })) toast('Live play is offline right now.'); ctx.closePanels(); });
  // fighting style (sent with every challenge and accept)
  const styleBox = $('#fc-style');
  for (const [k, n] of Object.entries(STYLE_NAMES)) {
    const b = document.createElement('button'); b.type = 'button'; b.className = 'dw-btn' + (k === style ? ' dw-gold' : ''); b.textContent = n; b.dataset.style = k;
    b.addEventListener('click', () => { style = k; try { localStorage.setItem('dw-fight-style', k); } catch { /* private mode */ }
      for (const x of styleBox.children) x.classList.toggle('dw-gold', x.dataset.style === k); });
    styleBox.appendChild(b);
  }

  // ---------- challenges ----------
  function challenge(pid, ranked) {
    if (ranked && club?.me && club.me.credits < 1) { toast('Ranked fights use a Game Pass entry. Sparring is free.'); return; }
    if (!send({ t: 'fight_challenge', to: pid, ranked, style })) toast('Live play is offline right now.');
  }
  const inv = $('#fight-invite');
  let invFrom = null;
  inv.addEventListener('click', (e) => {
    const a = e.target.dataset.inv; if (!a || !invFrom) return;
    send({ t: a === 'accept' ? 'fight_accept' : 'fight_decline', from: invFrom, style });
    inv.classList.add('hidden'); invFrom = null;
  });

  // ---------- HUD + controls ----------
  const hud = $('#fight-hud'), ctrls = $('#fight-controls');
  for (const m of MOVES) {
    const b = document.createElement('button'); b.type = 'button'; b.className = 'fx-btn fx-' + m.move; b.textContent = m.label;
    b.setAttribute('aria-label', `${m.label} (${m.key === ' ' ? 'space' : m.key.toUpperCase()})`);
    if (m.hold) {
      b.addEventListener('pointerdown', (e) => { e.preventDefault(); setBlock(true); });
      for (const ev of ['pointerup', 'pointerleave', 'pointercancel']) b.addEventListener(ev, () => setBlock(false));
    } else b.addEventListener('pointerdown', (e) => { e.preventDefault(); act(m.move); });
    ctrls.appendChild(b);
  }
  const specialBtn = ctrls.querySelector('.fx-special');
  // spectators: cheer for a fighter (cosmetic)
  const cheers = $('#fight-cheer');
  cheers.addEventListener('click', (e) => { const side = e.target.dataset.cheer; if (side && fight) send({ t: 'fight_cheer', for: fight[side] }); });
  const quit = document.createElement('button'); quit.type = 'button'; quit.className = 'fx-quit'; quit.textContent = 'Forfeit';
  quit.addEventListener('click', () => send({ t: 'fight_forfeit' })); ctrls.appendChild(quit);

  function act(move) { if (fight?.mine && fight.phase === 'live') { send({ t: 'fight_act', move }); local.fightAct(move); } }
  function setBlock(on) {
    if (!fight?.mine || on === blocking) return;
    blocking = on; send({ t: 'fight_act', move: on ? 'block_on' : 'block_off' });
    local.fightAct(on ? 'block' : null, on ? 60000 : 0);
  }

  function showHud(on) {
    hud.classList.toggle('hidden', !on);
    ctrls.classList.toggle('hidden', !(on && fight?.mine));
    cheers.classList.toggle('hidden', !(on && fight && !fight.mine));
    document.body.classList.toggle('dw-fighting', !!(on && fight?.mine));
  }

  function bars(pid, hp, st) {
    const side = pid === fight.a ? 'a' : 'b';
    $(`#fh-${side}-hp`).style.width = `${hp}%`;
    $(`#fh-${side}-st`).style.width = `${st}%`;
  }

  // ---------- server events ----------
  function onEvent(m) {
    const you = getLive()?.you?.id;
    switch (m.t) {
      case 'fight_invite':
        invFrom = m.from;
        $('#fi-text').textContent = `${m.name} challenges you to a ${m.ranked ? 'ranked fight (uses 1 Game Pass entry)' : 'sparring match'}!`;
        inv.classList.remove('hidden');
        setTimeout(() => { if (invFrom === m.from) { inv.classList.add('hidden'); invFrom = null; } }, 20000);
        return true;
      case 'fight_invited': toast(`Challenge sent to ${nameOf(m.to)}. Waiting for them to accept…`); return true;
      case 'fight_declined': toast(`${m.name} declined the fight.`); return true;
      case 'fight_start': {
        fight = { id: m.id, a: m.a.id, b: m.b.id, ranked: m.ranked, phase: 'intro', mine: m.a.id === you || m.b.id === you };
        $('#fh-a-name').textContent = `${m.a.name} · ${STYLE_NAMES[m.a.style] || ''}`; $('#fh-b-name').textContent = `${m.b.name} · ${STYLE_NAMES[m.b.style] || ''}`;
        $('#fc-cheer-a').textContent = `Cheer ${m.a.name}`; $('#fc-cheer-b').textContent = `Cheer ${m.b.name}`;
        $('#fh-round').textContent = m.ranked ? 'Ranked · Round 1' : 'Sparring · Round 1';
        bars(m.a.id, 100, 100); bars(m.b.id, 100, 100);
        for (const f of [m.a, m.b]) {
          const av = avatarOf(f.id); av?.setFighting(true);
          if (f.id === you) local.root.position.set(f.x, 0, f.z);
        }
        if (m.b.id === 'dogeai') getNpc()?.fightAt(m.b.x, m.b.z);
        if (fight.mine) { ctx.closePanels(); banner('FIGHT NIGHT', `${m.a.name} vs ${m.b.name}`); ctx.setFollow(null); }
        else toast(`${m.a.name} vs ${m.b.name} in the octagon! Walk over to watch.`, 5000);
        showHud(true);
        return true;
      }
      case 'fight_round':
        if (!fight || m.id !== fight.id) return true;
        fight.phase = 'live';
        $('#fh-round').textContent = `${fight.ranked ? 'Ranked' : 'Sparring'} · Round ${m.round}`;
        banner(`ROUND ${m.round}`, 'FIGHT!');
        return true;
      case 'fight_state': {
        if (!fight) {                       // joined mid-fight as a spectator
          fight = { id: m.id, a: m.f[0][0], b: m.f[1][0], phase: m.phase, mine: false };
          $('#fh-a-name').textContent = nameOf(fight.a); $('#fh-b-name').textContent = nameOf(fight.b);
          for (const x of m.f) avatarOf(x[0])?.setFighting(true);
          showHud(true);
        }
        if (m.id !== fight.id) return true;
        fight.phase = m.phase;
        $('#fh-time').textContent = m.phase === 'break' ? `Break ${m.left}s` : m.phase === 'intro' ? 'Get ready' : `${Math.floor(m.left / 60)}:${String(m.left % 60).padStart(2, '0')}`;
        for (const [pid, hp, st, a, x, z, ry, sp] of m.f) {
          bars(pid, hp, st);
          $(`#fh-${pid === fight.a ? 'a' : 'b'}-sp`).style.width = `${sp || 0}%`;
          if (pid === you && specialBtn) { specialBtn.disabled = (sp || 0) < 100; specialBtn.classList.toggle('ready', (sp || 0) >= 100); }
          const av = avatarOf(pid);
          if (pid === 'dogeai') getNpc()?.fightAt(x, z, ry);
          if (av && pid !== you && (a === 'block' || a === 'stun' || a === 'dodge')) av.fightAct(a, 200);
        }
        return true;
      }
      case 'fight_act': if (m.by !== you) avatarOf(m.by)?.fightAct(m.move); return true;
      case 'fight_hit': {
        if (!fight) return true;
        const target = avatarOf(m.to);
        if (m.result === 'hit') {
          target?.fightAct('stun', 260); ctx.spark(target);
          if (m.to === you) ctx.shake(m.move === 'special' ? 0.5 : 0.25);
          if (HEAVY.has(m.move)) ctx.hitstop?.(m.move === 'special' ? 140 : 70);
          if (m.move === 'special') banner('MOON KICK!', `${nameOf(m.by)} to the moon`, 1400);
          else if (m.combo >= 3) banner(`COMBO ×${m.combo}`, nameOf(m.by), 900);
        }
        if (m.result === 'blocked' && m.to === you) ctx.shake(0.08);
        floater(m.to, m.result === 'hit' ? `-${m.dmg}` : m.result === 'blocked' ? 'Blocked' : m.result === 'dodged' ? 'Dodged' : 'Miss');
        return true;
      }
      case 'fight_end': {
        if (!fight || m.id !== fight.id) return true;
        const loser = m.winner ? (m.winner === fight.a ? fight.b : fight.a) : null;
        if (m.method === 'ko' && loser) { avatarOf(loser)?.knockout(); ctx.slowmo?.(1400); }
        const title = m.method === 'draw' ? 'DRAW' : m.method === 'void' ? 'NO CONTEST' : m.method === 'ko' ? 'KNOCKOUT!' : 'WINNER';
        banner(title, m.winner ? `${nameOf(m.winner)} wins ${METHOD[m.method]}` : METHOD[m.method] || '', 4000);
        const ended = fight; fight = null; blocking = false;
        setTimeout(() => {
          for (const pid of [ended.a, ended.b]) avatarOf(pid)?.setFighting(false);
          if (ended.b === 'dogeai') getNpc()?.fightAt(null);
          showHud(false);
          if (ended.mine) { const p = local.root.position, d = Math.hypot(p.x - OCTAGON.x, p.z - OCTAGON.z) || 1; p.x = OCTAGON.x + (p.x - OCTAGON.x) / d * (OCTAGON.r + 1); p.z = OCTAGON.z + (p.z - OCTAGON.z) / d * (OCTAGON.r + 1); }
          refresh();
        }, 3500);
        return true;
      }
      case 'fighter': if (m.id === you) refresh(); avatarOf(m.id)?.setTitles?.(m.fight?.champion ? ['fight'] : []); return true;
      case 'fight_cheer': {
        if (!fight || m.id !== fight.id) return true;
        $('#fh-cheers').textContent = `📣 ${m.total}`;
        avatarOf(m.for)?.say('📣', false);
        if (fight.mine) floater(m.for, `${m.by} cheers!`);
        return true;
      }
      default: return false;
    }
  }

  function keydown(e) {
    if (!fight?.mine) return false;
    const k = e.key.toLowerCase();
    if (k === 'i') { setBlock(true); return true; }
    const m = MOVES.find((x) => x.key === (e.key === ' ' ? ' ' : k) && !x.hold);
    if (m) { e.preventDefault(); act(m.move); return true; }
    return false;
  }
  function keyup(e) { if (e.key.toLowerCase() === 'i') setBlock(false); }

  function banner(big, small, ms = 2200) {
    const b = $('#fight-banner'); $('#fb-big').textContent = big; $('#fb-small').textContent = small || '';
    b.classList.remove('hidden'); clearTimeout(banner.t); banner.t = setTimeout(() => b.classList.add('hidden'), ms);
  }
  function floater(pid, text) {
    const av = avatarOf(pid); if (!av) return;
    av.say(text, false); av.bubbleUntil = performance.now() + 700;
  }

  // movement rules: fighters stay in the cage, everyone else outside it
  function cageRule() { return fight?.mine ? 'inside' : 'outside'; }

  refresh();
  return { onEvent, keydown, keyup, challenge, refresh, cageRule, inFight: () => !!fight?.mine, open: () => { refresh(); ctx.openPanel('fightclub'); } };
}
