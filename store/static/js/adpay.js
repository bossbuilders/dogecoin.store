// Ad payment: QR and waiting for the payment to arrive.
(function () {
  "use strict";
  var root = document.getElementById("tippay");
  if (!root) return;
  try { var q = qrcode(0, "M"); q.addData(root.dataset.uri); q.make(); document.getElementById("qr").src = q.createDataURL(8, 2); } catch (e) {}
  var text = document.getElementById("status-text"), body = new URLSearchParams({ _csrf: root.dataset.csrf }), timer = null, done = false;
  function later(ms) { clearTimeout(timer); timer = setTimeout(tick, ms); }
  function tick() {
    if (done) return;
    fetch(root.dataset.check, { method: "POST", body: body, credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (j) {
      if (j.state !== "awaiting_payment" && j.state !== "waiting") { done = true; window.location.reload(); return; }
      if (j.note) text.textContent = j.note;
      later(document.hidden ? 15000 : 6000);
    }).catch(function () { later(15000); });
  }
  document.addEventListener("visibilitychange", function () { if (!document.hidden) later(300); });
  later(4000);
})();
