// The key ÐWallet makes for signing ÐSocial releases, and what it signs. Format: dsocial/release/release.py.
import * as W from './core.js';

const LABEL = 'DSOCIAL-RELEASE-KEY:v1', N = BigInt('0xfffffffffffffffffffffffffffffffebaaedce6af48a03bbfd25e8cd0364141');
export const MAX = 8 * 1024 * 1024;

/** A key of its own, worked out from the wallet's key: any backup brings it back, and nothing else in the wallet ever signs with it. */
export async function releaseKey(key) {
  const k = await crypto.subtle.importKey('raw', key.priv, { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  const priv = new Uint8Array(await crypto.subtle.sign('HMAC', k, new TextEncoder().encode(LABEL))), n = BigInt('0x' + W.hex(priv));
  if (n === 0n || n >= N) throw new Error('No release key for this wallet.');
  return W.keyFromWIF(await W.wifEncode(priv, true));
}

function signers(s) {
  const d = JSON.parse(s.text);
  if (d.v !== 1 || !Number.isInteger(d.n) || !Number.isInteger(d.need) || !Array.isArray(d.keys) || d.need < 1 || d.need > d.keys.length || d.keys.length > 10
    || new Set(d.keys).size !== d.keys.length || !d.keys.every((k) => typeof k === 'string' && /^([0-9a-f]{64}|0[23][0-9a-f]{64})$/.test(k))) throw 0;
  return d;
}
/** What a file asks to have signed: {kind: 'release' | 'signers', label, text, print, who, ...}. Throws when it doesn't add up. */
export async function readAsk(raw) {
  try {
    if (raw.length > MAX) throw 0;
    const box = JSON.parse(raw), last = box.signers.at(-1), who = signers(last), before = box.signers.length > 1 ? signers(box.signers.at(-2)).keys : [];
    if (box.release === undefined) return { kind: 'signers', label: 'DSOCIAL-SIGNERS:v1', text: last.text, print: await W.sha256hex(box.signers[0].text), who, may: [...who.keys, ...before] };
    const m = JSON.parse(box.release), names = Object.keys(box.files).sort();
    if (m.v !== 1 || m.app !== 'dsocial' || !/^\d{1,4}\.\d{1,4}\.\d{1,4}$/.test(m.version) || !/^[0-9a-f]{40}$/.test(m.source) || names.join('\n') !== Object.keys(m.files).sort().join('\n')) throw 0;
    for (const n of names) if (await W.sha256hex(Uint8Array.from(atob(box.files[n]), (c) => c.charCodeAt(0))) !== m.files[n]) throw 0;
    return { kind: 'release', label: 'DSOCIAL-RELEASE:v1', text: box.release, print: await W.sha256hex(box.release), version: m.version, source: m.source, count: names.length, who, may: who.keys };
  } catch { throw new Error('This isn’t a ÐSocial release file, or it was changed. Don’t sign it.'); }
}
export const pubOf = (key) => W.hex(key.pub);
/** One line to send back. It holds nothing secret. */
export async function answer(key, ask) {
  if (!ask.may.includes(pubOf(key))) throw new Error('This wallet’s release key isn’t one of the signers in this file.');
  return JSON.stringify({ key: pubOf(key), sig: await W.signMessage(key, `${ask.label}\n${ask.text}`) });
}
export const groups = (h) => h.toUpperCase().match(/.{4}/g).join(' ');
