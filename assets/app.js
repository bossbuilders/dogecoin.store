/* Dogecoin.Store — static, non-custodial marketplace for the BossOS ecosystem.
 *
 * Speaks BossOS protocols without needing a BossOS server:
 *   - Merchant listings are DOGE-ACTION:v1 messages signed by the merchant's
 *     controller wallet (OG Wallet / DogeKey or Dogecoin Core) — verified here.
 *   - Checkouts produce BossPay-shaped Payment Intents (BUY / TIP) with
 *     "ACTION|H:<hash>" OP_RETURN proofs, as described in NewFeaturesReadMe.
 *   - Receipts carry the intent + on-chain evidence so BossOS can verify and
 *     record them (BossLedger) when it is online.
 * No private keys, no custody, no server. */
import * as V from "./verify.js";

const KOINU = 100000000n;
const $ = (id) => document.getElementById(id);
let catalog = null;
const sigState = new Map(); // merchant.id -> {status, reason}
let primaryUp = false;
let current = null;

// ---------- helpers ----------
function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}
function safeUrl(u) {
  try { const x = new URL(u, location.href); return (x.protocol === "https:" || x.origin === location.origin) ? x.href : null; }
  catch (_) { return null; }
}
function toKoinu(doge) {
  const s = String(doge ?? "").trim();
  if (!/^\d+(\.\d{1,8})?$/.test(s)) return null;
  const [i, f = ""] = s.split(".");
  return BigInt(i) * KOINU + BigInt((f + "00000000").slice(0, 8));
}
function fmtDoge(k) {
  const i = k / KOINU, f = (k % KOINU).toString().padStart(8, "0").replace(/0+$/, "");
  return f ? `${i}.${f}` : `${i}`;
}
function dogeText8(k) { return `${k / KOINU}.${(k % KOINU).toString().padStart(8, "0")}`; }
function rand(nBytes) {
  const a = new Uint8Array(nBytes); crypto.getRandomValues(a);
  return Array.from(a, (b) => b.toString(16).padStart(2, "0")).join("");
}
function newRef() { return "DS-" + rand(5).toUpperCase().slice(0, 8); }
function primaryLink(path) {
  const base = catalog?.primary?.url;
  return base ? safeUrl(base.replace(/\/$/, "") + path) : null;
}

// ---------- Dogecoin address validation (base58check, P2PKH 0x1e / P2SH 0x16) ----------
const B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";
function b58decode(s) {
  let n = 0n;
  for (const c of s) { const v = B58.indexOf(c); if (v < 0) return null; n = n * 58n + BigInt(v); }
  const bytes = [];
  while (n > 0n) { bytes.unshift(Number(n & 255n)); n >>= 8n; }
  for (const c of s) { if (c === "1") bytes.unshift(0); else break; }
  return new Uint8Array(bytes);
}
async function sha256(b) { return new Uint8Array(await crypto.subtle.digest("SHA-256", b)); }
async function addressVersion(addr) {
  if (!/^[DA9][1-9A-HJ-NP-Za-km-z]{25,34}$/.test(addr || "")) return null;
  const raw = b58decode(addr);
  if (!raw || raw.length !== 25 || (raw[0] !== 0x1e && raw[0] !== 0x16)) return null;
  const chk = await sha256(await sha256(raw.slice(0, 21)));
  return chk.slice(0, 4).every((v, i) => v === raw[21 + i]) ? raw[0] : null;
}
async function isDogeAddress(a) { return (await addressVersion(a)) !== null; }
async function isP2PKH(a) { return (await addressVersion(a)) === 0x1e; }

// ---------- BossOS status probe ----------
async function probePrimary() {
  const box = $("status"), txt = $("status-text"), link = $("status-link");
  const p = catalog.primary;
  link.href = safeUrl(p.url) || "#";
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), 6000);
  try {
    const r = await fetch(p.health, { mode: "cors", cache: "no-store", signal: ctl.signal });
    primaryUp = r.ok;
  } catch (e) {
    if (!ctl.signal.aborted) {
      try { await fetch(p.health, { mode: "no-cors", cache: "no-store", signal: ctl.signal }); primaryUp = true; } catch (_) { primaryUp = false; }
    }
  } finally { clearTimeout(t); }
  box.classList.remove("checking");
  box.classList.add(primaryUp ? "up" : "down");
  txt.textContent = primaryUp
    ? `${p.name} is online — OG Wallet, NFTs and DAO tools are available there.`
    : `${p.name} is unreachable right now. Fallback mode: you can still pay merchants directly.`;
  link.classList.toggle("hidden", !primaryUp);
  render();
}

