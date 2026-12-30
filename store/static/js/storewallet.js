// Shop pages ↔ ÐWallet: opens the wallet's approval popup and waits for its answer.
// Buttons: <button data-dsw="address|sign|pay|link" ...> with data attributes described below.
(function () {
  var host = document.querySelector('meta[name=dsw-origin]');
  if (!host) return;
  var walletOrigin = host.content;

  function ask(req) {
    return new Promise(function (resolve, reject) {
      req.id = Math.random().toString(36).slice(2) + Date.now().toString(36);
      var w = window.open(walletOrigin + '/wallet/connect', 'dsw' + req.id, 'width=420,height=680');
      if (!w) return reject(new Error('Allow pop-ups for this site to use the ÐWallet.'));
      function onMsg(e) {
        if (e.origin !== walletOrigin || e.source !== w || !e.data || e.data.dsw !== 1) return;
        // The wallet asks what this is about. It takes the site's name from the browser, so nothing here says who we are.
        if (e.data.ready) { w.postMessage({ dsw: 1, ask: req }, walletOrigin); return; }
        if (e.data.id !== req.id) return;
        window.removeEventListener('message', onMsg); clearInterval(t);
        e.data.ok ? resolve(e.data) : reject(new Error(e.data.error === 'declined' ? 'You declined in the wallet.' : 'The wallet couldn’t do that.'));
      }
      window.addEventListener('message', onMsg);
      var t = setInterval(function () { if (w.closed) { clearInterval(t); window.removeEventListener('message', onMsg); reject(new Error('')); } }, 700);
    });
  }

  window.dswAsk = ask;   // DogeWorld and other pages ask ÐWallet for payments directly

  function note(btn, text) { var n = btn.parentNode.querySelector('.dsw-note'); if (!n) { n = document.createElement('p'); n.className = 'note dsw-note'; btn.parentNode.appendChild(n); } n.textContent = text; }

  document.addEventListener('click', function (e) {
    var b = e.target.closest('[data-dsw]'); if (!b) return;
    e.preventDefault();
    var kind = b.dataset.dsw, req = { kind: kind };
    if (kind === 'link') { req.message = b.dataset.message; }
    if (kind === 'sign') { req.message = b.dataset.message; req.address = b.dataset.address; }
    if (kind === 'pay') { req.to = b.dataset.to; req.koinu = b.dataset.koinu; req.memo = b.dataset.memo; if (b.dataset.feeTo) { req.fee_to = b.dataset.feeTo; req.fee_koinu = b.dataset.feeKoinu; } if (b.dataset.opReturn) req.op_return = b.dataset.opReturn; }
    ask(req).then(function (r) {
      if (kind === 'address') { var f = document.getElementById(b.dataset.fill); if (f) { f.value = r.address; if (b.dataset.submit) f.form.submit(); } }
      if (kind === 'sign') {
        var ad = b.dataset.fillAddress && document.getElementById(b.dataset.fillAddress); if (ad) ad.value = r.address;
        var s = document.getElementById(b.dataset.fill); if (s) { s.value = r.signature; s.form.submit(); }
      }
      if (kind === 'link') { b.dispatchEvent(new CustomEvent('dsw-linked', { bubbles: true, detail: r.items })); }
      if (kind === 'pay') { note(b, 'Payment sent. Waiting for the network to see it…'); var c = document.getElementById(b.dataset.check); if (c) c.click(); }
    }).catch(function (err) { if (err.message) note(b, err.message); });
  });
})();
