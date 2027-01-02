// Back from ÐSocial: the device's answer arrives in this page's #fragment. Post it with the page's own form.
(function () {
  var q = new URLSearchParams(location.hash.slice(1)), a = q.get("ds_answer");
  history.replaceState(null, "", location.pathname);      // out of the address bar and history either way
  if (!a) { document.getElementById("social-note").textContent = "Nothing was signed, so you aren't signed in."; return; }
  document.getElementById("social-answer").value = a;
  document.getElementById("social-form").submit();
})();
