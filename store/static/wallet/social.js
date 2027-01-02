// What ÐWallet signs for ÐSocial: approving or removing a device. The wallet writes the record itself, so what it shows
// is what it signs. Format: dsocial/spec/DSOCIAL-1.md.
import * as W from './core.js';

const KEY_LABEL = 'DSOCIAL-KEY:v1', MAX_DAYS = 365, N = BigInt('0xfffffffffffffffffffffffffffffffebaaedce6af48a03bbfd25e8cd0364141');
const now = () => Math.floor(Date.now() / 1000);

export const identity = async (address) => 'ds1' + (await W.sha256hex(`DSOCIAL-ID:v1\naddr:${address}`)).slice(0, 40);

/**
 * The identity's own key, worked out from the wallet's key. Any backup of the wallet therefore brings the identity back, in
 * ÐWallet and in OG Wallet alike. It can't be turned back into the wallet's key, and nobody can link the two addresses.
 */
export async function socialKey(key) {
  const k = await crypto.subtle.importKey('raw', key.priv, { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  const priv = new Uint8Array(await crypto.subtle.sign('HMAC', k, new TextEncoder().encode(KEY_LABEL)));
  const n = BigInt('0x' + W.hex(priv));
  if (n === 0n || n >= N) throw new Error('No identity key for this wallet.');      // never in practice: 1 in 2^127
  return W.keyFromWIF(await W.wifEncode(priv, true));
}

/** The clean fields of a request from a ÐSocial page, or null. `id` is there when the person already has an identity. */
export function readRequest(q) {
  if (!q || typeof q !== 'object' || q.v !== 1 || !/^[A-Za-z0-9_-]{87}$/.test(q.dev || '')) return null;
  if (q.id !== undefined && !/^ds1[0-9a-f]{40}$/.test(q.id)) return null;
  const id = q.id === undefined ? {} : { id: q.id };
  if (q.ask === 'social.device.add') {
    if (!/^[A-Za-z0-9_-]{43}$/.test(q.msg || '') || !Number.isInteger(q.days) || q.days < 1 || q.days > MAX_DAYS) return null;
    return { ask: q.ask, dev: q.dev, msg: q.msg, days: q.days, ...id };
  }
  if (q.ask === 'social.device.revoke') {
    if (!q.id || !(q.last === null || /^[0-9a-f]{64}$/.test(q.last || ''))) return null;
    return { ask: q.ask, dev: q.dev, last: q.last, ...id };
  }
  return null;
}

/** Signs what readRequest gave, with this key. */
export async function signDevice(key, q, ts = now()) {
  const id = await identity(key.address);
  if (q.id && q.id !== id) throw new Error('This wallet doesn’t control that identity.');
  const rec = { v: 1, action: q.ask, id, by: key.address, dev: q.dev, ts, ...(q.ask === 'social.device.add' ? { msg: q.msg, exp: ts + q.days * 86400 } : { last: q.last }) };
  return { ...rec, sig: await W.signMessage(key, W.actionMessage(rec)) };
}

/** Eight characters to compare by eye with the page that asked. */
export const deviceCode = async (dev) => (await W.sha256hex(`DSOCIAL-DEVICE:v1\n${dev}`)).slice(0, 8).toUpperCase().replace(/(.{4})/, '$1 ');
/** Messages that must only ever be signed through the questions above, where the person is told what they mean. */
export const isSocial = (m) => /^DOGE-ACTION:v1\n/.test(m) && /"action"\s*:\s*"(social|\\u)/i.test(m);
