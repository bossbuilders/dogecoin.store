// Tip payment page: QR, copy, and waiting for the coin to land.
(function () {
  "use strict";
  var root = document.getElementById("tippay");
  if (!root) return;
  try { var q = qrcode(0, "M"); q.addData(root.dataset.uri); q.make(); document.getElementById("qr").src = q.createDataURL(8, 2); }
  catch (e) { document.getElementById("qr").alt = "QR code unavailable. Use the address and amount instead."; }
  var status = document.getElementById("status"), text = document.getElementById("status-text");
  var body = new URLSearchParams({ _csrf: root.dataset.csrf }), done = false, timer = null;
  function later(ms) { clearTimeout(timer); timer = setTimeout(tick, ms); }
  function tick() {
    if (done) return;
    fetch(root.dataset.check, { method: "POST", body: body, credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (j) {
      if (j.state === "received") {
        done = true; status.hidden = true;
        document.getElementById("landed").hidden = false;
        document.getElementById("wall-link").href = j.wall;
        return;
      }
      if (j.state === "expired") { done = true; status.className = "status"; text.textContent = "Matching window closed. If you already sent it, it's on the wall as an anonymous tip."; return; }
      if (j.note) text.textContent = j.note;
      later(document.hidden ? 15000 : 6000);
    }).catch(function () { later(15000); });
  }
  document.addEventListener("visibilitychange", function () { if (!document.hidden) later(300); });
  later(4000);
})();
