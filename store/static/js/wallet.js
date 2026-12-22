// Back from OG Wallet: the signature arrives in this page's #fragment. Post it with the page's own form.
(function () {
  var params = new URLSearchParams(window.location.hash.slice(1));
  var sig = params.get("ogw_sig"), declined = params.get("ogw_declined");
  if (!sig && !declined) return;
  // Take it out of the address bar and history either way.
  history.replaceState(null, "", window.location.pathname + window.location.search);
  var note = document.getElementById("ogw-note"), field = document.getElementById("sig");
  if (declined) {
    if (note) note.textContent = "You declined the request in OG Wallet. Nothing was approved.";
    return;
  }
  if (!field || !field.form) return;
  if (note) note.textContent = "Approved in OG Wallet. One moment…";
  field.value = sig;
  field.form.submit();
})();
