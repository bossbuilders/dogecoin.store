/* Dogecoin.Store static fallback marketplace.
 * No server, no keys, no custody. Buyers pay merchants directly;
 * payment detection reads the public Dogecoin blockchain only. */
(function () {
  "use strict";

  const KOINU = 100000000n;
  const $ = (id) => document.getElementById(id);
  let catalog = null;
  let current = null; // { merchant, listing, ref, openedAt, amountKoinu, txid }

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
    const s = String(doge).trim();
    if (!/^\d+(\.\d{1,8})?$/.test(s)) return null;
    const [i, f = ""] = s.split(".");
    return BigInt(i) * KOINU + BigInt((f + "00000000").slice(0, 8));
  }
  function fmtDoge(k) {
    const i = k / KOINU, f = (k % KOINU).toString().padStart(8, "0").replace(/0+$/, "");
    return f ? `${i}.${f}` : `${i}`;
  }
  function newRef() {
    const a = new Uint8Array(5); crypto.getRandomValues(a);
    return "DS-" + Array.from(a, (b) => b.toString(36).padStart(2, "0")).join("").slice(0, 8).toUpperCase();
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
  async function isDogeAddress(addr) {
    if (!/^[DA9][1-9A-HJ-NP-Za-km-z]{25,34}$/.test(addr || "")) return false;
    const raw = b58decode(addr);
    if (!raw || raw.length !== 25) return false;
    if (raw[0] !== 0x1e && raw[0] !== 0x16) return false;
    const chk = await sha256(await sha256(raw.slice(0, 21)));
    return chk.slice(0, 4).every((v, i) => v === raw[21 + i]);
  }

  // ---------- BossOS status probe ----------
  async function probePrimary() {
    const box = $("status"), txt = $("status-text"), link = $("status-link");
    const p = catalog && catalog.primary;
    if (!p) return;
    link.href = safeUrl(p.url) || "#";
    const ctl = new AbortController();
    const t = setTimeout(() => ctl.abort(), 6000);
    let up = false;
    try {
      const r = await fetch(p.health, { mode: "cors", cache: "no-store", signal: ctl.signal });
      up = r.ok;
    } catch (e) {
      if (!ctl.signal.aborted) {
        // No CORS header on the health endpoint: an opaque response still proves the host answered.
        try { await fetch(p.health, { mode: "no-cors", cache: "no-store", signal: ctl.signal }); up = true; } catch (_) { up = false; }
      }
    } finally { clearTimeout(t); }
    box.classList.remove("checking");
    if (up) {
      box.classList.add("up");
      txt.textContent = `${p.name} is online — full features (wallet, NFTs, DAO) are available there.`;
      link.classList.remove("hidden");
    } else {
      box.classList.add("down");
      txt.textContent = `${p.name} is unreachable right now. Dogecoin.Store fallback mode: you can still pay merchants directly.`;
    }
  }

  // ---------- marketplace ----------
  function allItems() {
    const out = [];
    for (const m of catalog.merchants || []) for (const l of m.listings || []) out.push({ m, l });
    return out;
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
      const tags = el("div");
      tags.appendChild(el("span", "badge", m.category || "Other"));
      if (m.verified) tags.appendChild(el("span", "badge v", "BossOS verified"));
      if (l.kind === "nft") tags.appendChild(el("span", "badge", "NFT"));
      c.appendChild(tags);
      c.appendChild(el("h3", null, l.title));
      c.appendChild(el("div", "by", "by " + m.name));
      if (l.description) c.appendChild(el("p", "muted small", l.description));
      const priced = l.price_doge != null && toKoinu(l.price_doge) != null;
      c.appendChild(el("div", "price", priced ? `Ð ${fmtDoge(toKoinu(l.price_doge))}` : "Price on request"));
      const b = el("button", "btn primary", m.address ? "Pay with DOGE" : "Payments not set up yet");
      b.type = "button";
      if (!m.address) b.disabled = true; else b.addEventListener("click", () => openPay(m, l));
      c.appendChild(b);
      grid.appendChild(c);
    }
  }

  // ---------- payment ----------
  function payUri() {
    const amt = toKoinu($("p-amount").value);
    current.amountKoinu = amt && amt > 0n ? amt : null;
    const params = new URLSearchParams();
    if (current.amountKoinu) params.set("amount", fmtDoge(current.amountKoinu));
    params.set("label", current.merchant.name);
    params.set("message", `${current.listing.title} ${current.ref}`);
    return `dogecoin:${current.merchant.address}?${params.toString().replace(/\+/g, "%20")}`;
  }
  function drawQr() {
    const uri = payUri();
    $("p-open").href = uri;
    const qr = qrcode(0, "M"); qr.addData(uri); qr.make();
    const img = el("img"); img.src = qr.createDataURL(6, 2); img.alt = "Payment QR code";
    $("p-qr").replaceChildren(img);
    $("p-check").disabled = !current.amountKoinu;
  }
  async function openPay(m, l) {
    if (!(await isDogeAddress(m.address))) { alertMsg(`${m.name}'s address failed validation; payment disabled.`); return; }
    current = { merchant: m, listing: l, ref: newRef(), openedAt: Date.now(), amountKoinu: null, txid: null };
    $("p-title").textContent = l.title;
    $("p-merchant").textContent = "Sold by " + m.name;
    $("p-addr").textContent = m.address;
    $("p-ref").textContent = current.ref;
    const fixed = l.price_doge != null;
    $("p-amount").value = fixed ? fmtDoge(toKoinu(l.price_doge)) : "";
    $("p-amount").readOnly = fixed;
    $("p-result").textContent = ""; $("p-result").className = "msg";
    $("p-receipt").classList.add("hidden");
    drawQr();
    $("pay").showModal();
  }
  function alertMsg(s) { const g = $("grid"); const p = el("p", "msg err", s); g.prepend(p); setTimeout(() => p.remove(), 6000); }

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
  function downloadReceipt() {
    const rc = {
      type: "dogecoin.store/receipt", version: 1,
      ref: current.ref, merchant_id: current.merchant.id, merchant: current.merchant.name,
      listing_id: current.listing.id, item: current.listing.title,
      pay_to: current.merchant.address, amount_doge: fmtDoge(current.amountKoinu),
      txid: current.txid, confirmations_at_check: current.confirmations,
      explorer: catalog.explorer.tx_url.replace("{txid}", current.txid),
      checked_at: new Date().toISOString()
    };
    const a = el("a"); a.href = URL.createObjectURL(new Blob([JSON.stringify(rc, null, 2)], { type: "application/json" }));
    a.download = `receipt-${current.ref}.json`; document.body.appendChild(a); a.click(); a.remove();
  }

  // ---------- merchant listing generator ----------
  async function genListing() {
    const msg = $("m-msg"), out = $("m-out");
    msg.className = "msg"; msg.textContent = ""; out.classList.add("hidden");
    const name = $("m-name").value.trim(), addr = $("m-addr").value.trim();
    if (!name) { msg.className = "msg err"; msg.textContent = "Add your business name."; return; }
    if (!(await isDogeAddress(addr))) { msg.className = "msg err"; msg.textContent = "That isn't a valid Dogecoin address (should start with D, A or 9)."; return; }
    const price = $("m-price").value.trim();
    if (price && toKoinu(price) == null) { msg.className = "msg err"; msg.textContent = "Price must be a number with up to 8 decimals."; return; }
    const id = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40) || "merchant";
    const entry = {
      id, name, category: $("m-cat").value.trim() || "Other", description: $("m-desc").value.trim(),
      address: addr, verified: false,
      listings: [{ id: id + "-1", title: $("m-item").value.trim() || name, kind: "product", description: "", price_doge: price ? fmtDoge(toKoinu(price)) : null }]
    };
    out.textContent = JSON.stringify(entry, null, 2);
    out.classList.remove("hidden");
    msg.className = "msg ok"; msg.textContent = "Address checks out. Send this to Boss Builders to be added to the marketplace.";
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
    $("p-copy").addEventListener("click", () => navigator.clipboard && navigator.clipboard.writeText(current.merchant.address));
    $("m-gen").addEventListener("click", genListing);
    render();
    probePrimary();
  }
  boot();

  // exposed for tests
  window.__ds = { isDogeAddress, toKoinu, fmtDoge };
})();
