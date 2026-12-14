// Studio: pixel editor for trait layers, and the generator that combines them into unique pieces.
// Everything is drawn in the browser; layers and pieces are saved to the store as small PNGs.
(function () {
  var root = document.getElementById('studio'); if (!root) return;
  var $ = function (s) { return document.querySelector(s); };
  var N = +root.dataset.size, PID = root.dataset.pid;
  var csrf = (document.querySelector('#studio input[name=_csrf]') || {}).value || '';
  var layers = [];        // [{name, optional, traits: [{name, weight, px: Uint8ClampedArray(N*N*4)}]}]
  var cur = null;          // {l, t}
  var tool = 'pen', drawing = false, dirty = false, generated = [];
  var cv = $('#st-cv'), cx = cv.getContext('2d'); cx.imageSmoothingEnabled = false;
  var CELL = cv.width / N;

  // ---------- helpers ----------
  function blank() { return new Uint8ClampedArray(N * N * 4); }
  function toCanvas(px) { var c = document.createElement('canvas'); c.width = c.height = N; c.getContext('2d').putImageData(new ImageData(px, N, N), 0, 0); return c; }
  function toPng(px) { return toCanvas(px).toDataURL('image/png'); }
  function fromImage(img) {
    var c = document.createElement('canvas'); c.width = c.height = N; var g = c.getContext('2d'); g.imageSmoothingEnabled = false;
    var s = Math.min(img.width, img.height); g.drawImage(img, (img.width - s) / 2, (img.height - s) / 2, s, s, 0, 0, N, N);
    return new Uint8ClampedArray(g.getImageData(0, 0, N, N).data);
  }
  function loadPng(src) { return new Promise(function (ok) { var i = new Image(); i.onload = function () { ok(fromImage(i)); }; i.onerror = function () { ok(blank()); }; i.src = src; }); }
  function hex(r, g, b) { return '#' + [r, g, b].map(function (v) { return v.toString(16).padStart(2, '0'); }).join(''); }
  function rgb(h) { return [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)]; }
  function say(t) { $('#st-msg').textContent = t; }
  function api(path, body) {
    return fetch('/studio/api/' + PID + path, { method: body ? 'POST' : 'GET', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf }, body: body ? JSON.stringify(body) : undefined })
      .then(function (r) { return r.json().then(function (j) { if (!r.ok || !j.ok) throw new Error(j.error || 'Something went wrong.'); return j; }); });
  }

  // ---------- drawing ----------
  function trait() { return cur && layers[cur.l] && layers[cur.l].traits[cur.t]; }
  function render() {
    cx.clearRect(0, 0, cv.width, cv.height);
    for (var y = 0; y < N; y++) for (var x = 0; x < N; x++) { cx.fillStyle = (x + y) % 2 ? '#1d1d1d' : '#262626'; cx.fillRect(x * CELL, y * CELL, CELL, CELL); }
    if (cur && $('#st-onion').checked) {
      cx.globalAlpha = 0.35;
      for (var l = 0; l < cur.l; l++) { var t0 = layers[l].traits[0]; if (t0) cx.drawImage(toCanvas(t0.px), 0, 0, cv.width, cv.height); }
      cx.globalAlpha = 1;
    }
    var t = trait(); if (t) cx.drawImage(toCanvas(t.px), 0, 0, cv.width, cv.height);
    if (CELL >= 8) { cx.strokeStyle = 'rgba(255,255,255,.05)'; for (var i = 0; i <= N; i++) { cx.beginPath(); cx.moveTo(i * CELL, 0); cx.lineTo(i * CELL, cv.height); cx.moveTo(0, i * CELL); cx.lineTo(cv.width, i * CELL); cx.stroke(); } }
  }
  function cell(e) {
    var r = cv.getBoundingClientRect(), p = e.touches ? e.touches[0] : e;
    return [Math.floor((p.clientX - r.left) / r.width * N), Math.floor((p.clientY - r.top) / r.height * N)];
  }
  function paint(x, y) {
    var t = trait(); if (!t || x < 0 || y < 0 || x >= N || y >= N) return;
    var i = (y * N + x) * 4, px = t.px;
    if (tool === 'pick') { if (px[i + 3]) { $('#st-color').value = hex(px[i], px[i + 1], px[i + 2]); } tool = 'pen'; tools(); return; }
    if (tool === 'fill') { fill(t.px, x, y); }
    else if (tool === 'erase') { px[i + 3] = 0; }
    else { var c = rgb($('#st-color').value); px[i] = c[0]; px[i + 1] = c[1]; px[i + 2] = c[2]; px[i + 3] = 255; }
    dirty = true; render(); thumbs();
  }
  function fill(px, x, y) {
    var i0 = (y * N + x) * 4, want = [px[i0], px[i0 + 1], px[i0 + 2], px[i0 + 3]], c = rgb($('#st-color').value);
    if (want[3] && want[0] === c[0] && want[1] === c[1] && want[2] === c[2]) return;
    var stack = [[x, y]], seen = new Uint8Array(N * N);
    while (stack.length) {
      var p = stack.pop(), k = p[1] * N + p[0], i = k * 4;
      if (p[0] < 0 || p[1] < 0 || p[0] >= N || p[1] >= N || seen[k]) continue; seen[k] = 1;
      if (px[i] !== want[0] || px[i + 1] !== want[1] || px[i + 2] !== want[2] || px[i + 3] !== want[3]) continue;
      px[i] = c[0]; px[i + 1] = c[1]; px[i + 2] = c[2]; px[i + 3] = 255;
      stack.push([p[0] + 1, p[1]], [p[0] - 1, p[1]], [p[0], p[1] + 1], [p[0], p[1] - 1]);
    }
  }
  cv.addEventListener('pointerdown', function (e) { drawing = true; cv.setPointerCapture(e.pointerId); var c = cell(e); paint(c[0], c[1]); });
  cv.addEventListener('pointermove', function (e) { if (drawing && (tool === 'pen' || tool === 'erase')) { var c = cell(e); paint(c[0], c[1]); } });
  cv.addEventListener('pointerup', function () { drawing = false; swatches(); });
  cv.style.touchAction = 'none';
  function tools() { document.querySelectorAll('[data-tool]').forEach(function (b) { b.classList.toggle('on', b.dataset.tool === tool); }); }
  document.querySelectorAll('[data-tool]').forEach(function (b) { b.addEventListener('click', function () { tool = b.dataset.tool; tools(); }); });
  $('#st-onion').addEventListener('change', render);
  function swatches() {
    var seen = {}, out = [];
    layers.forEach(function (L) { L.traits.forEach(function (t) { for (var i = 0; i < t.px.length && out.length < 24; i += 4) if (t.px[i + 3]) { var h = hex(t.px[i], t.px[i + 1], t.px[i + 2]); if (!seen[h]) { seen[h] = 1; out.push(h); } } }); });
    var host = $('#st-swatches'); host.textContent = '';
    out.forEach(function (h) { var b = document.createElement('button'); b.type = 'button'; b.className = 'st-sw'; b.title = h; b.setAttribute('aria-label', h);
      b.style.background = h; b.addEventListener('click', function () { $('#st-color').value = h; tool = 'pen'; tools(); }); host.appendChild(b); });
  }

  // ---------- layers and traits ----------
  function thumbs() {
    var host = $('#st-layer-list'); host.textContent = '';
    layers.forEach(function (L, li) {
      var box = document.createElement('div'); box.className = 'st-layer';
      var head = document.createElement('div'); head.className = 'st-row';
      var nm = document.createElement('input'); nm.value = L.name; nm.maxLength = 40; nm.setAttribute('aria-label', 'Layer name');
      nm.addEventListener('change', function () { L.name = nm.value; dirty = true; });
      var opt = document.createElement('label'); opt.className = 'small'; var oc = document.createElement('input'); oc.type = 'checkbox'; oc.checked = !!L.optional;
      oc.addEventListener('change', function () { L.optional = oc.checked ? 1 : 0; dirty = true; }); opt.append(oc, ' optional');
      var up = document.createElement('button'); up.type = 'button'; up.className = 'btn sm ghost'; up.textContent = '↑'; up.setAttribute('aria-label', 'Move layer up');
      up.addEventListener('click', function () { if (li < layers.length - 1) { layers.splice(li, 2, layers[li + 1], layers[li]); dirty = true; cur = null; thumbs(); render(); } });
      var del = document.createElement('button'); del.type = 'button'; del.className = 'btn sm ghost'; del.textContent = '×'; del.setAttribute('aria-label', 'Delete layer');
      del.addEventListener('click', function () { if (confirm('Delete layer “' + L.name + '” and its traits?')) { layers.splice(li, 1); cur = null; dirty = true; thumbs(); render(); } });
      head.append(nm, opt, up, del); box.appendChild(head);
      var row = document.createElement('div'); row.className = 'st-traits';
      L.traits.forEach(function (t, ti) {
        var b = document.createElement('button'); b.type = 'button'; b.className = 'st-trait' + (cur && cur.l === li && cur.t === ti ? ' on' : '');
        b.title = t.name + ' (' + t.weight + ')'; b.appendChild(toCanvas(t.px));
        b.addEventListener('click', function () { select(li, ti); }); row.appendChild(b);
      });
      var add = document.createElement('button'); add.type = 'button'; add.className = 'st-trait st-add'; add.textContent = '+'; add.setAttribute('aria-label', 'Add trait to ' + L.name);
      add.addEventListener('click', function () { L.traits.push({ name: L.name + ' ' + (L.traits.length + 1), weight: 100, px: blank() }); dirty = true; select(li, L.traits.length - 1); });
      row.appendChild(add); box.appendChild(row); host.prepend(box);
    });
  }
  function select(l, t) {
    cur = { l: l, t: t }; var T = trait();
    $('#st-editing').textContent = layers[l].name + ' · ' + T.name; $('#st-tname').value = T.name; $('#st-tweight').value = T.weight;
    thumbs(); render();
  }
  $('#st-tname').addEventListener('change', function () { var t = trait(); if (t) { t.name = this.value; dirty = true; select(cur.l, cur.t); } });
  $('#st-tweight').addEventListener('change', function () { var t = trait(); if (t) { t.weight = Math.max(0, Math.min(10000, Math.round(+this.value) || 0)); dirty = true; } });
  $('#st-add-layer').addEventListener('click', function () { setTimeout(aiLayers, 0);
    var names = ['Background', 'Body', 'Fur', 'Eyes', 'Mouth', 'Outfit', 'Hat', 'Accessory'];
    layers.push({ name: names[layers.length] || 'Layer ' + (layers.length + 1), optional: 0, traits: [] }); dirty = true; thumbs();
  });
  $('#st-clear').addEventListener('click', function () { var t = trait(); if (t && confirm('Clear this trait?')) { t.px = blank(); dirty = true; render(); thumbs(); } });
  $('#st-del-trait').addEventListener('click', function () { if (trait() && confirm('Delete this trait?')) { layers[cur.l].traits.splice(cur.t, 1); cur = null; dirty = true; thumbs(); render(); } });
  $('#st-upload').addEventListener('change', function (e) {
    var f = e.target.files[0], t = trait(); if (!f || !t) { say('Pick a trait first.'); return; }
    var r = new FileReader(); r.onload = function () { loadPng(r.result).then(function (px) { t.px = px; dirty = true; render(); thumbs(); swatches(); }); }; r.readAsDataURL(f);
  });

  // ---------- save ----------
  function save() {
    say('Saving…');
    return api('/save', { name: $('#st-name').value, layers: layers.map(function (L) {
      return { name: L.name, optional: L.optional, traits: L.traits.map(function (t) { return { name: t.name, weight: t.weight, png: toPng(t.px) }; }) };
    }) }).then(function () { dirty = false; say('Saved.'); }, function (e) { say(e.message); throw e; });
  }
  $('#st-save').addEventListener('click', function () { save().catch(function () {}); });
  window.addEventListener('beforeunload', function (e) { if (dirty) { e.preventDefault(); e.returnValue = ''; } });

  // ---------- generate ----------
  function pickWeighted(list, rnd) {
    var total = list.reduce(function (a, x) { return a + x.w; }, 0); if (!total) return null;
    var r = rnd() * total; for (var i = 0; i < list.length; i++) { r -= list[i].w; if (r < 0) return list[i].v; } return list[list.length - 1].v;
  }
  function generate(n) {
    var rnd = Math.random, seen = {}, out = [], tries = 0;
    var opts = layers.map(function (L) {
      var o = L.traits.map(function (t, i) { return { v: i, w: t.weight }; });
      if (L.optional) o.push({ v: -1, w: Math.max(1, Math.round(o.reduce(function (a, x) { return a + x.w; }, 0) / Math.max(1, o.length))) });
      return o;
    });
    while (out.length < n && tries < n * 50) {
      tries++;
      var combo = opts.map(function (o) { return pickWeighted(o, rnd); });
      if (combo.some(function (c) { return c === null; })) break;
      var key = combo.join(','); if (seen[key]) continue; seen[key] = 1;
      out.push(combo);
    }
    return out;
  }
  function composite(combo) {
    var c = document.createElement('canvas'); c.width = c.height = N; var g = c.getContext('2d'); g.imageSmoothingEnabled = false;
    combo.forEach(function (ti, li) { if (ti >= 0) g.drawImage(toCanvas(layers[li].traits[ti].px), 0, 0); });
    var traits = {}; combo.forEach(function (ti, li) { traits[layers[li].name] = ti >= 0 ? layers[li].traits[ti].name : 'None'; });
    return { canvas: c, traits: traits };
  }
  $('#st-gen').addEventListener('click', function () {
    var n = Math.max(1, Math.min(2000, Math.round(+$('#st-n').value) || 0));
    if (!layers.length || layers.some(function (L) { return !L.traits.length && !L.optional; })) { $('#st-gen-msg').textContent = 'Every layer needs at least one trait (or mark it optional).'; return; }
    var combos = generate(n);
    var pngs = {}, same = 0; generated = [];
    combos.forEach(function (c) {                   // different traits can still look identical (e.g. a hat that covers everything)
      var r = composite(c), png = r.canvas.toDataURL('image/png');
      if (pngs[png]) { same++; return; } pngs[png] = 1;
      generated.push({ n: generated.length + 1, traits: r.traits, png: png });
    });
    var bytes = generated.reduce(function (a, x) { return a + Math.round((x.png.length - 22) * 0.75); }, 0);
    $('#st-gen-msg').textContent = generated.length + ' unique pieces' + (generated.length < n ? ' (only ' + generated.length + ' combinations are possible: add traits for more)' : '') +
      (same ? ' (' + same + ' looked identical to another and were left out)' : '') +
      ' · about ' + (bytes / generated.length | 0) + ' bytes each, ' + (bytes / 1000).toFixed(1) + ' KB in all.';
    var host = $('#st-preview'); host.textContent = '';
    generated.slice(0, 60).forEach(function (g) { var im = new Image(); im.src = g.png; im.alt = '#' + g.n; im.title = Object.keys(g.traits).map(function (k) { return k + ': ' + g.traits[k]; }).join('\n'); host.appendChild(im); });
    $('#st-keep').classList.toggle('hidden', !generated.length);
  });
  $('#st-keep').addEventListener('click', function () {
    var b = this; b.disabled = true;
    var chain = save();
    for (var i = 0; i < generated.length; i += 100) (function (i) {
      chain = chain.then(function () { $('#st-gen-msg').textContent = 'Saving ' + Math.min(i + 100, generated.length) + ' of ' + generated.length + '…';
        return api('/items', { start: i === 0, items: generated.slice(i, i + 100) }); });
    })(i);
    chain.then(function () { $('#st-gen-msg').textContent = 'Saved ' + generated.length + ' pieces. Next: inscribe them in ÐWallet.'; $('#st-inscribe').classList.remove('hidden'); root.dataset.count = generated.length; },
               function (e) { $('#st-gen-msg').textContent = e.message; }).then(function () { b.disabled = false; });
  });
  $('#st-inscribe').addEventListener('click', function () { api('/export').then(function (j) { window.open(j.url, '_blank', 'noopener'); }, function (e) { say(e.message); }); });
  if (+root.dataset.count) $('#st-inscribe').classList.remove('hidden');

  // ---------- DogeAI Artist ----------
  var ai = $('#st-artist');
  function aiLayers() {
    var sel = $('#ai-layer'); if (!sel) return; var cur = sel.value; sel.textContent = '';
    layers.forEach(function (L, i) { var o = document.createElement('option'); o.value = i; o.textContent = L.name; sel.appendChild(o); });
    if (cur) sel.value = cur;
  }
  function layerNamed(name, optional) {
    var i = layers.findIndex(function (L) { return L.name.toLowerCase() === name.toLowerCase(); });
    if (i < 0) {                                  // backgrounds go at the bottom, the body just above them
      var bg = layers.findIndex(function (L) { return L.name.toLowerCase() === 'background'; });
      i = name.toLowerCase() === 'background' ? 0 : bg + 1;
      layers.splice(i, 0, { name: name, optional: optional ? 1 : 0, traits: [] });
    }
    return i;
  }
  function addResult(li, res) {
    return loadPng(res.png).then(function (px) {
      layers[li].traits.push({ name: res.name || 'AI trait', weight: 100, px: px }); dirty = true;
      select(li, layers[li].traits.length - 1); swatches(); aiLayers();
    });
  }
  function poll(jid, done) {
    var tries = 0;
    (function tick() {
      fetch('/studio/api/artist/' + jid, { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (j) {
        var job = j.job; if (!job) throw new Error('Lost the job.');
        if (job.status === 'running') { if (++tries > 100) throw new Error('This is taking too long. Check back in a minute.'); return setTimeout(tick, 3000); }
        var c = $('#ai-credits'); c.textContent = job.balance + ' credit' + (job.balance === 1 ? '' : 's');
        if (job.status === 'failed') throw new Error(job.error || 'That didn\'t work.');
        done(job.result);
      }).catch(function (e) { $('#ai-msg').textContent = e.message; aiBusy(false); });
    })();
  }
  function aiBusy(on) { document.querySelectorAll('[data-ai]').forEach(function (b) { b.disabled = on; }); }
  if (ai) {
    document.querySelectorAll('[data-ai]').forEach(function (b) {
      b.addEventListener('click', function () {
        var kind = b.dataset.ai, input = { base: '#ai-base', trait: '#ai-trait', background: '#ai-bg' }[kind];
        var prompt = $(input).value.trim(); if (!prompt) { $('#ai-msg').textContent = 'Describe it first.'; return; }
        var li = kind === 'trait' ? +$('#ai-layer').value : -1;
        var body = { kind: kind, prompt: prompt, layer: li >= 0 && layers[li] ? layers[li].name : '' };
        aiBusy(true); $('#ai-msg').textContent = 'DogeAI is drawing… (about 30–60 seconds)';
        save().catch(function () {}).then(function () { return api('/artist', body); }).then(function (j) {
          poll(j.job, function (res) {
            var target = kind === 'base' ? layerNamed('Body', false) : kind === 'background' ? layerNamed('Background', false) : li;
            if (kind === 'base') { ai.dataset.hasBase = '1'; $('#ai-base-state').textContent = 'Base ready ✓'; }
            addResult(target, res).then(save).then(function () { $('#ai-msg').textContent = 'Added to “' + layers[target].name + '” and saved. Touch it up with the pen if you like.'; aiBusy(false); }, function () { aiBusy(false); });
          });
        }, function (e) { $('#ai-msg').textContent = e.message; aiBusy(false); });
      });
    });
  }

  // ---------- load ----------
  var data = []; try { data = JSON.parse($('#st-data').textContent || '[]'); } catch (e) { data = []; }
  Promise.all(data.map(function (L) {
    return Promise.all(L.traits.map(function (t) { return loadPng(t.png).then(function (px) { return { name: t.name, weight: t.weight, px: px }; }); }))
      .then(function (ts) { return { name: L.name, optional: L.optional, traits: ts }; });
  })).then(function (ls) {
    layers = ls;
    if (!layers.length) { ['Background', 'Fur', 'Eyes', 'Hat'].forEach(function (n, i) { layers.push({ name: n, optional: i === 3 ? 1 : 0, traits: [] }); }); dirty = true; }
    thumbs(); render(); swatches(); aiLayers();
  });
})();
