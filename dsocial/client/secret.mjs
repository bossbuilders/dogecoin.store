// Spotting a private key that someone pasted by mistake. The app looks before it sends, and a relay before it keeps.

/** True when the text holds a private key in the form wallets export. core: store/static/wallet/core.js. */
export async function hasSecret(text, core) {
  if (/\b(?:[dxt]gp|[xyztuv]pr)v[1-9A-HJ-NP-Za-km-z]{100,}/.test(text)) return true;
  for (const [w] of text.matchAll(/(?<![A-Za-z0-9])[1-9A-HJ-NP-Za-km-z]{51,52}(?![A-Za-z0-9])/g)) {
    try { const b = await core.b58checkDecode(w); if (b.length === 33 || (b.length === 34 && b[33] === 1)) return true; } catch { /* not one */ }
  }
  return false;
}
