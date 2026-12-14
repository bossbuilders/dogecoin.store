// Drop pages: countdown, and land parcels placed on the map grid (positions from data attributes; no inline styles).
(function () {
  document.querySelectorAll('.land-grid .lc').forEach(function (c) { c.style.gridColumn = c.dataset.x; c.style.gridRow = c.dataset.y; });
  var g = document.querySelector('.land-grid'); if (g) g.style.gridTemplateColumns = 'repeat(' + (+g.dataset.w || 1) + ', 1fr)';
  var el = document.getElementById('drop-clock'); if (!el) return;
  var starts = +el.dataset.starts, ends = +el.dataset.ends || 0;
  function fmt(s) { var d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
    return (d ? d + 'd ' : '') + (d || h ? h + 'h ' : '') + m + 'm ' + (d ? '' : x + 's'); }
  function tick() {
    var now = Math.floor(Date.now() / 1000);
    if (now < starts) { el.textContent = fmt(starts - now); return; }
    if (ends && now < ends) { el.textContent = fmt(ends - now); document.getElementById('drop-clock-label').textContent = 'left'; return; }
    if (now - starts < 3) location.reload();
  }
  tick(); setInterval(tick, 1000);
})();
