// Create a ÐTag (or a new split version for an existing one). Everything is signed in the
// user's own wallet (OG Wallet "Sign Message" or any Dogecoin wallet); nothing leaves the page
// until the user chooses to publish. Drafts are kept in this browser so acceptances can take days.
import * as V from "./verify.js";
import { $, el, rand, toKoinu, fmtDoge, isP2PKH, safeUrl, loadCatalog, wireCopy, copyBtn, b64urlEncode } from "./common.js";
import { validateAllocations } from "./ledger.js";
import { probeBossOS } from "./site.js";

const ROLES = [["owner", "Business"], ["creator", "Creator / maker"], ["supplier", "Supplier"], ["referral", "Referrer"], ["partner", "Partner"], ["staff", "Team"], ["charity", "Cause"]];
const DRAFT_KEY = "dstag-draft";
let cat, existing = null, draft = null;

function store(v) { try { v ? localStorage.setItem(DRAFT_KEY, JSON.stringify(v)) : localStorage.removeItem(DRAFT_KEY); } catch (_) {} }
function restore() { try { return JSON.parse(localStorage.getItem(DRAFT_KEY) || "null"); } catch (_) { return null; } }
function msg(id, text, kind) { const m = $(id); m.className = "msg" + (kind ? " " + kind : ""); m.textContent = text; }

// ---------- step 2: stakeholder rows ----------
function addRow(s = {}, locked = false) {
  const row = el("div", "stake-row");
  const f = (label, input) => { const d = el("div", "field"); const l = el("label", null, label); d.appendChild(l); d.appendChild(input); return d; };
  const name = el("input"); name.value = s.name || ""; name.maxLength = 60; name.className = "s-name";
  const role = el("select"); role.className = "s-role";
  for (const [v, l] of ROLES) { const o = el("option", null, l); o.value = v; if ((s.role || (locked ? "owner" : "creator")) === v) o.selected = true; role.appendChild(o); }
  const addr = el("input"); addr.value = s.address || ""; addr.className = "s-addr"; addr.spellcheck = false; addr.placeholder = "D…";
  const share = el("input"); share.type = "number"; share.min = "0.01"; share.max = "100"; share.step = "0.01"; share.className = "s-pct"; share.value = s.bps ? s.bps / 100 : "";
  const d = f("Address", addr); d.className = "field addr";
  row.append(f("Name", name), f("Role", role), d, f("Share %", share));
  if (locked) { addr.readOnly = true; role.disabled = true; row.dataset.owner = "1"; row.appendChild(el("span")); }
  else { const x = el("button", "link", "Remove"); x.type = "button"; x.addEventListener("click", () => { row.remove(); total(); }); row.appendChild(x); }
  [name, addr, share].forEach((i) => i.addEventListener("input", total));
  $("stakes").appendChild(row);
  total();
}
function rows() {
  return [...document.querySelectorAll(".stake-row")].map((r) => ({
    name: r.querySelector(".s-name").value.trim(), role: r.querySelector(".s-role").value,
    address: r.dataset.owner ? $("address").value.trim() : r.querySelector(".s-addr").value.trim(),
    bps: Math.round(parseFloat(r.querySelector(".s-pct").value || "0") * 100),
  }));
}
function total() {
  const owner = document.querySelector(".stake-row[data-owner] .s-addr");
  if (owner) owner.value = $("address").value.trim();
  const t = rows().reduce((s, r) => s + r.bps, 0);
  const n = $("total"); n.textContent = "Total " + (t / 100) + "%"; n.className = "total-line " + (t === 10000 ? "ok" : "bad");
}

// ---------- prepare the draft ----------
async function prepare() {
  const L = {
    business: $("business").value.trim(), category: $("category").value.trim(), kind: $("kind").value, title: $("title").value.trim(),
    description: $("description").value.trim(), price_doge: $("price").value.trim() ? fmtDoge(toKoinu($("price").value.trim()) || 0n) : null,
    url: $("url").value.trim() || null, address: $("address").value.trim(),
  };
  if (!L.business || !L.title) return msg("s2-msg", "Fill in the business name and the product or service in step 1.", "err");
  if ($("price").value.trim() && !(toKoinu($("price").value.trim()) > 0n)) return msg("s2-msg", "The price needs to be a number above 0 with up to 8 decimals.", "err");
  if (L.url && !(safeUrl(L.url) || "").startsWith("https://")) return msg("s2-msg", "The website needs to start with https://", "err");
  if (!(await isP2PKH(L.address))) return msg("s2-msg", "The ÐTag wallet address must be a Dogecoin address starting with D.", "err");
  if (!existing && (cat.tags || []).some((t) => t.address === L.address)) return msg("s2-msg", "That address already has a ÐTag. Use a new address, or open that ÐTag and change its split.", "err");
  const allocs = rows();
  if (allocs.some((a) => !a.name)) return msg("s2-msg", "Give every stakeholder a name.", "err");
  for (const a of allocs) if (!(await isP2PKH(a.address))) return msg("s2-msg", `${a.name || "A stakeholder"} needs a Dogecoin address starting with D, so they can sign to accept.`, "err");
  const problem = validateAllocations(allocs);
  if (problem) return msg("s2-msg", problem, "err");
  msg("s2-msg", "");
  const now = Math.floor(Date.now() / 1000);
  const tag = existing ? JSON.parse(JSON.stringify(existing)) : { id: await V.tagIdFor(L.address), ...Object.fromEntries(Object.entries(L).filter(([, v]) => v !== null && v !== "")) };
  const prev = (tag.versions || []).at(-1);
  const version = { version: prev ? prev.version + 1 : 1, effective_from: Math.max(now, prev ? prev.effective_from + 1 : 0), allocations: allocs,
                    signature: { nonce: rand(12), timestamp: now }, accepts: [] };
  draft = { tag, version, listingSig: existing ? null : { nonce: rand(12), timestamp: now }, accepts: {} };
  store(draft);
  renderSigning();
}

