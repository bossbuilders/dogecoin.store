// ÐTag page: pay, see the signed split, trace sales and payouts, settle stakeholders, print the QR.
import * as V from "./verify.js";
import { $, el, doge, pct, shortAddr, when, toKoinu, fmtDoge, qrDataUrl, wireCopy, copyBtn, safeUrl, loadCatalog } from "./common.js";
import { analyze, policyAt } from "./ledger.js";
import { addressHistory, ChainError, txUrl, addrUrl } from "./chain.js";
import { probeBossOS } from "./site.js";

const params = new URLSearchParams(location.search);
let cat, tag, check, ledger, openedAt = Math.floor(Date.now() / 1000);
const ROLE = { owner: "Business", creator: "Creator", supplier: "Supplier", referral: "Referrer", partner: "Partner", charity: "Cause", staff: "Team" };

function payUri() {
  const k = toKoinu($("amt").value);
  const q = new URLSearchParams();
  if (k && k > 0n) q.set("amount", fmtDoge(k));
  q.set("label", tag.business); q.set("message", tag.title);
  return `dogecoin:${tag.address}?${q.toString().replace(/\+/g, "%20")}`;
}
function drawPay() {
  const uri = payUri();
  $("open-wallet").href = uri;
  const img = el("img"); img.src = qrDataUrl(uri, 6); img.alt = "QR code to pay " + tag.business + " in Dogecoin";
  $("qr").replaceChildren(img);
}

function legend(v, check) {
  const wrap = el("div");
  const bar = el("div", "splitbar"); bar.setAttribute("aria-hidden", "true");
  v.allocations.forEach((a) => { const s = el("span"); s.style.width = (a.bps / 100) + "%"; bar.appendChild(s); });
  // inline width styles are blocked by CSP style-src 'self', so set via CSSOM above (allowed)
  wrap.appendChild(bar);
  const ul = el("ul", "legend");
  for (const a of v.allocations) {
    const li = el("li");
    li.appendChild(el("i"));
    const who = el("div");
    who.appendChild(document.createTextNode(a.name + " "));
    const acc = a.address === tag.address || (check && !check.waitingFor.includes(a.name || a.address));
    who.appendChild(el("span", "badge " + (acc ? "ok" : "warn"), (ROLE[a.role] || a.role) + (acc ? " · ✓ signed" : " · waiting to sign")));
    who.appendChild(el("small", "mono", a.address === tag.address ? a.address + " (stays in this ÐTag's wallet)" : a.address));
    li.appendChild(who);
    li.appendChild(el("b", null, pct(a.bps)));
    ul.appendChild(li);
  }
  wrap.appendChild(ul);
  return wrap;
}

function renderSplit() {
  const now = Math.floor(Date.now() / 1000);
  const active = V.activeVersions(tag, check);
  const cur = policyAt(active, now);
  const box = $("split"); box.textContent = "";
  if (!cur) {
    box.appendChild(el("div", "notice", (tag.versions || []).length
      ? "The newest split is waiting for stakeholders to sign. Until every stakeholder accepts, sales stay with the business."
      : "No split yet. Every sale stays with the business."));
  } else {
    box.appendChild(el("p", "muted", `Version ${cur.version}, in force since ${when(cur.effective_from)}. Each sale is shared like this:`));
    box.appendChild(legend(cur, check.versions.find((x) => x.version === cur.version)));
  }
  const vs = $("versions"); vs.textContent = "";
  const t = el("table", "tbl");
  t.innerHTML = "<tr><th>Version</th><th>From</th><th>Status</th><th>Stakeholders</th></tr>";
  for (const v of [...(tag.versions || [])].reverse()) {
    const c = check.versions.find((x) => x.version === v.version);
    const tr = el("tr");
    tr.appendChild(el("td", null, "v" + v.version));
    tr.appendChild(el("td", null, when(v.effective_from)));
    const st = el("td"); st.appendChild(el("span", "badge " + (c.status === "active" ? "ok" : c.status === "pending" ? "warn" : "bad"),
      c.status === "active" ? "Signed by everyone" : c.status === "pending" ? "Waiting for " + c.waitingFor.join(", ") : "Invalid: " + c.problems.join(" ")));
    tr.appendChild(st);
    tr.appendChild(el("td", null, v.allocations.map((a) => `${a.name} ${pct(a.bps)}`).join(", ")));
    t.appendChild(tr);
  }
  if (!(tag.versions || []).length) t.appendChild(el("tr")).appendChild(el("td", "muted", "No versions yet."));
  vs.appendChild(t);
}

