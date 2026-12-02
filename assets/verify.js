// Dogecoin.Store — BossOS-compatible signature verification (browser, no keys).
//
// Reuses the BossOS vendored libraries unchanged:
//   assets/vendor/noble-secp256k1.esm.js  (static/js/vendor in bossbuilders-source)
//   assets/vendor/ripemd160.js
//
// Message hashing matches OG Wallet / DogeKey signing.js `dogeMessageHash`
// (Dogecoin Core "Dogecoin Signed Message:\n"), and action messages match
// utils/doge_action_auth.py `build_action_message` (DOGE-ACTION:v1).
import { Signature, Point } from "./vendor/noble-secp256k1.esm.js";
import { ripemd160 } from "./vendor/ripemd160.js";

export const ACTION_PREFIX = "DOGE-ACTION:v1";
export const LISTING_ACTION = "marketplace.listing.publish";

const enc = new TextEncoder();
const B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";

async function sha256(b) { return new Uint8Array(await crypto.subtle.digest("SHA-256", b)); }

function compactSize(n) {
  if (n < 0xfd) return Uint8Array.of(n);
  if (n <= 0xffff) return Uint8Array.of(0xfd, n & 0xff, (n >>> 8) & 0xff);
  return Uint8Array.of(0xfe, n & 0xff, (n >>> 8) & 0xff, (n >>> 16) & 0xff, (n >>> 24) & 0xff);
}
function concat(...parts) {
  const out = new Uint8Array(parts.reduce((a, p) => a + p.length, 0));
  let o = 0; for (const p of parts) { out.set(p, o); o += p.length; }
  return out;
}
function b58encode(bytes) {
  let n = 0n; for (const b of bytes) n = (n << 8n) | BigInt(b);
  let s = ""; while (n > 0n) { s = B58[Number(n % 58n)] + s; n /= 58n; }
  for (const b of bytes) { if (b === 0) s = "1" + s; else break; }
  return s;
}

export async function dogeMessageHash(message) {
  const p = enc.encode("Dogecoin Signed Message:\n");
  const m = enc.encode(String(message));
  return sha256(await sha256(concat(compactSize(p.length), p, compactSize(m.length), m)));
}

// Python json.dumps(sort_keys=True, separators=(",",":"), ensure_ascii=False)
// for the value types BossOS actions use (objects, arrays, strings, ints, bools, null).
export function canonicalJson(v) {
  if (v === null || typeof v === "boolean" || typeof v === "string") return JSON.stringify(v);
  if (typeof v === "number") {
    if (!Number.isSafeInteger(v)) throw new Error("only integers allowed in signed payloads");
    return String(v);
  }
  if (Array.isArray(v)) return "[" + v.map(canonicalJson).join(",") + "]";
  if (typeof v === "object") {
    const keys = Object.keys(v).filter((k) => v[k] !== undefined).sort(cmpCodepoints);
    return "{" + keys.map((k) => JSON.stringify(k) + ":" + canonicalJson(v[k])).join(",") + "}";
  }
  throw new Error("unsupported value in signed payload");
}
// Python sorts str keys by code point; JS default sort is by UTF-16 unit.
function cmpCodepoints(a, b) {
  const A = Array.from(a, (c) => c.codePointAt(0)), B = Array.from(b, (c) => c.codePointAt(0));
  for (let i = 0; i < Math.min(A.length, B.length); i++) if (A[i] !== B[i]) return A[i] - B[i];
  return A.length - B.length;
}

// Mirrors utils/doge_action_auth.py build_action_message(action, address, nonce, timestamp, **payload)
export function buildActionMessage(action, address, nonce, timestamp, payload = {}) {
  const body = { action: String(action), address: String(address), nonce: String(nonce), timestamp: Math.trunc(Number(timestamp)) };
  for (const [k, val] of Object.entries(payload)) if (val !== null && val !== undefined) body[k] = val;
  return ACTION_PREFIX + "\n" + canonicalJson(body);
}

