// Tip jar: amount chips, QR for "any amount", relative times, and live coins dropping into the jar.
(function () {
  "use strict";
  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var SVGNS = "http://www.w3.org/2000/svg";

  // Amount chips -> amount field -> button label
  var amount = document.getElementById("amount"), btn = document.getElementById("tip-btn");
  function label() { if (btn && amount) btn.textContent = "Tip Ð" + (amount.value.trim() || "…"); }
  document.querySelectorAll('.chips input[name="preset"]').forEach(function (r) {
    r.addEventListener("change", function () { amount.value = r.value.replace(/,/g, ""); label(); });
  });
  if (amount) amount.addEventListener("input", function () {
    document.querySelectorAll('.chips input[name="preset"]').forEach(function (r) { r.checked = r.value.replace(/,/g, "") === amount.value.trim(); });
    label();
  });

  // QR for the plain tip address
  var qrImg = document.getElementById("tj-qr");
  if (qrImg && window.qrcode) {
    try { var q = qrcode(0, "M"); q.addData(qrImg.dataset.uri); q.make(); qrImg.src = q.createDataURL(5, 1); } catch (e) {}
  }

  // Relative times
  function ago(ts) {
    var s = Math.max(0, Math.floor(Date.now() / 1000) - ts);
    if (s < 60) return "just now";
    if (s < 3600) return Math.floor(s / 60) + " min ago";
    if (s < 86400) return Math.floor(s / 3600) + " h ago";
    if (s < 86400 * 30) return Math.floor(s / 86400) + " d ago";
    return new Date(ts * 1000).toLocaleDateString();
  }
  function times() { document.querySelectorAll("time[data-ts]").forEach(function (t) { t.textContent = ago(+t.dataset.ts); }); }
  times(); setInterval(times, 30000);

  // Live updates
  var hero = document.querySelector(".tj-hero"), coins = document.getElementById("coins"), wall = document.getElementById("wall");
  if (!hero || !coins || !wall) return;
  var known = {};
  coins.querySelectorAll(".coin").forEach(function (c) { known[c.dataset.id] = true; });

  function coinEl(c) {
    var a = document.createElementNS(SVGNS, "a");
    a.setAttribute("href", "#tip-" + c.id); a.setAttribute("class", "coin" + (c.pending ? " pending" : "") + (reduce ? "" : " drop"));
    a.dataset.id = c.id; a.style.setProperty("--y", c.y + "px");
    var t = document.createElementNS(SVGNS, "title"); t.textContent = c.label; a.appendChild(t);
    var ci = document.createElementNS(SVGNS, "circle");
    ci.setAttribute("cx", c.x); ci.setAttribute("cy", c.y); ci.setAttribute("r", c.r); ci.setAttribute("fill", "url(#coin)");
    a.appendChild(ci);
    if (c.r >= 11) {
      var tx = document.createElementNS(SVGNS, "text");
      tx.setAttribute("x", c.x); tx.setAttribute("y", c.y); tx.setAttribute("font-size", (c.r * 1.05).toFixed(1));
      tx.setAttribute("dy", ".35em"); tx.setAttribute("text-anchor", "middle"); tx.textContent = "Ð"; a.appendChild(tx);
    }
    return a;
  }
  function wallItem(t) {
    var li = document.createElement("li"); li.id = "tip-" + t.id; if (t.confirmations < 1) li.className = "pending";
    var dot = document.createElement("span"); dot.className = "dot"; dot.style.setProperty("--r", t.r); li.appendChild(dot);
    var who = document.createElement("div"); who.className = "who";
    var b = document.createElement("b"); b.textContent = t.name || "Anonymous shibe"; who.appendChild(b);
    if (t.signed_in) { var bd = document.createElement("span"); bd.className = "badge"; bd.textContent = "wallet"; who.appendChild(bd); }
    if (t.note) { var q = document.createElement("q"); q.textContent = t.note; who.appendChild(q); }
    li.appendChild(who);
    var amt = document.createElement("div"); amt.className = "amt"; amt.textContent = "Ð" + t.doge; li.appendChild(amt);
    var meta = document.createElement("div"); meta.className = "meta small muted";
    var tm = document.createElement("time"); tm.dataset.ts = t.seen_at; tm.textContent = ago(t.seen_at); meta.appendChild(tm);
    meta.appendChild(document.createTextNode(" "));
    var a = document.createElement("a"); a.href = "https://blockchair.com/dogecoin/transaction/" + t.txid;
    a.rel = "noopener"; a.target = "_blank"; a.textContent = t.confirmations < 1 ? "pending" : "on chain"; meta.appendChild(a);
    li.appendChild(meta);
    return li;
  }

  function refresh() {
    fetch(hero.dataset.feed, { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (f) {
      if (!f.enabled) return;
      document.getElementById("tj-total").textContent = f.total;
      document.getElementById("tj-count").textContent = f.count;
      document.getElementById("tj-big").textContent = f.biggest;
      document.getElementById("tj-goal").textContent = f.goal;
      document.getElementById("tj-bar").style.width = f.progress + "%";
      var fresh = f.coins.filter(function (c) { return !known[c.id]; });
      // Re-lay the pile when new coins arrive (positions come from the server), dropping only the new ones.
      if (fresh.length) {
        var keep = {};
        f.coins.forEach(function (c) { keep[c.id] = c; });
        coins.querySelectorAll(".coin").forEach(function (el) { if (!keep[el.dataset.id]) el.remove(); });
        f.coins.forEach(function (c, i) {
          if (known[c.id]) return;
          known[c.id] = true;
          var el = coinEl(c);
          el.style.animationDelay = (reduce ? 0 : i % 6 * 120) + "ms";
          coins.appendChild(el);
        });
        var empty = document.querySelector(".jar .empty"); if (empty) empty.remove();
      }
      f.coins.forEach(function (c) {
        var el = coins.querySelector('.coin[data-id="' + c.id + '"]');
        if (el && !c.pending) el.classList.remove("pending");
      });
      // Wall: add new entries, update pending -> on chain
      var we = document.getElementById("wall-empty"); if (we && f.tips.length) we.remove();
      f.tips.slice().reverse().forEach(function (t) {
        var li = document.getElementById("tip-" + t.id);
        if (!li) { li = wallItem(t); li.classList.add("new"); wall.insertBefore(li, wall.firstChild); }
        else if (t.confirmations > 0 && li.classList.contains("pending")) {
          li.classList.remove("pending"); var link = li.querySelector(".meta a"); if (link) link.textContent = "on chain";
        }
      });
    }).catch(function () {});
  }
  setInterval(function () { if (!document.hidden) refresh(); }, 20000);
})();