// ---------- step 3: owner signatures ----------
function sigBlock(id, label, message, onValid) {
  const box = el("div", "panel section-h");
  box.appendChild(el("h3", null, label));
  const pre = el("pre", "msg"); pre.textContent = message; box.appendChild(pre);
  box.appendChild(copyBtn(message, "Copy message"));
  const f = el("div", "field section-h"); const l = el("label", null, "Signature"); l.htmlFor = id;
  const ta = el("textarea"); ta.id = id; ta.rows = 2; ta.spellcheck = false; f.append(l, ta); box.appendChild(f);
  const st = el("p", "msg"); box.appendChild(st);
  const verify = async () => {
    const s = ta.value.trim(); if (!s) { st.textContent = ""; return; }
    const ok = await onValid(s);
    st.className = "msg " + (ok ? "ok" : "err");
    st.textContent = ok ? "✓ Signature verified." : "That signature doesn't match. Sign with the ÐTag's address and copy the whole message, including the first line.";
    if (ok) store(draft);
    updatePublish();
  };
  ta.addEventListener("input", verify);
  return { box, ta, verify };
}

function renderSigning() {
  const { tag, version, listingSig } = draft;
  $("sign").classList.remove("hidden");
  $("og-sign").href = cat.og_wallet.sign;
  const box = $("owner-sigs"); box.textContent = "";
  if (listingSig) {
    const draftTag = { ...tag };
    const b = sigBlock("sig-listing", "Message 1: the listing", V.tagListingMessage(draftTag, listingSig), async (s) => {
      const ok = await V.verifyDogeMessage(tag.address, V.tagListingMessage(draftTag, listingSig), s);
      draft.listingSig.sig = ok ? s : undefined; return ok;
    });
    box.appendChild(b.box); if (listingSig.sig) { b.ta.value = listingSig.sig; b.verify(); }
  }
  const b2 = sigBlock("sig-policy", (listingSig ? "Message 2" : "Message") + ": the split (version " + version.version + ")", V.tagPolicyMessage(tag, version, version.signature), async (s) => {
    const ok = await V.verifyDogeMessage(tag.address, V.tagPolicyMessage(tag, version, version.signature), s);
    draft.version.signature.sig = ok ? s : undefined; return ok;
  });
  box.appendChild(b2.box); if (version.signature.sig) { b2.ta.value = version.signature.sig; b2.verify(); }
  wireCopy(box);
  renderAccepts();
  $("sign").scrollIntoView({ behavior: "smooth" });
}

// ---------- step 4: stakeholder acceptance ----------
function acceptLink(address) {
  const { tag, version } = draft;
  const payload = { t: { id: tag.id, address: tag.address, business: tag.business, title: tag.title, kind: tag.kind },
                    v: { version: version.version, effective_from: version.effective_from, allocations: version.allocations }, a: address };
  return new URL("accept.html#" + b64urlEncode(JSON.stringify(payload)), location.href).href;
}
function renderAccepts() {
  const others = draft.version.allocations.filter((a) => a.address !== draft.tag.address);
  $("accept").classList.toggle("hidden", !others.length);
  const box = $("accepts"); box.textContent = "";
  for (const a of others) {
    const p = el("div", "panel section-h");
    p.appendChild(el("h3", null, a.name + " · " + (a.bps / 100) + "%"));
    p.appendChild(el("p", "help mono", a.address));
    const link = acceptLink(a.address);
    p.appendChild(copyBtn(link, "Copy their link"));
    const f = el("div", "field section-h"); const l = el("label", null, "Their acceptance code"); const ta = el("textarea"); ta.rows = 2; ta.spellcheck = false;
    l.htmlFor = ta.id = "acc-" + a.address; f.append(l, ta); p.appendChild(f);
    const st = el("p", "msg"); p.appendChild(st);
    const verify = async () => {
      let code; try { code = JSON.parse(ta.value.trim()); } catch (_) { st.className = "msg err"; st.textContent = ta.value.trim() ? "Paste the whole acceptance code they sent you." : ""; return; }
      const ok = code && code.address === a.address &&
        await V.verifyDogeMessage(a.address, await V.tagAcceptMessage(draft.tag, draft.version, a.address, code), code.sig);
      st.className = "msg " + (ok ? "ok" : "err");
      st.textContent = ok ? "✓ " + a.name + " accepted." : "That code isn't a valid acceptance from " + a.name + " for this split.";
      if (ok) draft.accepts[a.address] = { address: a.address, nonce: code.nonce, timestamp: code.timestamp, sig: code.sig }; else delete draft.accepts[a.address];
      store(draft); updatePublish();
    };
    ta.addEventListener("input", verify);
    if (draft.accepts[a.address]) { ta.value = JSON.stringify(draft.accepts[a.address]); verify(); }
    box.appendChild(p);
  }
  wireCopy(box);
}