async function loadLedger(force) {
  if (ledger && !force) return ledger;
  $("trace-msg").className = "msg"; $("trace-msg").textContent = "Reading this ÐTag's history from the Dogecoin blockchain…";
  try {
    const { txs, truncated } = await addressHistory(tag.address);
    ledger = analyze({ address: tag.address, versions: V.activeVersions(tag, check) }, txs, { minConf: cat.settings?.min_confirmations || 1 });
    ledger.truncated = truncated;
    $("trace-msg").textContent = truncated ? "Showing the most recent 300 transactions." : "";
  } catch (e) {
    $("trace-msg").className = "msg err";
    $("trace-msg").textContent = e instanceof ChainError ? e.message + " Your payments are safe; this page just can't read them right now." : "Couldn't read the blockchain.";
    throw e;
  }
  return ledger;
}

function txLink(txid) { const a = el("a", "mono", txid.slice(0, 10) + "…"); a.href = txUrl(txid); a.rel = "noopener"; a.target = "_blank"; return a; }

async function renderTrace() {
  let L; try { L = await loadLedger(); } catch (_) { return; }
  const k = $("kpis"); k.textContent = "";
  const kpi = (v, l) => { const d = el("div", "kpi"); d.appendChild(el("b", null, v)); d.appendChild(el("span", null, l)); k.appendChild(d); };
  kpi(String(L.totals.sales), "sales");
  kpi(doge(L.totals.received, 2), "received, confirmed");
  if (L.totals.pendingReceived) kpi(doge(L.totals.pendingReceived, 2), "waiting for confirmation");
  kpi(doge(L.payouts.reduce((s, p) => s + p.value, 0n), 2), "paid to stakeholders");
  if (L.totals.unallocated) kpi(doge(L.totals.unallocated, 2), "before any signed split");
  const s = $("sales"); s.innerHTML = "<tr><th>When</th><th>Transaction</th><th class=\"num\">Amount</th><th>Split</th><th>Shares</th></tr>";
  for (const r of L.receipts) {
    const tr = el("tr");
    tr.appendChild(el("td", null, r.confirmed ? when(r.time) : "Confirming…"));
    const td = el("td"); td.appendChild(txLink(r.txid)); tr.appendChild(td);
    tr.appendChild(el("td", "num", doge(r.value)));
    tr.appendChild(el("td", null, r.version ? "v" + r.version : "—"));
    tr.appendChild(el("td", "small", r.shares.length ? r.shares.map((x) => `${x.name} ${doge(x.koinu, 4)}`).join(" · ") : "Stays with the business"));
    s.appendChild(tr);
  }
  if (!L.receipts.length) s.appendChild(el("tr")).appendChild(el("td", "muted", "No sales yet."));
  const p = $("payouts"); p.innerHTML = "<tr><th>When</th><th>Transaction</th><th>To</th><th class=\"num\">Amount</th></tr>";
  for (const x of L.payouts) {
    const tr = el("tr");
    tr.appendChild(el("td", null, x.confirmations ? when(x.time) : "Confirming…"));
    const td = el("td"); td.appendChild(txLink(x.txid)); tr.appendChild(td);
    tr.appendChild(el("td", null, x.name));
    tr.appendChild(el("td", "num", doge(x.value)));
    p.appendChild(tr);
  }
  if (!L.payouts.length) p.appendChild(el("tr")).appendChild(el("td", "muted", "No payouts yet."));
}

async function renderSettle() {
  let L; try { L = await loadLedger(); } catch (_) { $("owed").textContent = ""; return; }
  const min = toKoinu(cat.settings?.suggested_min_payout_doge || "1") || 0n;
  const t = $("owed"); t.innerHTML = "<tr><th>Stakeholder</th><th class=\"num\">Earned</th><th class=\"num\">Paid</th><th class=\"num\">Owed now</th><th></th></tr>";
  for (const sh of L.stakeholders.filter((x) => !x.keeps)) {
    const tr = el("tr");
    const who = el("td"); who.appendChild(document.createTextNode(sh.name)); who.appendChild(el("div", "help mono", sh.address)); tr.appendChild(who);
    tr.appendChild(el("td", "num", doge(sh.earned, 4)));
    tr.appendChild(el("td", "num", doge(sh.paid, 4)));
    tr.appendChild(el("td", "num", sh.prepaid ? "Prepaid " + doge(sh.prepaid, 4) : doge(sh.owed, 4)));
    const act = el("td");
    if (sh.owed > 0n) {
      act.appendChild(copyBtn(sh.address, "Copy address"));
      act.appendChild(copyBtn(fmtDoge(sh.owed), "Copy amount"));
      const a = el("a", "btn sm", "Pay in OG Wallet"); a.href = cat.og_wallet.send; a.target = "_blank"; a.rel = "noopener"; act.appendChild(a);
      if (sh.owed < min) act.appendChild(el("div", "help", "Small amount: consider waiting until it reaches " + doge(min) + "."));
    }
    tr.appendChild(act);
    t.appendChild(tr);
  }
  if (!L.stakeholders.some((x) => !x.keeps)) t.appendChild(el("tr")).appendChild(el("td", "muted", "This ÐTag has no stakeholders besides the business."));
  $("settle-note").textContent = "Send each payment from this ÐTag's own wallet (" + shortAddr(tag.address) + "). The page counts a payout as soon as the blockchain shows it. Pending sales aren't owed until they confirm.";
  wireCopy(t);
}

