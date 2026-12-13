// Doge Poker table. Free table chips only: they can't be bought, kept or cashed out.
const SUIT = { s: '♠', h: '♥', d: '♦', c: '♣' };
const RANK = (r) => (r === 'T' ? '10' : r);

function card(c, big = false) {
  if (!c) return '';
  if (c === '??') return `<span class="pc back${big ? ' big' : ''}" aria-label="Hidden card">Ð</span>`;
  const red = c[1] === 'h' || c[1] === 'd';
  return `<span class="pc${red ? ' red' : ''}${big ? ' big' : ''}" aria-label="${RANK(c[0])} of ${{ s: 'spades', h: 'hearts', d: 'diamonds', c: 'clubs' }[c[1]]}">${RANK(c[0])}<i>${SUIT[c[1]]}</i></span>`;
}

export function mountPoker(el, { send, seat }) {
  el.innerHTML = `
    <div class="pv-table">
      <div class="pv-seats"></div>
      <div class="pv-mid"><div class="pv-board"></div><div class="pv-pot"></div><div class="pv-last" aria-live="polite"></div></div>
    </div>
    <div class="pv-me"><div class="pv-hand"></div><div class="pv-info"></div></div>
    <div class="pv-timer"><i></i></div>
    <div class="pv-actions">
      <button type="button" data-a="fold">Fold</button>
      <button type="button" data-a="check">Check</button>
      <button type="button" data-a="call">Call</button>
      <div class="pv-raise"><input type="range" min="0" max="0" step="1" aria-label="Raise to"><button type="button" data-a="raise">Raise</button></div>
      <button type="button" data-a="allin">All in</button>
    </div>
    <p class="dw-note pv-note">Free table chips: no cash value, nothing to buy. Last Shiba with chips wins the table.</p>`;
  let s = null, deadlineAt = 0, total = 25000;
  const $ = (q) => el.querySelector(q);
  const slider = $('.pv-raise input');

  el.querySelector('.pv-actions').addEventListener('click', (e) => {
    const a = e.target.closest('button')?.dataset.a; if (!a || !s?.legal) return;
    if (a === 'raise') send({ a, to: Number(slider.value) }); else send({ a });
  });
  slider.addEventListener('input', () => { $('[data-a=raise]').textContent = `${s?.legal && s.seats.every((x) => x.bet === 0) ? 'Bet' : 'Raise to'} ${slider.value}`; });

  function render() {
    if (!s) return;
    const n = s.seats.length, me = seat >= 0 ? seat : 0;
    $('.pv-seats').innerHTML = s.seats.map((x, i) => {
      if (i === seat) return '';
      return `<div class="pv-seat${i === s.toAct ? ' on' : ''}${x.folded ? ' folded' : ''}${x.out ? ' out' : ''}" data-i="${i}">
        <b>${esc(x.name)}${i === s.button ? ' <span class="pv-btn">D</span>' : ''}</b>
        <span>${x.out ? 'Out' : x.allin ? 'All in' : x.chips.toLocaleString()}</span>
        <div class="pv-cards">${x.cards.map((c) => card(c)).join('')}</div>
        ${x.bet ? `<em>${x.bet}</em>` : ''}</div>`;
    }).join('');
    for (const d of el.querySelectorAll('.pv-seat')) {        // place seats round the table (CSSOM, allowed by the page's CSP)
      const pos = (Number(d.dataset.i) - me + n) % n, ang = Math.PI / 2 + (pos / n) * Math.PI * 2;
      d.style.left = `${50 + Math.cos(ang) * 44}%`; d.style.top = `${50 + Math.sin(ang) * 40}%`;
    }
    $('.pv-board').innerHTML = s.board.map((c) => card(c)).join('') || '<span class="dw-note">Hand ' + s.hand + ' · blinds ' + s.blinds.join('/') + '</span>';
    $('.pv-pot').textContent = s.pot ? `Pot ${s.pot.toLocaleString()}` : '';
    $('.pv-last').textContent = s.last || '';
    const mine = s.seats[seat];
    $('.pv-hand').innerHTML = mine ? mine.cards.map((c) => card(c, true)).join('') : '';
    $('.pv-info').innerHTML = mine ? `<b>${mine.out ? 'Out' : mine.chips.toLocaleString() + ' chips'}</b>${mine.bet ? ` · bet ${mine.bet}` : ''}${seat === s.button ? ' · dealer' : ''}` : 'Watching';
    const L = s.legal;
    $('.pv-actions').classList.toggle('hidden', !L);
    if (L) {
      $('[data-a=check]').classList.toggle('hidden', !L.canCheck);
      $('[data-a=call]').classList.toggle('hidden', L.canCheck);
      $('[data-a=call]').textContent = `Call ${L.toCall}`;
      $('.pv-raise').classList.toggle('hidden', !L.canRaise || L.minTo >= L.maxTo);
      $('[data-a=allin]').classList.toggle('hidden', !L.canRaise);
      slider.min = L.minTo; slider.max = L.maxTo; slider.step = Math.max(1, s.blinds[0]);
      if (Number(slider.value) < L.minTo || Number(slider.value) > L.maxTo) slider.value = L.minTo;
      slider.dispatchEvent(new Event('input'));
    }
    deadlineAt = performance.now() + (s.actIn || 0); total = Math.max(1, s.actIn || 1);
  }

  const timer = setInterval(() => {
    const left = Math.max(0, deadlineAt - performance.now());
    $('.pv-timer i').style.width = s && s.toAct >= 0 ? `${(left / 25000) * 100}%` : '0%';
    $('.pv-timer').classList.toggle('mine', !!s?.legal);
  }, 200);

  return {
    names() {},
    update(d) { s = d; render(); },
    status() { if (!s) return ''; if (s.over) return ''; if (s.legal) return 'Your turn'; return s.toAct >= 0 ? `${s.seats[s.toAct].name} to act` : 'Next hand…'; },
    leaveLabel: 'Leave table',
    leave() { send({ a: 'fold' }); },
    destroy() { clearInterval(timer); el.innerHTML = ''; },
  };
}

function esc(t) { return String(t).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }
