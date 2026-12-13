// Doge Blocks: the falling-block board runs right here on the phone so the controls feel instant.
// The server deals the same pieces to everyone (seed), keeps the official score from the line clears we report,
// and sends us junk rows when a rival clears lines.
const W = 10, H = 20;
const SHAPES = {        // rotation 0; others are computed
  I: [[0, 1], [1, 1], [2, 1], [3, 1]], O: [[1, 0], [2, 0], [1, 1], [2, 1]], T: [[1, 0], [0, 1], [1, 1], [2, 1]],
  S: [[1, 0], [2, 0], [0, 1], [1, 1]], Z: [[0, 0], [1, 0], [1, 1], [2, 1]], J: [[0, 0], [0, 1], [1, 1], [2, 1]], L: [[2, 0], [0, 1], [1, 1], [2, 1]],
};
const ORDER = 'IOTSZJL';
const COLORS = ['', '#f5c542', '#d4af37', '#e8a33d', '#c9b37e', '#b8862b', '#f0d58c', '#a8781f', '#555'];   // 8 = junk
const SIZE = { I: 4, O: 4 };

function mulberry32(a) { return () => { a |= 0; a = (a + 0x6D2B79F5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }

function cellsOf(type, rot) {
  const n = SIZE[type] || 3;
  let c = SHAPES[type].map(([x, y]) => [x, y]);
  if (type === 'O') return c;
  for (let i = 0; i < ((rot % 4) + 4) % 4; i++) c = c.map(([x, y]) => [n - 1 - y, x]);
  return c;
}

export function mountBlocks(el, { send, seat }) {
  el.innerHTML = `
    <div class="bv-wrap">
      <canvas class="bv-board" width="200" height="400" aria-label="Your Doge Blocks board"></canvas>
      <div class="bv-side">
        <div class="bv-stat"><span>Score</span><b class="bv-score">0</b></div>
        <div class="bv-stat"><span>Lines</span><b class="bv-lines">0</b></div>
        <div class="bv-stat"><span>Level</span><b class="bv-level">1</b></div>
        <div class="bv-stat"><span>Next</span><canvas class="bv-next" width="60" height="60"></canvas></div>
        <div class="bv-rival hidden"><span class="bv-rival-name">Rival</span><canvas class="bv-opp" width="60" height="120"></canvas><b class="bv-opp-score">0</b></div>
      </div>
    </div>
    <div class="bv-pad" aria-label="Controls">
      <button type="button" data-k="left" aria-label="Move left">◀</button><button type="button" data-k="rot" aria-label="Rotate">⟳</button>
      <button type="button" data-k="right" aria-label="Move right">▶</button><button type="button" data-k="soft" aria-label="Drop faster">▼</button>
      <button type="button" data-k="hard" aria-label="Drop">⤓</button>
    </div>`;
  const cv = el.querySelector('.bv-board'), g = cv.getContext('2d');
  const nx = el.querySelector('.bv-next').getContext('2d'), opp = el.querySelector('.bv-opp').getContext('2d');
  let rand = null, bag = [], board = new Array(W * H).fill(0), cur = null, next = null, dropAt = 0, soft = false;
  let level = 1, alive = false, junk = 0, lastBoardSent = 0, players = [], frame = 0;

  const take = () => { if (!bag.length) { bag = ORDER.split(''); for (let i = bag.length - 1; i > 0; i--) { const j = Math.floor(rand() * (i + 1)); [bag[i], bag[j]] = [bag[j], bag[i]]; } } return bag.pop(); };
  const fits = (p, dx = 0, dy = 0, rot = p.rot) => cellsOf(p.type, rot).every(([x, y]) => {
    const X = p.x + x + dx, Y = p.y + y + dy;
    return X >= 0 && X < W && Y < H && (Y < 0 || !board[Y * W + X]);
  });
  const gravity = () => Math.max(60, 800 - (level - 1) * 65);

  function spawn() {
    if (junk) { addJunk(junk); junk = 0; }
    cur = { type: next || take(), rot: 0, x: 3, y: -1 }; next = take();
    if (!fits(cur)) { cur.y = -2; if (!fits(cur)) return topout(); }
    dropAt = performance.now() + gravity();
    drawNext();
  }

  function addJunk(n) {
    const hole = junkHole;
    for (let i = 0; i < n; i++) {
      if (board.slice(0, W).some(Boolean)) return topout();
      board = board.slice(W).concat(Array.from({ length: W }, (_, c) => (c === hole ? 0 : 8)));
    }
    sendBoard(true);
  }
  let junkHole = 0;

  function lock() {
    for (const [x, y] of cellsOf(cur.type, cur.rot)) {
      const Y = cur.y + y;
      if (Y < 0) return topout();
      board[Y * W + cur.x + x] = 1 + ORDER.indexOf(cur.type);
    }
    let n = 0;
    for (let r = H - 1; r >= 0; r--) {
      if (board.slice(r * W, r * W + W).every(Boolean)) { board.splice(r * W, W); board.unshift(...new Array(W).fill(0)); n++; r++; }
    }
    if (n) send({ ev: 'lines', n });
    sendBoard(true);
    spawn();
  }

  function sendBoard(force) {
    const now = performance.now();
    if (!force && now - lastBoardSent < 250) return;
    lastBoardSent = now;
    send({ ev: 'board', cells: board.map((v) => Math.min(8, v)).join('') });
  }

  function topout() { if (!alive) return; alive = false; cur = null; send({ ev: 'topout' }); draw(); }

  function move(k) {
    if (!alive || !cur) return;
    if (k === 'left' && fits(cur, -1)) cur.x--;
    else if (k === 'right' && fits(cur, 1)) cur.x++;
    else if (k === 'rot') { for (const dx of [0, -1, 1, -2, 2]) if (fits(cur, dx, 0, cur.rot + 1)) { cur.x += dx; cur.rot++; break; } }
    else if (k === 'down') { if (fits(cur, 0, 1)) { cur.y++; dropAt = performance.now() + gravity(); } else lock(); }
    else if (k === 'hard') { while (fits(cur, 0, 1)) cur.y++; lock(); }
    draw();
  }

  // touch: tap buttons; hold ◀ ▶ ▼ to repeat
  let hold = null;
  el.querySelector('.bv-pad').addEventListener('pointerdown', (e) => {
    const k = e.target.closest('button')?.dataset.k; if (!k) return;
    e.preventDefault();
    if (k === 'soft') { soft = true; return; }
    move(k);
    if (k === 'left' || k === 'right') { clearInterval(hold); const t0 = setTimeout(() => { hold = setInterval(() => move(k), 70); }, 180); hold = t0; }
  });
  const stop = () => { soft = false; clearInterval(hold); clearTimeout(hold); };
  for (const ev of ['pointerup', 'pointercancel', 'pointerleave']) el.querySelector('.bv-pad').addEventListener(ev, stop);

  function loop() {
    frame = requestAnimationFrame(loop);
    if (!alive || !cur) return;
    const now = performance.now();
    if (now >= dropAt || (soft && now >= dropAt - gravity() + 45)) { move('down'); }
    sendBoard(false);
  }

  function drawCell(ctx, x, y, v, s) {
    if (!v) return;
    ctx.fillStyle = COLORS[v]; ctx.fillRect(x * s + 1, y * s + 1, s - 2, s - 2);
    if (s >= 14 && v !== 8) { ctx.fillStyle = 'rgba(0,0,0,.35)'; ctx.font = `bold ${Math.floor(s * 0.6)}px sans-serif`; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillText('Ð', x * s + s / 2, y * s + s / 2 + 1); }
  }

  function draw() {
    g.fillStyle = '#0b0b0b'; g.fillRect(0, 0, cv.width, cv.height);
    g.strokeStyle = '#1d1d1d';
    for (let x = 0; x <= W; x++) { g.beginPath(); g.moveTo(x * 20, 0); g.lineTo(x * 20, 400); g.stroke(); }
    for (let i = 0; i < W * H; i++) drawCell(g, i % W, Math.floor(i / W), board[i], 20);
    if (cur) {
      let gy = 0; while (fits(cur, 0, gy + 1)) gy++;
      g.globalAlpha = 0.25; for (const [x, y] of cellsOf(cur.type, cur.rot)) drawCell(g, cur.x + x, cur.y + y + gy, 1 + ORDER.indexOf(cur.type), 20);
      g.globalAlpha = 1; for (const [x, y] of cellsOf(cur.type, cur.rot)) if (cur.y + y >= 0) drawCell(g, cur.x + x, cur.y + y, 1 + ORDER.indexOf(cur.type), 20);
    }
    if (!alive) { g.fillStyle = 'rgba(0,0,0,.6)'; g.fillRect(0, 160, 200, 80); g.fillStyle = '#f5c542'; g.font = 'bold 22px sans-serif'; g.textAlign = 'center'; g.fillText('Topped out', 100, 207); }
  }

  function drawNext() {
    nx.clearRect(0, 0, 60, 60);
    if (next) for (const [x, y] of cellsOf(next, 0)) drawCell(nx, x + 0.5, y + 0.8, 1 + ORDER.indexOf(next), 13);
  }

  function drawOpp(cells) {
    opp.fillStyle = '#0b0b0b'; opp.fillRect(0, 0, 60, 120);
    for (let i = 0; i < cells.length; i++) drawCell(opp, i % W, Math.floor(i / W), Number(cells[i]), 6);
  }

  function onKey(e) {
    const k = { ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'rot', ArrowDown: 'down', ' ': 'hard', x: 'rot' }[e.key];
    if (!k) return false;
    e.preventDefault(); move(k); return true;
  }

  const rivalSeat = () => (seat < 0 ? 1 : players.findIndex((_, i) => i !== seat));
  const mainSeat = () => (seat < 0 ? 0 : seat);
  function stats(p) {
    if (!p) return;
    el.querySelector('.bv-score').textContent = p.score.toLocaleString(); el.querySelector('.bv-lines').textContent = p.lines; el.querySelector('.bv-level').textContent = p.level;
    level = p.level;
  }

  loop();
  return {
    names() {},
    update(d) {
      if (d.ev === 'junk') { junk += d.n; junkHole = d.hole; return; }
      if (d.ev === 'board') { if (d.seat === rivalSeat()) drawOpp(d.cells); else if (seat < 0 && d.seat === 0) { board = d.cells.split('').map(Number); draw(); } return; }
      if (d.ev === 'score') {
        if (players[d.seat]) Object.assign(players[d.seat], { score: d.score, lines: d.lines, level: d.level });
        if (d.seat === mainSeat()) stats(players[d.seat]); else el.querySelector('.bv-opp-score').textContent = d.score.toLocaleString();
        return;
      }
      if (d.ev === 'out') { if (players[d.seat]) players[d.seat].out = true; return; }
      if (!d.players) return;
      players = d.players;
      if (!rand && d.seed != null && seat >= 0) { rand = mulberry32(d.seed); alive = true; spawn(); }
      if (seat < 0 && players[0]) board = players[0].board.split('').map(Number);
      stats(players[mainSeat()]);
      const r = rivalSeat();
      el.querySelector('.bv-rival').classList.toggle('hidden', !d.versus);
      if (d.versus && players[r]) { el.querySelector('.bv-rival-name').textContent = players[r].name; el.querySelector('.bv-opp-score').textContent = players[r].score.toLocaleString(); drawOpp(players[r].board); }
      if (d.over) { alive = false; draw(); }
      draw();
    },
    status() { return alive ? '' : 'Game over'; },
    keydown: onKey,
    leaveLabel: 'Quit',
    leave() { if (alive) topout(); else send({ ev: 'topout' }); },
    destroy() { cancelAnimationFrame(frame); clearInterval(hold); el.innerHTML = ''; },
  };
}