// ---------- step 5: publish ----------
function finalTag() {
  const { tag, version, listingSig } = draft;
  const out = JSON.parse(JSON.stringify(tag));
  if (listingSig) out.listing_signature = { ...listingSig };
  const v = JSON.parse(JSON.stringify(version)); v.accepts = Object.values(draft.accepts);
  out.versions = [...(out.versions || []), v];
  return out;
}
async function updatePublish() {
  if (!draft) return;
  const ownerOk = (!draft.listingSig || draft.listingSig.sig) && draft.version.signature.sig;
  $("publish").classList.toggle("hidden", !ownerOk);
  if (!ownerOk) return;
  const t = finalTag();
  const check = await V.checkTag(t);
  const v = check.versions.at(-1);
  $("pub-status").textContent = v.status === "active" ? "✓ Everyone has signed. This split is ready to publish."
    : v.status === "pending" ? "Signed by the business. Still waiting for: " + v.waitingFor.join(", ") + ". You can publish now; the split applies once everyone has signed, and until then sales stay with the business."
    : "Something doesn't verify: " + v.problems.join(" ");
  const json = JSON.stringify(t, null, 2);
  $("json").textContent = json;
  $("copy-json").dataset.copy = json;
  const title = (existing ? "ÐTag split update: " : "New ÐTag: ") + t.title + " (" + t.id + ")";
  let url = `${cat.submit_url}?title=${encodeURIComponent(title)}&body=${encodeURIComponent("```json\n" + json + "\n```\n")}`;
  if (url.length > 7500) url = `${cat.submit_url}?title=${encodeURIComponent(title)}&body=${encodeURIComponent("Paste the ÐTag file here.\n")}`;
  $("submit").href = url;
  wireCopy();
}

// ---------- boot ----------
(async () => {
  cat = await loadCatalog();
  probeBossOS(cat);
  const tid = new URLSearchParams(location.search).get("tag");
  if (tid) {
    existing = (cat.tags || []).find((t) => t.id === tid) || null;
    if (existing) {
      $("c-h").textContent = "Change the split";
      $("c-intro").textContent = "This creates a new split version for " + existing.title + ". Past sales keep the split they were made under. The new split applies once the ÐTag's wallet and every stakeholder have signed.";
      for (const k of ["business", "category", "title", "description", "url", "address"]) { $(k).value = existing[k] || ""; $(k).readOnly = true; }
      $("kind").value = existing.kind; $("kind").disabled = true;
      $("price").value = existing.price_doge || ""; $("price").readOnly = true;
    }
  }
  const last = existing ? (existing.versions || []).at(-1) : null;
  if (last) { last.allocations.forEach((a, i) => addRow(a, i === 0 && a.address === existing.address)); if (!document.querySelector("[data-owner]")) addRow({ name: existing.business, role: "owner", address: existing.address, bps: 0 }, true); }
  else { addRow({ name: "", role: "owner", bps: 10000 }, true); }
  $("business").addEventListener("input", () => { const n = document.querySelector(".stake-row[data-owner] .s-name"); if (n && !n.dataset.touched) n.value = $("business").value; });
  document.querySelector(".stake-row[data-owner] .s-name")?.addEventListener("input", (e) => (e.target.dataset.touched = "1"));
  $("address").addEventListener("input", total);
  $("add").addEventListener("click", () => addRow());
  $("prepare").addEventListener("click", prepare);
  const saved = restore();
  if (saved && ((existing && saved.tag.id === existing.id) || (!existing && !tid))) {
    const n = el("div", "notice"); n.appendChild(document.createTextNode("You have an unfinished ÐTag: " + saved.tag.title + ". "));
    const r = el("button", "link", "Continue it"); r.type = "button";
    r.addEventListener("click", () => { draft = saved; n.remove(); renderSigning(); updatePublish(); });
    const d = el("button", "link", "Discard it"); d.type = "button"; d.addEventListener("click", () => { store(null); n.remove(); });
    n.append(r, document.createTextNode(" · "), d);
    document.querySelector(".page-intro").appendChild(n);
  }
})();
