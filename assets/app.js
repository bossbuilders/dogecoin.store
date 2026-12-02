/* Dogecoin.Store directory + checkout.
 * Built on BossOS protocols without needing a BossOS server:
 *  - listings are DOGE-ACTION:v1 messages signed by each business's wallet (verified here);
 *  - checkout builds BossPay-shaped Payment Intents with "ACTION|H:<hash>" proofs;
 *  - receipts carry the intent + on-chain evidence for BossOS to verify later.
 * No private keys, no custody, no server. */
import * as V from "./verify.js";
import { $, el, safeUrl, toKoinu, fmtDoge, dogeText8, rand, isDogeAddress, loadCatalog } from "./common.js";

let catalog = null;
const sigState = new Map(); // merchant.id -> {status, reason}
let current = null;

// ---------- BossOS status (footer only) ----------
async function probePrimary() {
  const box = $("status"), txt = $("status-text"), p = catalog.primary;
  if (!p || !p.health) { box.classList.add("hidden"); return; }
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), 6000);
  let up = false;
  try {
    const r = await fetch(p.health, { mode: "cors", cache: "no-store", signal: ctl.signal });
    up = r.ok;
  } catch (e) {
    if (!ctl.signal.aborted) {
      try { await fetch(p.health, { mode: "no-cors", cache: "no-store", signal: ctl.signal }); up = true; } catch (_) { up = false; }
    }
  } finally { clearTimeout(t); }
  box.classList.add(up ? "up" : "down");
  txt.textContent = up ? "BossOS is online" : "BossOS is offline. Payments here still work.";
}

// ---------- directory ----------
function payable(m) {
  const s = sigState.get(m.id);
  return !!m.address && !!s && s.status !== "invalid" && s.status !== "checking";
}
function rows() {
  const out = [];
  for (const m of catalog.merchants || []) for (const l of m.listings || []) out.push({ m, l });
  return out;
}
function initials(name) {
  return (name || "?").split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
}
function render() {
  const q = $("q").value.trim().toLowerCase(), cat = $("cat").value;
  const list = $("list"); list.textContent = "";
  const items = rows().filter(({ m, l }) =>
    (!cat || m.category === cat) &&
    (!q || [m.name, m.category, m.description, l.title, l.description].join(" ").toLowerCase().includes(q)));
  if (!items.length) {
    const li = el("li", "empty");
    li.appendChild(el("p", null, q ? `Nothing matches “${$("q").value.trim()}” yet.` : "No businesses in this category yet."));
    const a = el("a", null, "Know a business that takes DOGE? Tell them to list it here");
    a.href = "list.html"; li.appendChild(a);
    list.appendChild(li); return;
  }
  for (const { m, l } of items) {
    const li = el("li", "row");
    const th = el("div", "thumb");
    const imgSrc = l.image || m.image;
    if (imgSrc && safeUrl(imgSrc)) { const i = el("img"); i.src = safeUrl(imgSrc); i.alt = ""; i.loading = "lazy"; th.appendChild(i); }
    else th.textContent = initials(m.name);
    li.appendChild(th);

    const body = el("div");
    body.appendChild(el("h3", null, l.title));
    const meta = [m.name, m.category].filter(Boolean).join(", ");
    body.appendChild(el("p", "meta", meta));
    if (l.description) body.appendChild(el("p", "desc", l.description));
    const links = el("div", "links");
    if (m.url && safeUrl(m.url) && payable(m)) { const a = el("a", null, "Website"); a.href = safeUrl(m.url); a.rel = "noopener"; links.appendChild(a); }
    if (l.nft_id && catalog.primary?.url) { const a = el("a", null, "View in DogeExplorer"); a.href = safeUrl(catalog.primary.url.replace(/\/$/, "") + "/explorer/nft/" + encodeURIComponent(l.nft_id)); links.appendChild(a); }
    if (links.childNodes.length) body.appendChild(links);
    li.appendChild(body);

    const side = el("div", "side");
    const k = l.price_doge != null ? toKoinu(l.price_doge) : null;
    side.appendChild(k != null ? el("span", "price", "Đ " + fmtDoge(k)) : el("span", "price ask", "Price on request"));
    const s = sigState.get(m.id);
    if (payable(m)) {
      if (s.status === "signed") side.appendChild(el("span", "tag", "✓ Wallet verified"));
      const b = el("button", "btn small", "Pay in DOGE"); b.type = "button";
      b.addEventListener("click", () => openPay(m, l, "BUY"));
      side.appendChild(b);
      if (m.tip_jar) {
        const t = el("button", "mini", "Tip"); t.type = "button";
        t.addEventListener("click", () => openPay(m, { id: "tip", title: "Tip " + m.name, kind: "tip", price_doge: null }, "TIP"));
        side.appendChild(t);
      }
    } else if (s && s.status === "invalid") {
      side.appendChild(el("span", "tag bad", "Payments paused: listing changed without the owner's signature"));
    } else if (m.url && safeUrl(m.url)) {
      const a = el("a", "btn small line", "Ask about this"); a.href = safeUrl(m.url); a.rel = "noopener";
      side.appendChild(a);
    }
    li.appendChild(side);
    list.appendChild(li);
  }
}

