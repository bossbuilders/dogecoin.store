// Shared helpers for Dogecoin.Store pages. No keys, no network beyond what callers do.
export const KOINU = 100000000n;
export const $ = (id) => document.getElementById(id);

export function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}
export function safeUrl(u) {
  try { const x = new URL(u, location.href); return (x.protocol === "https:" || x.origin === location.origin) ? x.href : null; }
  catch (_) { return null; }
}
export function toKoinu(doge) {
  const s = String(doge ?? "").trim();
  if (!/^\d+(\.\d{1,8})?$/.test(s)) return null;
  const [i, f = ""] = s.split(".");
  return BigInt(i) * KOINU + BigInt((f + "00000000").slice(0, 8));
}
export function fmtDoge(k) {
  const i = k / KOINU, f = (k % KOINU).toString().padStart(8, "0").replace(/0+$/, "");
  return f ? `${i}.${f}` : `${i}`;
}
export function dogeText8(k) { return `${k / KOINU}.${(k % KOINU).toString().padStart(8, "0")}`; }
export function rand(nBytes) {
  const a = new Uint8Array(nBytes); crypto.getRandomValues(a);
  return Array.from(a, (b) => b.toString(16).padStart(2, "0")).join("");
}

// Dogecoin address validation: base58check, P2PKH 0x1e (D…) or P2SH 0x16 (9…/A…).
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
export async function addressVersion(addr) {
  if (!/^[DA9][1-9A-HJ-NP-Za-km-z]{25,34}$/.test(addr || "")) return null;
  const raw = b58decode(addr);
  if (!raw || raw.length !== 25 || (raw[0] !== 0x1e && raw[0] !== 0x16)) return null;
  const chk = await sha256(await sha256(raw.slice(0, 21)));
  return chk.slice(0, 4).every((v, i) => v === raw[21 + i]) ? raw[0] : null;
}
export async function isDogeAddress(a) { return (await addressVersion(a)) !== null; }
export async function isP2PKH(a) { return (await addressVersion(a)) === 0x1e; }

export async function loadCatalog() {
  const r = await fetch(new URL("../data/catalog.json", import.meta.url), { cache: "no-store" });
  if (!r.ok) throw new Error("catalog HTTP " + r.status);
  return r.json();
}

// ---- display helpers shared by ÐTag pages ----
export function doge(k, places) {
  const v = BigInt(k);
  const neg = v < 0n, a = neg ? -v : v;
  const whole = (a / KOINU).toLocaleString("en-US");
  let f = (a % KOINU).toString().padStart(8, "0");
  f = places === undefined ? f.replace(/0+$/, "") : f.slice(0, places).replace(/0+$/, "");
  return (neg ? "−" : "") + "Ð " + whole + (f ? "." + f : "");
}
export function pct(bps) { return (bps / 100).toLocaleString("en-US", { maximumFractionDigits: 2 }) + "%"; }
export function shortAddr(a) { return a ? a.slice(0, 6) + "…" + a.slice(-5) : ""; }
export function when(t) {
  if (!t) return "pending";
  return new Date(t * 1000).toLocaleString(undefined, { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}
export function qrDataUrl(text, cell = 6) {
  const q = qrcode(0, "M"); q.addData(text); q.make();
  return q.createDataURL(cell, 2);
}
export function wireCopy(root = document) {
  root.querySelectorAll("[data-copy]").forEach((b) => {
    if (b.dataset.wired) return;
    b.dataset.wired = "1";
    b.addEventListener("click", () => {
      const label = b.textContent;
      navigator.clipboard?.writeText(b.dataset.copy).then(() => { b.textContent = "Copied"; setTimeout(() => (b.textContent = label), 1400); }, () => {});
    });
  });
}
export function copyBtn(text, label = "Copy") {
  const b = el("button", "btn ghost sm", label); b.type = "button"; b.dataset.copy = text; return b;
}
export function b64urlEncode(str) {
  const bytes = new TextEncoder().encode(str);
  let bin = ""; for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
export function b64urlDecode(s) {
  const bin = atob(s.replace(/-/g, "+").replace(/_/g, "/"));
  return new TextDecoder().decode(Uint8Array.from(bin, (c) => c.charCodeAt(0)));
}
