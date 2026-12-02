// Stakeholder acceptance: review the split, sign with your own wallet, send the code back.
import * as V from "./verify.js";
import { $, el, pct, rand, wireCopy, b64urlDecode, loadCatalog } from "./common.js";
import { probeBossOS } from "./site.js";

(async () => {
  const cat = await loadCatalog().catch(() => null);
  if (cat) probeBossOS(cat);
  let p;
  try { p = JSON.parse(b64urlDecode(location.hash.slice(1))); } catch (_) { $("bad").classList.remove("hidden"); return; }
  const tag = { id: p?.t?.id, address: p?.t?.address };
  const v = p?.v;
  const me = v?.allocations?.find((a) => a.address === p.a);
  if (!tag.id || !v || !me || tag.id !== await V.tagIdFor(tag.address)) { $("bad").classList.remove("hidden"); return; }
  $("a-id").textContent = tag.id;
  $("a-title").textContent = p.t.title;
  $("a-by").textContent = "by " + p.t.business;
  $("a-you").textContent = `${me.name}: ${pct(me.bps)} of every sale`;
  const ul = el("ul", "legend");
  for (const a of v.allocations) {
    const li = el("li"); li.appendChild(el("i"));
    const d = el("div"); d.appendChild(document.createTextNode(a.name + (a.address === p.a ? " (you)" : "")));
    d.appendChild(el("small", "mono", a.address)); li.appendChild(d); li.appendChild(el("b", null, pct(a.bps))); ul.appendChild(li);
  }
  $("a-split").appendChild(ul);
  $("a-addr").textContent = p.a;
  if (cat) $("a-og").href = cat.og_wallet.sign; else $("a-og").classList.add("hidden");
  const sig = { address: p.a, nonce: rand(12), timestamp: Math.floor(Date.now() / 1000) };
  const message = await V.tagAcceptMessage(tag, v, p.a, sig);
  $("a-msg").textContent = message;
  $("a-copy").dataset.copy = message;
  $("a-verify").addEventListener("click", async () => {
    const s = $("a-sig").value.trim();
    const ok = s && await V.verifyDogeMessage(p.a, message, s);
    $("a-res").className = "msg " + (ok ? "ok" : "err");
    $("a-res").textContent = ok ? "✓ Accepted. Now send the code below to " + p.t.business + "." : "That signature doesn't match. Sign with " + p.a + " and copy the whole message, including the first line.";
    if (ok) {
      const code = JSON.stringify({ ...sig, sig: s });
      $("a-code").textContent = code; $("a-copy-code").dataset.copy = code;
      $("a-done").classList.remove("hidden"); wireCopy();
    }
  });
  wireCopy();
  $("view").classList.remove("hidden");
})();
