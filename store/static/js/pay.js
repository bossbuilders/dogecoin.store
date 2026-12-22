// Payment page: QR code, countdown, copy buttons, and status polling.
(function () {
  "use strict";
  var root = document.getElementById("pay");
  if (!root) return;
  var checkUrl = root.dataset.check, csrf = root.dataset.csrf;
  var left = parseInt(root.dataset.seconds, 10) || 0;

  document.querySelectorAll("[data-qr]").forEach(function (img) {
    try {
      var qr = qrcode(0, "M"); qr.addData(img.dataset.qr); qr.make();
      img.src = qr.createDataURL(8, 2);
    } catch (e) { img.alt = "QR code unavailable. Use the address and amount instead."; }
  });

  document.querySelectorAll("[data-copy]").forEach(function (b) {
    b.addEventListener("click", function () {
      var t = b.textContent;
      (navigator.clipboard ? navigator.clipboard.writeText(b.dataset.copy) : Promise.reject()).then(function () {
        b.textContent = "Copied"; setTimeout(function () { b.textContent = t; }, 1500);
      }, function () {});
    });
  });

  var timer = document.getElementById("timer");
  setInterval(function () {
    left = Math.max(0, left - 1);
    timer.textContent = Math.floor(left / 60) + ":" + String(left % 60).padStart(2, "0");
  }, 1000);

  var box = document.getElementById("status"), text = document.getElementById("status-text");
  function show(cls, msg) { box.className = "status " + cls; text.textContent = msg; }

  function poll() {
    fetch(checkUrl, { method: "POST", headers: { "X-CSRF-Token": csrf }, credentials: "same-origin" })
      .then(function (r) { if (r.status === 429) throw new Error("slow"); return r.json(); })
      .then(function (d) {
        var due = (d.parts || []).filter(function (p) { return p.status === "awaiting"; }).length;
        // One of two payments arrived: reload so only the other one can still be paid.
        if (due && due < parseInt(root.dataset.due, 10)) return location.reload();
        if (!d.chain_ok) show("waiting", "Can't reach the blockchain right now. We'll keep trying; your payment is safe.");
        else if (d.payment_status === "seen") show("ok", "Payment received. Waiting for confirmations: " + d.confirmations + " of " + d.required_confirmations + ".");
        else if (d.order_status === "paid") { show("ok", "Payment confirmed. Opening your order…"); return setTimeout(function () { location.href = d.order_url; }, 1200); }
        else if (d.payment_status === "expired") { show("bad", "The payment window closed. If you already sent the payment, it will still be found and reviewed."); return setTimeout(function () { location.href = d.order_url; }, 4000); }
        else if (d.order_status === "needs_review" && d.payment_status !== "late") { show("bad", "Only part of the payment arrived in time. We'll review it."); return setTimeout(function () { location.href = d.order_url; }, 4000); }
        else if (d.payment_status === "late") { show("ok", "Payment found after the window closed. We'll review it and email you."); return; }
        setTimeout(poll, d.payment_status === "seen" ? 15000 : 8000);
      })
      .catch(function () { setTimeout(poll, 20000); });
  }
  setTimeout(poll, 4000);
})();