// ---------- checkout (BossPay-compatible intents) ----------
async function buildIntent() {
  const amount = toKoinu($("p-amount").value);
  current.amountKoinu = amount && amount > 0n ? amount : null;
  if (!current.amountKoinu) { current.intent = null; return null; }
  const order = {
    ref: current.ref, type: current.type, merchant_id: current.merchant.id,
    enterprise_id: current.merchant.enterprise_id || null,
    listing_id: current.listing.id, pay_to: current.merchant.address,
    amount_sats: current.amountKoinu.toString(), created: current.createdAt
  };
  const hash = await V.orderHash(V.canonicalJson(order));
  current.order = order; current.orderHash = hash;
  // Same shape as BossPay normalizeIntent() in BossOS static/js/pay.bind.js.
  current.intent = {
    intent_id: current.ref, type: current.type,
    amount_doge: dogeText8(current.amountKoinu), amount_sats: current.amountKoinu.toString(),
    recipient_address: current.merchant.address,
    op_return_text: `${current.type}|H:${hash}`,
    resume_url: null, resume_body_key: "payment_txid", expected_wallet_address: null,
    metadata: { source: "dogecoin.store", order, item: current.listing.title, merchant: current.merchant.name }
  };
  return current.intent;
}
async function drawQr() {
  await buildIntent();
  const params = new URLSearchParams();
  if (current.amountKoinu) params.set("amount", fmtDoge(current.amountKoinu));
  params.set("label", current.merchant.name);
  params.set("message", `${current.listing.title} ${current.ref}`);
  const uri = `dogecoin:${current.merchant.address}?${params.toString().replace(/\+/g, "%20")}`;
  $("p-open").href = uri;
  const qr = qrcode(0, "M"); qr.addData(uri); qr.make();
  const img = el("img"); img.src = qr.createDataURL(6, 2); img.alt = "QR code to pay " + current.merchant.name;
  $("p-qr").replaceChildren(img);
  $("p-check").disabled = !current.amountKoinu;
  $("p-proof").textContent = current.intent ? current.intent.op_return_text : "Enter an amount first";
  $("p-copy-intent").disabled = !current.intent;
}
async function openPay(m, l, type) {
  if (!(await isDogeAddress(m.address))) return;
  current = { merchant: m, listing: l, type, ref: "DS-" + rand(5).toUpperCase().slice(0, 8), createdAt: Math.floor(Date.now() / 1000), openedAt: Date.now(), amountKoinu: null, txid: null };
  $("p-title").textContent = l.title;
  $("p-merchant").textContent = type === "TIP" ? "Your tip goes straight to " + m.name : "Paid directly to " + m.name;
  $("p-addr").textContent = m.address;
  $("p-ref").textContent = current.ref;
  const fixed = l.price_doge != null;
  $("p-amount").value = fixed ? fmtDoge(toKoinu(l.price_doge)) : "";
  $("p-amount").readOnly = fixed;
  $("p-result").textContent = ""; $("p-result").className = "msg";
  $("p-receipt").classList.add("hidden");
  await drawQr();
  $("pay").showModal();
}
async function checkPayment() {
  const res = $("p-result");
  if (!current || !current.amountKoinu) return;
  res.className = "msg"; res.textContent = "Looking for your payment on the Dogecoin blockchain…";
  const api = catalog.explorer.address_api.replace("{address}", encodeURIComponent(current.merchant.address));
  try {
    const r = await fetch(api, { cache: "no-store" });
    if (!r.ok) throw new Error("explorer HTTP " + r.status);
    const d = await r.json();
    const since = current.openedAt - 10 * 60 * 1000;
    const refs = [...(d.unconfirmed_txrefs || []), ...(d.txrefs || [])];
    const hit = refs.find((t) => t.tx_input_n === -1 && BigInt(t.value) === current.amountKoinu &&
      Date.parse(t.received || t.confirmed || 0) >= since);
    if (!hit) { res.textContent = "No payment yet. It usually shows up within a minute, so try again shortly."; return; }
    current.txid = hit.tx_hash; current.confirmations = hit.confirmations || 0;
    res.className = "msg ok";
    res.textContent = `Payment received (${current.confirmations} confirmation${current.confirmations === 1 ? "" : "s"}). Save your receipt.`;
    $("p-receipt").classList.remove("hidden");
  } catch (e) {
    res.className = "msg err";
    res.textContent = "Couldn't reach the blockchain lookup. If you've paid, your payment is safe: note the order number below and try again later.";
  }
}
function downloadReceipt() {
  const rc = {
    type: "dogecoin.store/receipt", version: 2,
    ref: current.ref, order_hash: current.orderHash, order: current.order, payment_intent: current.intent,
    evidence: { txid: current.txid, confirmations_at_check: current.confirmations,
      explorer: catalog.explorer.tx_url.replace("{txid}", current.txid),
      matched_by: "recipient+exact_amount+time_window", checked_at: new Date().toISOString() },
    merchant_signature: sigState.get(current.merchant.id)?.status || "unknown"
  };
  const a = el("a"); a.href = URL.createObjectURL(new Blob([JSON.stringify(rc, null, 2)], { type: "application/json" }));
  a.download = `receipt-${current.ref}.json`; document.body.appendChild(a); a.click(); a.remove();
}