function renderShare() {
  const link = new URL("t.html?tag=" + encodeURIComponent(tag.id), location.href.replace(/[^/]*$/, "")).href;
  $("card-title").textContent = tag.title;
  $("card-by").textContent = tag.business;
  $("card-id").textContent = tag.id;
  $("card-qr").src = qrDataUrl(link, 8);
  $("copy-link").dataset.copy = link;
  wireCopy();
}

async function checkPayment(txid) {
  const msg = $("pay-msg");
  const want = toKoinu($("amt").value);
  msg.className = "msg"; msg.textContent = "Looking for your payment on the Dogecoin blockchain…";
  let L;
  try { ledger = null; L = await loadLedger(true); } catch (e) { msg.className = "msg err"; msg.textContent = $("trace-msg").textContent; return; }
  const hit = txid
    ? L.receipts.find((r) => r.txid === txid.trim().toLowerCase())
    : L.receipts.find((r) => want && r.value === want && (!r.confirmed || r.time >= openedAt - 600));
  if (!hit) {
    msg.textContent = txid ? "That transaction didn't pay this ÐTag (or it hasn't reached the network yet)." : "No matching payment yet. It usually appears within a minute. Try again shortly.";
    return;
  }
  msg.className = "msg ok";
  const shares = hit.shares.length ? " Shared: " + hit.shares.map((x) => `${x.name} ${doge(x.koinu, 4)}`).join(", ") + "." : "";
  msg.textContent = `Payment ${hit.confirmed ? "confirmed" : "received, confirming"}: ${doge(hit.value)}.` + shares;
}

function tabs() {
  document.querySelectorAll("[data-tab]").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll("[data-tab]").forEach((x) => x.setAttribute("aria-selected", x === b ? "true" : "false"));
    document.querySelectorAll("[data-panel]").forEach((p) => p.classList.toggle("hidden", p.dataset.panel !== b.dataset.tab));
    if (b.dataset.tab === "trace") renderTrace();
    if (b.dataset.tab === "settle") renderSettle();
    if (b.dataset.tab === "share") renderShare();
  }));
}

(async () => {
  try { cat = await loadCatalog(); } catch (_) { $("missing").classList.remove("hidden"); return; }
  probeBossOS(cat);
  tag = (cat.tags || []).find((t) => t.id === params.get("tag"));
  if (!tag) { $("missing").classList.remove("hidden"); return; }
  check = await V.checkTag(tag);
  document.title = `${tag.title} · ${tag.business} — Dogecoin.Store`;
  $("t-id").textContent = tag.id;
  $("t-title").textContent = tag.title;
  $("t-by").textContent = tag.business + (tag.category ? " · " + tag.category : "");
  if (tag.url && safeUrl(tag.url)) { $("t-by").appendChild(document.createTextNode(" · ")); const a = el("a", null, "Website"); a.href = safeUrl(tag.url); a.rel = "noopener"; $("t-by").appendChild(a); }
  $("t-desc").textContent = tag.description || "";
  $("t-price").textContent = tag.price_doge ? doge(toKoinu(tag.price_doge)) : "Pay any amount";
  const b = $("t-badges");
  b.appendChild(el("span", "badge", tag.kind.charAt(0).toUpperCase() + tag.kind.slice(1)));
  b.appendChild(el("span", "badge " + (check.listing && !check.problems.length ? "ok" : "bad"), check.listing && !check.problems.length ? "✓ Signed by the business wallet" : "Signature problem"));
  if (!check.listing || check.problems.length) {
    $("t-warn").appendChild(el("div", "errors", "This ÐTag's signature doesn't match its wallet, so payments are turned off. Don't send DOGE to it. " + check.problems.join(" ")));
    $("paypanel").classList.add("hidden");
  }
  $("addr").textContent = tag.address;
  $("copy-addr").dataset.copy = tag.address;
  $("og-send").href = cat.og_wallet.send;
  $("change-split").href = "create.html?tag=" + encodeURIComponent(tag.id);
  if (tag.price_doge) { $("amt").value = fmtDoge(toKoinu(tag.price_doge)); $("amt").readOnly = true; }
  $("amt").addEventListener("input", drawPay);
  $("check").addEventListener("click", () => checkPayment());
  $("check-tx").addEventListener("click", () => checkPayment($("txid").value));
  $("print").addEventListener("click", () => window.print());
  drawPay(); renderSplit(); tabs(); wireCopy();
  $("tagview").classList.remove("hidden");
})();