// Fields of a catalog merchant that a listing signature covers.
export function listingPayload(merchant) {
  const m = {};
  for (const [k, v] of Object.entries(merchant)) if (k !== "signature" && v !== undefined) m[k] = v;
  return { merchant: m };
}
export function listingMessage(merchant, sig) {
  return buildActionMessage(LISTING_ACTION, sig.address, sig.nonce, sig.timestamp, listingPayload(merchant));
}

// Verify a base64 Dogecoin Core / OG Wallet compact signature against a P2PKH address.
export async function verifyDogeMessage(address, message, signatureB64) {
  let raw;
  try { raw = Uint8Array.from(atob(String(signatureB64).trim()), (c) => c.charCodeAt(0)); }
  catch (_) { return false; }
  if (raw.length !== 65) return false;
  const header = raw[0];
  if (header < 27 || header > 34) return false;
  const compressed = header >= 31;
  const recovery = (header - 27) & 3;
  try {
    const sig = Signature.fromCompact(raw.slice(1));
    const hash = await dogeMessageHash(message);
    const pub = Point.fromSignature(hash, sig, recovery).toRawBytes(compressed);
    const h160 = ripemd160(await sha256(pub));
    const payload = concat(Uint8Array.of(0x1e), h160);
    const chk = (await sha256(await sha256(payload))).slice(0, 4);
    return b58encode(concat(payload, chk)) === String(address).trim();
  } catch (_) {
    return false;
  }
}

// Returns {status: "signed"|"unsigned"|"invalid", reason?}
export async function checkMerchantSignature(merchant) {
  const s = merchant.signature;
  if (!s) return { status: "unsigned" };
  if (!s.address || !s.nonce || !s.timestamp || !s.sig) return { status: "invalid", reason: "incomplete signature" };
  if (merchant.controller_address && s.address !== merchant.controller_address)
    return { status: "invalid", reason: "signer is not the controller wallet" };
  const ok = await verifyDogeMessage(s.address, listingMessage(merchant, s), s.sig);
  return ok ? { status: "signed" } : { status: "invalid", reason: "signature does not match listing" };
}

export async function orderHash(text) {
  const h = await sha256(await sha256(enc.encode(text)));
  return Array.from(h, (b) => b.toString(16).padStart(2, "0")).join("");
}

// ---------------- ÐTag: signed split policies ----------------
// A ÐTag is a product/service with its own receiving address. That address signs
// (1) the listing and (2) each split-policy version. Every other stakeholder signs
// an acceptance of the exact policy version (consent), so nobody can be added,
// removed or re-weighted without signing.
export const TAG_LISTING_ACTION = "dtag.listing.publish";
export const TAG_POLICY_ACTION = "dtag.policy.publish";
export const TAG_ACCEPT_ACTION = "dtag.split.accept";
export const LISTING_FIELDS = ["id", "address", "business", "category", "kind", "title", "description", "price_doge", "url", "image"];

const B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
export async function tagIdFor(address) {
  const h = await sha256(enc.encode(String(address)));
  let bits = "", out = "";
  for (const b of h.slice(0, 5)) bits += b.toString(2).padStart(8, "0");
  for (let i = 0; i < 40; i += 5) out += B32[parseInt(bits.slice(i, i + 5), 2)];
  return "DSTAG-" + out;
}
export function listingCore(tag) {
  const o = {};
  for (const k of LISTING_FIELDS) if (tag[k] !== undefined && tag[k] !== null && tag[k] !== "") o[k] = tag[k];
  return o;
}
export function policyCore(tag, v) {
  return { tag_id: tag.id, address: tag.address, version: v.version, effective_from: v.effective_from,
           allocations: v.allocations.map((a) => ({ name: a.name, role: a.role, address: a.address, bps: a.bps })) };
}
export async function policyHash(tag, v) {
  const h = await sha256(await sha256(enc.encode(canonicalJson(policyCore(tag, v)))));
  return Array.from(h, (b) => b.toString(16).padStart(2, "0")).join("");
}
export function tagListingMessage(tag, sig) {
  return buildActionMessage(TAG_LISTING_ACTION, tag.address, sig.nonce, sig.timestamp, { listing: listingCore(tag) });
}
export function tagPolicyMessage(tag, v, sig) {
  return buildActionMessage(TAG_POLICY_ACTION, tag.address, sig.nonce, sig.timestamp, { policy: policyCore(tag, v) });
}
export async function tagAcceptMessage(tag, v, stakeholderAddress, sig) {
  const a = v.allocations.find((x) => x.address === stakeholderAddress);
  return buildActionMessage(TAG_ACCEPT_ACTION, stakeholderAddress, sig.nonce, sig.timestamp,
    { accept: { tag_id: tag.id, tag_address: tag.address, version: v.version, bps: a ? a.bps : 0, policy_hash: await policyHash(tag, v) } });
}