// ---------- marketplace ----------
function allItems() {
  const out = [];
  for (const m of catalog.merchants || []) for (const l of m.listings || []) out.push({ m, l });
  return out;
}
function sigBadge(m) {
  const s = sigState.get(m.id) || { status: "checking" };
  if (s.status === "signed") return el("span", "badge ok", "✓ Signed by owner wallet");
  if (s.status === "invalid") return el("span", "badge bad", "Signature invalid");
  if (s.status === "unsigned") return el("span", "badge", "Unsigned listing");
  return el("span", "badge", "Checking signature…");
}
function payable(m) {
  const s = sigState.get(m.id);
  return !!m.address && s && s.status !== "invalid" && s.status !== "checking";
}
function render() {
  const q = $("q").value.trim().toLowerCase(), cat = $("cat").value;
  const grid = $("grid"); grid.textContent = "";
  const items = allItems().filter(({ m, l }) =>
    (!cat || m.category === cat) &&
    (!q || [m.name, m.category, m.description, l.title, l.description].join(" ").toLowerCase().includes(q)));
  if (!items.length) { grid.appendChild(el("p", "muted", "No matches.")); return; }
  for (const { m, l } of items) {
    const c = el("article", "card");
    const imgSrc = l.image || m.image;
    const img = imgSrc ? safeUrl(imgSrc) : null;
    if (img) { const i = el("img"); i.src = img; i.alt = ""; i.loading = "lazy"; c.appendChild(i); }
    const tags = el("div", "tags");
    tags.appendChild(el("span", "badge", m.category || "Other"));
    if (l.kind === "nft") tags.appendChild(el("span", "badge", "NFT"));
    if (m.verified) tags.appendChild(el("span", "badge v", "Listed by Boss Builders"));
    tags.appendChild(sigBadge(m));
    c.appendChild(tags);
    c.appendChild(el("h3", null, l.title));
    c.appendChild(el("div", "by", "by " + m.name));
    if (l.description) c.appendChild(el("p", "muted small", l.description));

    const links = el("div", "links small");
    if (primaryUp && l.nft_id) { const a = el("a", null, "DogeExplorer ↗"); a.href = primaryLink("/explorer/nft/" + encodeURIComponent(l.nft_id)); links.appendChild(a); }
    if (primaryUp && (l.dtag || m.dtag)) { const a = el("a", null, "ÐTag ↗"); a.href = primaryLink("/tag/" + encodeURIComponent(l.dtag || m.dtag)); links.appendChild(a); }
    if (m.url && safeUrl(m.url)) { const a = el("a", null, "Website ↗"); a.href = safeUrl(m.url); a.rel = "noopener"; links.appendChild(a); }
    if (links.childNodes.length) c.appendChild(links);

    const priced = l.price_doge != null && toKoinu(l.price_doge) != null;
    c.appendChild(el("div", "price", priced ? `Ð ${fmtDoge(toKoinu(l.price_doge))}` : "Price on request"));
    const row = el("div", "row tight");
    const s = sigState.get(m.id);
    const label = !m.address ? "Payments not set up yet"
      : s && s.status === "invalid" ? "Payments blocked" : "Pay with DOGE";
    const b = el("button", "btn primary grow", label); b.type = "button";
    if (!payable(m)) b.disabled = true; else b.addEventListener("click", () => openPay(m, l, "BUY"));
    row.appendChild(b);
    if (m.tip_jar && payable(m)) {
      const t = el("button", "btn ghost", "Tip"); t.type = "button";
      t.addEventListener("click", () => openPay(m, { id: "tip", title: "Tip " + m.name, kind: "tip", price_doge: null }, "TIP"));
      row.appendChild(t);
    }
    c.appendChild(row);
    if (s && s.status === "invalid") c.appendChild(el("p", "small warn", "This listing's signature doesn't match its owner wallet, so payments are blocked: " + s.reason + "."));
    grid.appendChild(c);
  }
}

