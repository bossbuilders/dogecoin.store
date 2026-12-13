// Doge Arcade: the games hub (every game the store has switched on), challenges, poker-style tables,
// the full-screen game view, and the Game Pass entry count. Game boards live in ./games/*.js.
import { mountChess } from './games/chess-view.js';
import { mountBlocks } from './games/blocks-view.js';
import { mountPoker } from './games/poker-view.js';

const VIEWS = { chess: mountChess, blocks: mountBlocks, poker: mountPoker };

export function createGamesUI(ctx) {
  const { $, api, toast } = ctx;
  let data = null, tables = { tables: [], lobby: [] }, myTable = null, view = null, match = null, leaveArmed = 0;
  const send = (m) => ctx.getLive()?.send(m);
  const gameName = (k) => data?.games.find((g) => g.key === k)?.name || k;
  const esc = (t) => String(t).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  async function refresh() {
    try { data = await api('/dogeworld/api/games'); } catch { data = data || { games: [], entries: 0 }; }
    render();
  }

  function render() {
    if (!data) return;
    $('#gm-entries').textContent = `${data.entries || 0} Game Pass entr${data.entries === 1 ? 'y' : 'ies'} · 1 per ranked match, any game`;
    const pass = $('#gm-pass'); pass.classList.toggle('hidden', !data.pass_url); if (data.pass_url) pass.href = data.pass_url;
    const list = $('#gm-list'); list.innerHTML = '';
    for (const g of data.games) {
      const card = document.createElement('div'); card.className = 'gm-card';
      const me = g.me;
      const rec = !me ? '' : g.board === 'score' ? `Best ${me.best_score.toLocaleString()}` : `${me.wins}W · ${me.losses}L · rating ${me.rating}`;
      card.innerHTML = `<div class="gm-head"><b>${esc(g.name)}</b>${me?.champion ? '<span class="gm-champ">Champion</span>' : ''}</div>
        <p class="dw-note">${esc(g.tagline)}</p><p class="gm-rec">${rec}</p><div class="gm-actions"></div>
        <details><summary>Leaderboard</summary><ol class="fc-board">${g.leaderboard.map((r) => `<li><span>${r.champion ? '👑 ' : ''}${esc(r.name)}</span><span>${g.board === 'score' ? r.score.toLocaleString() : r.rating}</span></li>`).join('') || '<li class="dw-note">No ranked results yet.</li>'}</ol></details>`;
      const acts = card.querySelector('.gm-actions');
      const btn = (label, fn, gold) => { const b = document.createElement('button'); b.type = 'button'; b.className = 'dw-btn' + (gold ? ' dw-gold' : ''); b.textContent = label; b.addEventListener('click', fn); acts.appendChild(b); };
      if (g.key === 'fight') btn('Open the Fight Club', () => ctx.openFight(), true);
      else if (!VIEWS[g.key]) btn('Coming soon', () => {});
      else if (g.max > 2) {
        btn('Play with DogeAI (free)', () => play(g.key, 'dogeai', false, 3), true);
        btn('Open a table', () => { send({ t: 'arcade_table_open', game: g.key }) || offline(); });
        if (g.ranked) btn('Open a ranked table', () => { send({ t: 'arcade_table_open', game: g.key, ranked: true }) || offline(); });
      } else {
        if (g.min <= 1) btn('Play solo', () => play(g.key, 'solo', false), true);
        btn('Play DogeAI (free)', () => play(g.key, 'dogeai', false), g.min > 1);
        btn('Challenge a player', () => pickPlayer(g));
      }
      list.appendChild(card);
    }
    renderTables();
  }

  function renderTables() {
    const box = $('#gm-tables'); if (!box) return;
    const mine = tables.lobby.find((l) => l.id === myTable);
    const me = ctx.myPid();
    let html = '';
    if (mine) {
      const host = mine.host === me;
      html += `<div class="gm-card gm-mine"><b>Your ${esc(gameName(mine.game))} table${mine.ranked ? ' · ranked' : ''}</b><p>${mine.names.map(esc).join(', ')} (${mine.names.length}/${mine.max})</p>
        <div class="gm-actions">${host ? `${mine.ranked ? '' : '<button type="button" class="dw-btn" data-t="bot">Add DogeAI</button>'}<button type="button" class="dw-btn dw-gold" data-t="start">Deal</button>` : '<span class="dw-note">Waiting for the host to deal…</span>'}<button type="button" class="dw-btn" data-t="leave">Leave table</button></div></div>`;
    }
    const open = tables.lobby.filter((l) => l.id !== myTable);
    if (open.length) html += '<h3>Open tables</h3>' + open.map((l) => `<div class="gm-row"><span>${esc(gameName(l.game))}${l.ranked ? ' · ranked' : ''} · ${l.names.map(esc).join(', ')} (${l.names.length}/${l.max})</span><button type="button" class="dw-btn" data-join="${l.id}">Sit down</button></div>`).join('');
    if (tables.tables.length) html += '<h3>Playing now</h3>' + tables.tables.map((t) => `<div class="gm-row"><span>${esc(gameName(t.game))}${t.ranked ? ' · ranked' : ''} · ${t.names.map(esc).join(' vs ')}</span><button type="button" class="dw-btn" data-watch="${t.id}">Watch</button></div>`).join('');
    box.innerHTML = html;
  }

  $('#panel-games').addEventListener('click', (e) => {
    const b = e.target.closest('button'); if (!b) return;
    if (b.dataset.t === 'bot') send({ t: 'arcade_table_bot' });
    else if (b.dataset.t === 'start') send({ t: 'arcade_table_start' });
    else if (b.dataset.t === 'leave') { send({ t: 'arcade_table_leave' }); myTable = null; renderTables(); }
    else if (b.dataset.join) { if (send({ t: 'arcade_table_join', table: b.dataset.join })) myTable = b.dataset.join; else offline(); }
    else if (b.dataset.watch) { send({ t: 'arcade_watch', id: b.dataset.watch }); }
  });

  const offline = () => toast('Live play is offline right now.');

  function play(game, vs, ranked, bots) {
    if (ranked && (data?.entries || 0) < 1) { toast('Ranked matches use a Game Pass entry. Casual play is free.'); return; }
    if (!send({ t: 'arcade_play', game, vs, ranked, bots })) offline();
    else { toast('Starting…', 1500); ctx.closePanels(); }
  }

  function pickPlayer(g) {
    const players = ctx.players();
    const box = $('#gm-pick');
    if (!players.length) { toast('Nobody else is here right now. Play DogeAI, or invite a friend to DogeWorld!'); return; }
    box.innerHTML = `<p><b>${esc(g.name)}</b>: who do you want to play?</p>` + players.map((p) => `<div class="gm-row"><span>${esc(p.name)}${p.playing ? ' · playing' : ''}</span>
      <span><button type="button" class="dw-btn" data-vs="${p.id}" data-r="0">Casual</button>${g.ranked ? `<button type="button" class="dw-btn dw-gold" data-vs="${p.id}" data-r="1">Ranked</button>` : ''}</span></div>`).join('')
      + '<button type="button" class="dw-btn" data-x>Cancel</button>';
    box.classList.remove('hidden');
    box.onclick = (e) => {
      const b = e.target.closest('button'); if (!b) return;
      box.classList.add('hidden');
      if (b.dataset.vs) play(g.key, b.dataset.vs, b.dataset.r === '1');
    };
  }

  function challenge(pid) {               // from a player's card: pick a two-player game
    if (!data) { refresh().then(() => challenge(pid)); return; }
    const games = data.games.filter((g) => VIEWS[g.key] && g.max === 2);
    if (!games.length) { toast('No games are open right now.'); return; }
    const box = $('#gm-pick');
    box.innerHTML = '<p><b>Play a game</b></p>' + games.map((g) => `<div class="gm-row"><span>${esc(g.name)}</span><span><button type="button" class="dw-btn" data-g="${g.key}" data-r="0">Casual</button>${g.ranked ? `<button type="button" class="dw-btn dw-gold" data-g="${g.key}" data-r="1">Ranked</button>` : ''}</span></div>`).join('')
      + '<button type="button" class="dw-btn" data-x>Cancel</button>';
    box.classList.remove('hidden');
    box.onclick = (e) => {
      const b = e.target.closest('button'); if (!b) return;
      box.classList.add('hidden');
      if (b.dataset.g) play(b.dataset.g, pid, b.dataset.r === '1');
    };
  }

  // ---------- full-screen game view ----------
  function openView(m, watching) {
    closeView();
    match = { id: m.id, game: m.game, seat: watching ? -1 : m.seat, names: m.names || [], ranked: m.ranked, watching };
    const mount = VIEWS[m.game]; if (!mount) return;
    $('#game-view').classList.remove('hidden');
    document.body.classList.add('dw-gaming');
    $('#gv-title').textContent = `${gameName(m.game)}${m.ranked ? ' · ranked' : ''}`;
    $('#gv-sub').textContent = match.names.join(' vs ');
    view = mount($('#gv-body'), { seat: match.seat, send: (data) => send({ t: 'arcade_act', data }) });
    view.names?.(match.names);
    $('#gv-leave').textContent = watching ? 'Stop watching' : view.leaveLabel || 'Leave';
    $('#gv-result').classList.add('hidden');
    ctx.closePanels();
  }

  function closeView() {
    if (view) view.destroy();
    view = null; match = null;
    $('#game-view').classList.add('hidden');
    document.body.classList.remove('dw-gaming');
  }

  $('#gv-leave').addEventListener('click', () => {
    if (!match) return closeView();
    if (match.watching) { send({ t: 'arcade_unwatch', id: match.id }); return closeView(); }
    if (match.done) return closeView();
    if (Date.now() - leaveArmed > 3000) { leaveArmed = Date.now(); $('#gv-leave').textContent = 'Tap again to confirm'; return; }
    send({ t: 'arcade_leave' });
  });
  $('#gv-close').addEventListener('click', () => { closeView(); refresh(); });

  function status() {
    if (!view || !match || match.done) return;
    $('#gv-status').textContent = view.status?.() || '';
  }
  setInterval(status, 300);

  function onEvent(m) {
    switch (m.t) {
      case 'arcade_tables': tables = m; if (myTable && !m.lobby.some((l) => l.id === myTable)) myTable = null;
        { const mine = m.lobby.find((l) => l.host === ctx.myPid()); if (mine) myTable = mine.id; } renderTables(); return true;
      case 'arcade_table_closed': myTable = null; toast('The table closed.'); renderTables(); return true;
      case 'arcade_invite': {
        $('#gi-text').textContent = `${m.name} challenges you to ${m.ranked ? 'a ranked game of' : ''} ${gameName(m.game)}${m.ranked ? ' (uses 1 Game Pass entry)' : ''}!`;
        const box = $('#game-invite'); box.classList.remove('hidden'); box.dataset.invite = m.invite;
        clearTimeout(box._t); box._t = setTimeout(() => box.classList.add('hidden'), 20000);
        return true;
      }
      case 'arcade_invited': toast(`Challenge sent to ${m.name}.`); return true;
      case 'arcade_declined': toast(`${m.name} said not now.`); return true;
      case 'arcade_start': myTable = null; if (m.entries != null && data) data.entries = m.entries; openView(m, false); ctx.onPlaying?.(true); return true;
      case 'arcade_watching': openView({ id: m.id, game: m.game, names: m.names }, true); return true;
      case 'arcade_state': if (match && m.id === match.id && view) view.update(m.data); return true;
      case 'arcade_end': {
        if (!match || m.id !== match.id) return true;
        match.done = true; ctx.onPlaying?.(false);
        const order = Object.entries(m.places || {}).sort((a, b) => a[1] - b[1]);
        const mine = m.places?.[match.seat];
        const won = mine === 1 && order.filter(([, p]) => p === 1).length === 1;
        const drew = mine === 1 && !won;
        const solo = (m.names || []).length === 1;
        const big = solo ? 'Game over' : match.watching ? `${m.names[order[0]?.[0]] || ''} wins` : m.method === 'void' ? 'No contest' : won ? 'You win!' : drew ? 'Draw' : m.method === 'score' ? 'Game over' : 'You lost';
        const how = { checkmate: 'by checkmate', resign: 'by resignation', timeout: 'on time', stalemate: 'by stalemate', draw: 'by repetition or the 50-move rule',
                      topout: 'last one standing', bust: 'last Shiba with chips', score: m.scores ? `Score ${Number(m.scores[match.seat] || 0).toLocaleString()}` : '', points: 'on points' }[m.method] || '';
        $('#gv-result-big').textContent = big;
        $('#gv-result-small').textContent = [how, m.ranked ? 'Ranked: your rating is updated.' : ''].filter(Boolean).join(' · ');
        $('#gv-result').classList.remove('hidden');
        $('#gv-leave').textContent = 'Close';
        $('#gv-status').textContent = '';
        return true;
      }
      case 'arcade_card': refresh(); return true;
      case 'arcade_left': if (match && m.id === match.id) { closeView(); ctx.onPlaying?.(false); toast('You left the game.'); } return true;
      default: return false;
    }
  }

  $('#game-invite').addEventListener('click', (e) => {
    const a = e.target.dataset.inv; if (!a) return;
    const box = $('#game-invite'); box.classList.add('hidden');
    send({ t: a === 'accept' ? 'arcade_accept' : 'arcade_decline', invite: box.dataset.invite });
  });

  return {
    open: () => { refresh(); ctx.openPanel('games'); },
    refresh, onEvent, challenge,
    keydown: (e) => !!(view && view.keydown?.(e)),
    active: () => !!(match && !match.done),
  };
}