// ---------- boot ----------
async function boot() {
  try { catalog = await loadCatalog(); }
  catch (e) { $("list").replaceChildren(el("li", "empty msg err", "The business list didn't load. Refresh the page to try again.")); return; }
  const cats = [...new Set((catalog.merchants || []).map((m) => m.category).filter(Boolean))].sort();
  for (const c of cats) { const o = el("option", null, c); o.value = c; $("cat").appendChild(o); }
  $("q").addEventListener("input", render);
  $("cat").addEventListener("change", render);
  $("p-amount").addEventListener("input", drawQr);
  $("p-check").addEventListener("click", checkPayment);
  $("p-receipt").addEventListener("click", downloadReceipt);
  $("p-copy").addEventListener("click", () => navigator.clipboard?.writeText(current.merchant.address));
  $("p-copy-intent").addEventListener("click", () => current.intent && navigator.clipboard?.writeText(JSON.stringify(current.intent, null, 2)));
  if (catalog.contact?.genesis_url && safeUrl(catalog.contact.genesis_url)) $("gen-cta").href = safeUrl(catalog.contact.genesis_url);
  await Promise.all((catalog.merchants || []).map(async (m) => sigState.set(m.id, await V.checkMerchantSignature(m))));
  render();
  probePrimary();
}
boot();