// ---------- payment (BossPay-compatible intents) ----------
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
  // Shape matches BossPay normalizeIntent() in static/js/pay.bind.js.
  current.intent = {
    intent_id: current.ref,
    type: current.type,
    amount_doge: dogeText8(current.amountKoinu),
    amount_sats: current.amountKoinu.toString(),
    recipient_address: current.merchant.address,
    op_return_text: `${current.type}|H:${hash}`,
    resume_url: null,
    resume_body_key: "payment_txid",
    expected_wallet_address: null,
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
  const img = el("img"); img.src = qr.createDataURL(6, 2); img.alt = "Payment QR code";
  $("p-qr").replaceChildren(img);
  $("p-check").disabled = !current.amountKoinu;
  $("p-proof").textContent = current.intent ? current.intent.op_return_text : "—";
  $("p-copy-intent").disabled = !current.intent;
}
async function openPay(m, l, type) {
  if (!(await isDogeAddress(m.address))) { flash(`${m.name}'s address failed validation; payment disabled.`); return; }
  current = { merchant: m, listing: l, type, ref: newRef(), createdAt: Math.floor(Date.now() / 1000), openedAt: Date.now(), amountKoinu: null, txid: null };
  $("p-title").textContent = l.title;
  $("p-merchant").textContent = (type === "TIP" ? "Tip goes to " : "Sold by ") + m.name;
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
function flash(s) { const g = $("grid"); const p = el("p", "msg err", s); g.prepend(p); setTimeout(() => p.remove(), 6000); }

async function checkPayment() {
  const res = $("p-result");
  if (!current || !current.amountKoinu) return;
  res.className = "msg"; res.textContent = "Checking the Dogecoin blockchain…";
  const api = catalog.explorer.address_api.replace("{address}", encodeURIComponent(current.merchant.address));
  try {
    const r = await fetch(api, { cache: "no-store" });
    if (!r.ok) throw new Error("explorer HTTP " + r.status);
    const d = await r.json();
    const since = current.openedAt - 10 * 60 * 1000;
    const refs = [...(d.unconfirmed_txrefs || []), ...(d.txrefs || [])];
    const hit = refs.find((t) => t.tx_input_n === -1 &&
      BigInt(t.value) === current.amountKoinu &&
      Date.parse(t.received || t.confirmed || 0) >= since);
    if (!hit) { res.textContent = "No matching payment yet. Dogecoin usually shows a payment within a minute — try again shortly."; return; }
    current.txid = hit.tx_hash;
    current.confirmations = hit.confirmations || 0;
    res.className = "msg ok";
    res.textContent = `Payment found (${current.confirmations} confirmation${current.confirmations === 1 ? "" : "s"}). Keep your receipt.`;
    $("p-receipt").classList.remove("hidden");
  } catch (e) {
    res.className = "msg err";
    res.textContent = "Couldn't reach the blockchain explorer. Your payment is still valid — keep your order reference and transaction ID.";
  }
}
function download(name, obj) {
  const a = el("a"); a.href = URL.createObjectURL(new Blob([JSON.stringify(obj, null, 2)], { type: "application/json" }));
  a.download = name; document.body.appendChild(a); a.click(); a.remove();
}
function downloadReceipt() {
  download(`receipt-${current.ref}.json`, {
    type: "dogecoin.store/receipt", version: 2,
    ref: current.ref, order_hash: current.orderHash, order: current.order,
    payment_intent: current.intent,
    evidence: {
      txid: current.txid, confirmations_at_check: current.confirmations,
      explorer: catalog.explorer.tx_url.replace("{txid}", current.txid),
      matched_by: "recipient+exact_amount+time_window", checked_at: new Date().toISOString()
    },
    merchant_signature: sigState.get(current.merchant.id)?.status || "unknown"
  });
}

// ---------- merchant onboarding: build + sign a DOGE-ACTION:v1 listing ----------
let draft = null;
async function genListing() {
  const msg = $("m-msg"), out = $("m-out");
  msg.className = "msg"; msg.textContent = ""; out.classList.add("hidden");
  $("m-sign").classList.add("hidden");
  const name = $("m-name").value.trim(), ctrl = $("m-ctrl").value.trim();
  const payTo = $("m-addr").value.trim() || ctrl;
  const fail = (t) => { msg.className = "msg err"; msg.textContent = t; };
  if (!name) return fail("Add your business name.");
  if (!(await isP2PKH(ctrl))) return fail("Controller wallet must be a valid Dogecoin address starting with D (the wallet you sign with).");
  if (!(await isDogeAddress(payTo))) return fail("Payment address isn't a valid Dogecoin address (D… wallet or 9…/A… treasury).");
  const price = $("m-price").value.trim();
  if (price && toKoinu(price) == null) return fail("Price must be a number with up to 8 decimals.");
  const id = name.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40) || "merchant";
  const m = {
    id, name, category: $("m-cat").value.trim() || "Other", description: $("m-desc").value.trim(),
    controller_address: ctrl, address: payTo, tip_jar: $("m-tip").checked, verified: false,
    listings: [{ id: id + "-1", title: $("m-item").value.trim() || name, kind: "product", description: "", price_doge: price ? fmtDoge(toKoinu(price)) : null }]
  };
  const sig = { address: ctrl, nonce: rand(12), timestamp: Math.floor(Date.now() / 1000) };
  draft = { m, sig, message: V.listingMessage(m, sig) };
  $("m-tosign").textContent = draft.message;
  $("m-sig").value = "";
  $("m-sign").classList.remove("hidden");
  msg.className = "msg ok"; msg.textContent = "Step 2: sign the message below with your controller wallet.";
}
async function finishListing() {
  const msg = $("m-msg"), out = $("m-out");
  const sigB64 = $("m-sig").value.trim();
  if (!draft) return;
  if (!(await V.verifyDogeMessage(draft.sig.address, draft.message, sigB64))) {
    msg.className = "msg err"; msg.textContent = "That signature doesn't verify for your controller wallet. Sign the exact message, including the first line."; return;
  }
  const entry = { ...draft.m, signature: { ...draft.sig, sig: sigB64 } };
  out.textContent = JSON.stringify(entry, null, 2);
  out.classList.remove("hidden");
  msg.className = "msg ok"; msg.textContent = "Signature verified ✓ Send this to Boss Builders (or open a pull request) to go live.";
}

