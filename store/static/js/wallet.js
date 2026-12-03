// Waits for the OG Wallet approval, then follows the server's redirect.
(function () {
  var el = document.getElementById("wait");
  if (!el) return;
  var body = new URLSearchParams({ nonce: el.dataset.nonce, _csrf: el.dataset.csrf });
  var msgs = { rejected: "You declined the request in OG Wallet.", expired: "The request expired. Go back and start again." };
  var timer = null, busy = false, done = false;
  function later(ms) { clearTimeout(timer); timer = setTimeout(tick, ms); }
  function tick() {
    if (busy || done) return;
    busy = true;
    fetch(el.dataset.url, { method: "POST", body: body, credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        busy = false;
        if (j.state === "signed" && j.redirect) { done = true; el.textContent = "Approved. Signing you in…"; window.location.assign(j.redirect); return; }
        if (msgs[j.state] || j.state === "error") { done = true; el.textContent = msgs[j.state] || j.error || "Something went wrong. Start again."; return; }
        later(document.hidden ? 5000 : 2000);
      })
      .catch(function () { busy = false; later(5000); });
  }
  document.addEventListener("visibilitychange", function () { if (!document.hidden) later(100); });
  later(1500);
})();
