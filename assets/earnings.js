// Stakeholder earnings across every ÐTag that names this address.
import * as V from "./verify.js";
import { $, el, doge, pct, loadCatalog, isDogeAddress } from "./common.js";
import { analyze } from "./ledger.js";
import { addressHistory, ChainError } from "./chain.js";
import { probeBossOS } from "./site.js";

let cat;
async function show(address) {
  const msg = $("msg"); msg.className = "msg"; $("kpis").textContent = ""; $("rows").textContent = "";
  if (!(await isDogeAddress(address))) { msg.className = "msg err"; msg.textContent = "That isn't a Dogecoin address. It should start with D, A or 9."; return; }
  const mine = (cat.tags || []).filter((t) => (t.versions || []).some((v) => v.allocations.some((a) => a.address === address)) && t.address !== address);
  if (!mine.length) { msg.textContent = "This address isn't a stakeholder in any published ÐTag yet."; return; }
  msg.textContent = "Reading " + mine.length + (mine.length === 1 ? " ÐTag" : " ÐTags") + " from the blockchain…";
  const t = $("rows"); t.innerHTML = "<tr><th>ÐTag</th><th>Your share now</th><th class=\"num\">Earned</th><th class=\"num\">Paid to you</th><th class=\"num\">Owed</th><th class=\"num\">Confirming</th></tr>";
  let earned = 0n, paid = 0n, owed = 0n, failed = 0;
  for (const tag of mine) {
    const tr = el("tr");
    const a = el("a", null, tag.title); a.href = "t.html?tag=" + encodeURIComponent(tag.id);
    const td = el("td"); td.appendChild(a); td.appendChild(el("div", "help", tag.business)); tr.appendChild(td);
    try {
      const check = await V.checkTag(tag);
      const versions = V.activeVersions(tag, check);
      const cur = versions.at(-1)?.allocations.find((x) => x.address === address);
      tr.appendChild(el("td", null, cur ? pct(cur.bps) : "Not in the current split"));
      const { txs } = await addressHistory(tag.address);
      const s = analyze({ address: tag.address, versions }, txs, { minConf: cat.settings?.min_confirmations || 1 }).stakeholders.find((x) => x.address === address);
      const e = s?.earned || 0n, p = s?.paid || 0n, o = s?.owed || 0n;
      earned += e; paid += p; owed += o;
      tr.appendChild(el("td", "num", doge(e, 4))); tr.appendChild(el("td", "num", doge(p, 4)));
      tr.appendChild(el("td", "num", doge(o, 4))); tr.appendChild(el("td", "num", doge(s?.pending || 0n, 4)));
    } catch (err) {
      failed++;
      tr.appendChild(el("td", "muted", err instanceof ChainError ? err.message : "Couldn't read this ÐTag."));
    }
    t.appendChild(tr);
  }
  const k = $("kpis");
  for (const [v, l] of [[earned, "earned"], [paid, "paid to you"], [owed, "owed to you"]]) { const d = el("div", "kpi"); d.appendChild(el("b", null, doge(v, 2))); d.appendChild(el("span", null, l)); k.appendChild(d); }
  msg.textContent = failed ? "Some ÐTags couldn't be read right now. Try again in a minute." : "";
}

(async () => {
  cat = await loadCatalog();
  probeBossOS(cat);
  const a = new URLSearchParams(location.search).get("address");
  $("f").addEventListener("submit", (e) => { e.preventDefault(); const v = $("address").value.trim(); history.replaceState(null, "", "?address=" + encodeURIComponent(v)); show(v); });
  if (a) { $("address").value = a; show(a.trim()); }
})();
