// "List my business": build a listing, have the owner sign it as a BossOS
// DOGE-ACTION:v1 message, verify the signature, then hand it off for publishing.
import * as V from "./verify.js";
import { $, safeUrl, toKoinu, fmtDoge, rand, isDogeAddress, isP2PKH } from "./common.js";

const SUBMIT_URL = "https://github.com/bossbuilders/dogecoin.store/issues/new";
let draft = null, entry = null;

function say(text, kind) { const m = $("m-msg"); m.className = "msg" + (kind ? " " + kind : ""); m.textContent = text; }

async function prepare() {
  $("m-sign").classList.add("hidden"); $("m-done").classList.add("hidden");
  const name = $("m-name").value.trim(), ctrl = $("m-ctrl").value.trim();
  const payTo = $("m-addr").value.trim() || ctrl;
  if (!name) { say("Add your business name in step 1.", "err"); $("m-name").focus(); return; }
  if (!(await isP2PKH(ctrl))) { say("That isn't a valid Dogecoin address. It should start with D and be 34 characters.", "err"); $("m-ctrl").focus(); return; }
  if (!(await isDogeAddress(payTo))) { say("The payment address isn't a valid Dogecoin address.", "err"); $("m-addr").focus(); return; }
  const price = $("m-price").value.trim();
  if (price && toKoinu(price) == null) { say("Price needs to be a number, like 25 or 12.5.", "err"); $("m-price").focus(); return; }
  const url = $("m-url").value.trim();
  if (url && !(safeUrl(url) || "").startsWith("https://")) { say("Website needs to start with https://", "err"); $("m-url").focus(); return; }
  const id = name.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40) || "business";
  const m = {
    id, name, category: $("m-cat").value.trim() || "Other", description: $("m-desc").value.trim(),
    controller_address: ctrl, address: payTo, tip_jar: $("m-tip").checked, verified: false,
    listings: [{ id: id + "-1", title: $("m-item").value.trim() || name, kind: "product", description: "", price_doge: price ? fmtDoge(toKoinu(price)) : null }]
  };
  if (url) m.url = safeUrl(url);
  const sig = { address: ctrl, nonce: rand(12), timestamp: Math.floor(Date.now() / 1000) };
  draft = { m, sig, message: V.listingMessage(m, sig) };
  $("m-tosign").textContent = draft.message;
  $("m-sig").value = "";
  $("m-sign").classList.remove("hidden");
  say("");
  $("m-tosign").scrollIntoView({ behavior: "smooth", block: "center" });
}

async function verify() {
  if (!draft) return;
  const sigB64 = $("m-sig").value.trim();
  if (!sigB64) { say("Paste the signature your wallet gave you.", "err"); return; }
  if (!(await V.verifyDogeMessage(draft.sig.address, draft.message, sigB64))) {
    say("That signature doesn't match. Make sure you signed with the same address and pasted the whole message, both lines included.", "err"); return;
  }
  entry = { ...draft.m, signature: { ...draft.sig, sig: sigB64 } };
  const json = JSON.stringify(entry, null, 2);
  $("m-out").textContent = json;
  const body = `New business listing for Dogecoin.Store (signature verified in the browser).\n\n\`\`\`json\n${json}\n\`\`\`\n`;
  $("m-submit").href = `${SUBMIT_URL}?title=${encodeURIComponent("Listing: " + entry.name)}&body=${encodeURIComponent(body)}`;
  say("✓ Signature verified. Your wallet is confirmed.", "ok");
  $("m-done").classList.remove("hidden");
  $("m-done").scrollIntoView({ behavior: "smooth", block: "start" });
}

$("m-gen").addEventListener("click", prepare);
$("m-verify").addEventListener("click", verify);
$("m-copy").addEventListener("click", () => draft && navigator.clipboard?.writeText(draft.message));
$("m-copyout").addEventListener("click", () => entry && navigator.clipboard?.writeText(JSON.stringify(entry, null, 2)));
