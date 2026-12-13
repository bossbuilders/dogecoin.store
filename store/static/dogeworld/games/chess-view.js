// Doge Chess board. The server sends the position and, on your turn, every legal move: tap a piece, tap a square.
const GLYPH = { K: '♚', Q: '♛', R: '♜', B: '♝', N: '♞', P: '♟' };
const FILES = 'abcdefgh';

export function mountChess(el, { send, seat }) {
  el.innerHTML = `
    <div class="cv-clock cv-top"><span class="cv-name"></span><b class="cv-time"></b></div>
    <div class="cv-board" role="grid" aria-label="Chess board"></div>
    <div class="cv-clock cv-bottom"><span class="cv-name"></span><b class="cv-time"></b></div>
    <div class="cv-promo hidden" role="dialog" aria-label="Promote pawn"></div>
    <p class="cv-log" aria-live="polite"></p>`;
  const boardEl = el.querySelector('.cv-board');
  const flip = seat === 1;
  const cells = [];
  for (let r = 7; r >= 0; r--) for (let f = 0; f < 8; f++) {
    const rank = flip ? 7 - r : r, file = flip ? 7 - f : f;
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'cv-sq ' + ((rank + file) % 2 ? 'light' : 'dark');
    b.dataset.sq = FILES[file] + (rank + 1);
    b.setAttribute('aria-label', b.dataset.sq);
    boardEl.appendChild(b); cells.push(b);
  }
  let state = null, pick = null, names = [], clockBase = null;
  const bySq = (s) => cells.find((c) => c.dataset.sq === s);

  boardEl.addEventListener('click', (e) => {
    const b = e.target.closest('.cv-sq'); if (!b || !state || !state.moves.length) return;
    const s = b.dataset.sq;
    const targets = pick ? state.moves.filter((m) => m.from === pick && m.to === s) : [];
    if (targets.length) {
      if (targets.length > 1) return promo(pick, s);
      send({ from: pick, to: s }); pick = null; return render();
    }
    pick = state.moves.some((m) => m.from === s) ? s : null;
    render();
  });

  function promo(from, to) {
    const box = el.querySelector('.cv-promo');
    box.innerHTML = '';
    for (const p of 'QRBN') {
      const b = document.createElement('button'); b.type = 'button'; b.className = 'cv-piece ' + (seat === 0 ? 'w' : 'b'); b.textContent = GLYPH[p];
      b.setAttribute('aria-label', { Q: 'Queen', R: 'Rook', B: 'Bishop', N: 'Knight' }[p]);
      b.addEventListener('click', () => { send({ from, to, promo: p }); box.classList.add('hidden'); pick = null; render(); });
      box.appendChild(b);
    }
    box.classList.remove('hidden');
  }

  function render() {
    if (!state) return;
    const check = state.check ? state.board.findIndex((p) => p === (state.turn === 0 ? 'K' : 'k')) : -1;
    const targets = new Set(pick ? state.moves.filter((m) => m.from === pick).map((m) => m.to) : []);
    for (const c of cells) {
      const s = c.dataset.sq, i = (s.charCodeAt(0) - 97) + (Number(s[1]) - 1) * 8, p = state.board[i];
      c.innerHTML = p ? `<span class="cv-piece ${p === p.toUpperCase() ? 'w' : 'b'}">${GLYPH[p.toUpperCase()]}</span>` : '';
      c.classList.toggle('pick', s === pick);
      c.classList.toggle('target', targets.has(s));
      c.classList.toggle('last', !!state.last && (state.last.from === s || state.last.to === s));
      c.classList.toggle('check', i === check);
      c.classList.toggle('mine', state.moves.some((m) => m.from === s));
    }
    el.querySelector('.cv-log').textContent = state.log.length ? 'Moves: ' + state.log.join(' ') : 'White moves first.';
    clocks();
  }

  function clocks() {
    if (!state) return;
    const now = performance.now();
    const left = state.clocks.map((ms, i) => (i === state.turn && !state.over && clockBase ? Math.max(0, ms - (now - clockBase)) : ms));
    const fmt = (ms) => `${Math.floor(ms / 60000)}:${String(Math.floor(ms / 1000) % 60).padStart(2, '0')}`;
    const me = seat >= 0 ? seat : 0, them = 1 - me;
    const top = el.querySelector('.cv-top'), bottom = el.querySelector('.cv-bottom');
    top.querySelector('.cv-name').textContent = (names[them] || '') + (them === 0 ? ' · white' : ' · black');
    bottom.querySelector('.cv-name').textContent = (names[me] || '') + (me === 0 ? ' · white' : ' · black');
    top.querySelector('.cv-time').textContent = fmt(left[them]); bottom.querySelector('.cv-time').textContent = fmt(left[me]);
    top.classList.toggle('on', state.turn === them && !state.over); bottom.classList.toggle('on', state.turn === me && !state.over);
  }
  const timer = setInterval(clocks, 250);

  return {
    names(n) { names = n; },
    update(d) { if (d.error) return; state = d; clockBase = performance.now(); if (pick && !d.moves.some((m) => m.from === pick)) pick = null; render(); },
    status() { if (!state) return ''; return state.over ? '' : state.turn === seat ? (state.check ? 'Check! Your move' : 'Your move') : `${names[state.turn] || 'Opponent'} is thinking…`; },
    leaveLabel: 'Resign',
    leave() { send({ resign: true }); },
    destroy() { clearInterval(timer); el.innerHTML = ''; },
  };
}