/** Full check of a ÐTag record. Returns {ok, listing, versions:[{version, status, problems, waitingFor}]} */
export async function checkTag(tag) {
  const out = { ok: false, problems: [], versions: [] };
  if (tag.id !== await tagIdFor(tag.address)) out.problems.push("The tag ID doesn't belong to its address.");
  const ls = tag.listing_signature;
  out.listing = !!(ls && await verifyDogeMessage(tag.address, tagListingMessage(tag, ls), ls.sig));
  if (!out.listing) out.problems.push("The listing isn't signed by the tag's wallet.");
  let lastFrom = -1;
  for (const v of tag.versions || []) {
    const r = { version: v.version, status: "active", problems: [], waitingFor: [] };
    const total = v.allocations.reduce((s, a) => s + a.bps, 0);
    if (total !== 10000 || v.allocations.some((a) => !Number.isInteger(a.bps) || a.bps <= 0)) r.problems.push("Shares don't add up to exactly 100%.");
    if (new Set(v.allocations.map((a) => a.address)).size !== v.allocations.length) r.problems.push("A stakeholder appears twice.");
    if (v.effective_from <= lastFrom) r.problems.push("Versions must start in order.");
    lastFrom = v.effective_from;
    const ps = v.signature;
    if (!(ps && await verifyDogeMessage(tag.address, tagPolicyMessage(tag, v, ps), ps.sig))) r.problems.push("This split isn't signed by the tag's wallet.");
    else if (v.effective_from < ps.timestamp) r.problems.push("A split can't start before it was signed.");
    for (const a of v.allocations) {
      if (a.address === tag.address) continue;
      const acc = (v.accepts || []).find((x) => x.address === a.address);
      if (!(acc && await verifyDogeMessage(a.address, await tagAcceptMessage(tag, v, a.address, acc), acc.sig))) r.waitingFor.push(a.name || a.address);
    }
    r.status = r.problems.length ? "invalid" : r.waitingFor.length ? "pending" : "active";
    out.versions.push(r);
  }
  out.ok = out.listing && !out.problems.length && out.versions.some((v) => v.status === "active");
  return out;
}
/** Only fully signed and accepted versions count for the ledger. A version starts at its
 *  effective_from or when its last stakeholder signed, whichever is later — so a split never
 *  applies to sales made before everyone agreed to it. */
export function activeVersions(tag, check) {
  const ok = new Set(check.versions.filter((v) => v.status === "active").map((v) => v.version));
  return (tag.versions || []).filter((v) => ok.has(v.version)).map((v) => ({
    ...v,
    effective_from: Math.max(v.effective_from, ...(v.accepts || []).map((a) => Number(a.timestamp) || 0)),
  }));
}

window.DSVerify = { ACTION_PREFIX, LISTING_ACTION, dogeMessageHash, canonicalJson, buildActionMessage,
  listingPayload, listingMessage, verifyDogeMessage, checkMerchantSignature, orderHash,
  tagIdFor, tagListingMessage, tagPolicyMessage, tagAcceptMessage, policyHash, checkTag };