// ---------- boot ----------
async function boot() {
  try {
    const r = await fetch("data/catalog.json", { cache: "no-store" });
    catalog = await r.json();
  } catch (e) {
    $("grid").replaceChildren(el("p", "msg err", "Couldn't load the catalog."));
    return;
  }
  const cats = [...new Set((catalog.merchants || []).map((m) => m.category).filter(Boolean))].sort();
  for (const c of cats) { const o = el("option", null, c); o.value = c; $("cat").appendChild(o); }
  $("q").addEventListener("input", render);
  $("cat").addEventListener("change", render);
  $("p-amount").addEventListener("input", drawQr);
  $("p-check").addEventListener("click", checkPayment);
  $("p-receipt").addEventListener("click", downloadReceipt);
  $("p-copy").addEventListener("click", () => navigator.clipboard?.writeText(current.merchant.address));
  $("p-copy-intent").addEventListener("click", () => current.intent && navigator.clipboard?.writeText(JSON.stringify(current.intent, null, 2)));
  $("m-gen").addEventListener("click", genListing);
  $("m-verify").addEventListener("click", finishListing);
  $("m-copy").addEventListener("click", () => draft && navigator.clipboard?.writeText(draft.message));
  render();
  await Promise.all((catalog.merchants || []).map(async (m) => sigState.set(m.id, await V.checkMerchantSignature(m))));
  render();
  probePrimary();
}
boot();
window.__ds = { isDogeAddress, isP2PKH, toKoinu, fmtDoge, V };
