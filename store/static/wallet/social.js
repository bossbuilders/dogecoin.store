// What the wallets sign for ÐSocial: approving or removing a device, and who may bring the identity back or control it. The
// wallet writes each record itself, so what it shows is what it signs. Format: dsocial/spec/DSOCIAL-1.md.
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

const isId = (v) => /^ds1[0-9a-f]{40}$/.test(v), isHash = (v) => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v), isDev = (v) => typeof v === 'string' && /^[A-Za-z0-9_-]{87}$/.test(v);
const isDoge = (v) => typeof v === 'string' && /^D[1-9A-HJ-NP-Za-km-z]{33}$/.test(v), isSig = (v) => typeof v === 'string' && /^[A-Za-z0-9+/]{87}=$/.test(v);
const isTime = (v) => Number.isSafeInteger(v) && v > 0, rising = (list) => list.every((x, i) => !i || list[i - 1] < x);
const place = (q) => Number.isSafeInteger(q.seq) && (q.prev === null ? q.seq === 1 : isHash(q.prev) && q.seq > 1);
const isKeep = (k) => Array.isArray(k) && k.length <= 16 && k.every((x) => x && isDev(x.dev) && isHash(x.last)) && rising(k.map((x) => x.dev));
const keepOf = (k) => k.map(({ dev, last }) => ({ dev, last }));
const addressesOf = (a, least) => Array.isArray(a) && a.length >= least && a.length <= 15 && a.every(isDoge) && rising(a);

/**
 * The clean fields of a request from a ÐSocial page, or null. `id` is there when the person already has an identity, and `by`
 * when another wallet than its first controls it now.
 */
export function readRequest(q) {
  if (!q || typeof q !== 'object' || q.v !== 1 || typeof q.ask !== 'string') return null;
  if (q.id !== undefined && !isId(q.id) || q.by !== undefined && !(q.id && isDoge(q.by))) return null;
  const who = { ...(q.id === undefined ? {} : { id: q.id }), ...(q.by === undefined ? {} : { by: q.by }) }, { ask, id, seq, prev } = q;
  if (ask === 'social.device.add') {
    if (!isDev(q.dev) || !/^[A-Za-z0-9_-]{43}$/.test(q.msg || '') || !Number.isInteger(q.days) || q.days < 1 || q.days > MAX_DAYS) return null;
    return { ask, dev: q.dev, msg: q.msg, days: q.days, ...who };
  }
  if (!id) return null;
  if (ask === 'social.device.revoke') return isDev(q.dev) && (q.last === null || isHash(q.last)) ? { ask, dev: q.dev, last: q.last, ...who } : null;
  if (ask === 'social.wallet.claim') return { ask, id };
  if (ask === 'social.id.write') { const rec = readRecover(q.rec); return rec && rec.id === id ? { ask, id, rec } : null; }
  if (!place(q)) return null;
  if (ask === 'social.id.recovery') return q.by && addressesOf(q.addresses, 0) && (q.addresses.length ? Number.isInteger(q.need) && q.need >= 1 && q.need <= q.addresses.length : q.need === 0) && !q.addresses.includes(q.by)
    ? { ask, ...who, seq, prev, addresses: [...q.addresses], need: q.need } : null;
  if (ask === 'social.id.rotate') { const claim = readClaim(q.claim); return q.by && claim && claim.id === id && claim.to !== q.by && isKeep(q.keep) ? { ask, ...who, seq, prev, claim, keep: keepOf(q.keep) } : null; }
  if (ask === 'social.id.recover') return isDoge(q.to) && isKeep(q.keep) && isTime(q.ts) && addressesOf(q.helpers, 1) ? { ask, id, seq, prev, to: q.to, keep: keepOf(q.keep), ts: q.ts, helpers: [...q.helpers] } : null;
  return null;
}
/** A finished recovery: its helpers have signed, and a wallet only pays for writing it down. */
function readRecover(r) {
  if (!r || r.v !== 1 || r.action !== 'social.id.recover' || !isId(r.id) || !place(r) || !isDoge(r.to) || !isKeep(r.keep) || !isTime(r.ts) || !Array.isArray(r.sigs)) return null;
  const sigs = r.sigs.map((s) => ({ by: s?.by, sig: s?.sig }));
  if (!addressesOf(sigs.map((s) => s.by), 1) || !sigs.every((s) => isSig(s.sig))) return null;
  return { v: 1, action: r.action, id: r.id, ts: r.ts, seq: r.seq, prev: r.prev, to: r.to, keep: keepOf(r.keep), sigs };
}
/** "I can open this wallet": signed by the wallet an identity is about to move to, and never written down anywhere. */
const claimText = ({ id, to, ts }) => 'DSOCIAL-MOVE:v1\n' + W.canon({ id, to, ts });
export const readClaim = (c) => (c && isId(c.id) && isDoge(c.to) && isTime(c.ts) && isSig(c.sig) ? { id: c.id, to: c.to, ts: c.ts, sig: c.sig } : null);
export const claimHolds = (c, t = now()) => c.ts <= t + 600 && c.ts > t - 86400 && W.verifyMessage(c.to, claimText(c), c.sig).catch(() => false);

/** Signs a device's approval or removal with this key. */
export async function signDevice(key, q, ts = now()) {
  const id = q.by === key.address ? q.id : await identity(key.address);
  if (q.id && q.id !== id || q.by && q.by !== key.address) throw new Error('This wallet doesn’t control that identity.');
  const rec = { v: 1, action: q.ask, id, by: key.address, dev: q.dev, ts, ...(q.ask === 'social.device.add' ? { msg: q.msg, exp: ts + q.days * 86400 } : { last: q.last }) };
  return { ...rec, sig: await W.signMessage(key, W.actionMessage(rec)) };
}

/**
 * Answers what readRequest gave. keys: this wallet's keys, the identity's own first. old: the person chose the address they already use.
 * Gives {record}, and writes: true when it still has to go on Dogecoin.
 */
export async function answer(keys, q, { old = false, ts = now() } = {}) {
  const holder = (list, why) => keys.find((k) => list.includes(k.address)) || (() => { throw new Error(why); })();
  if (q.ask === 'social.id.write') return { record: q.rec, writes: true };
  if (q.ask === 'social.wallet.claim') {
    const key = keys[old ? 1 : 0], c = { id: q.id, to: key.address, ts };
    return { record: { ...c, sig: await W.signMessage(key, claimText(c)) } };
  }
  if (q.ask === 'social.id.recover') {
    const key = holder(q.helpers, 'This wallet isn’t one of the helpers for that identity. If you have another wallet, try that one.');
    if (q.ts > ts + 600) throw new Error('That request is dated in the future. Check this device’s clock.');
    const { ask, helpers, ...rest } = q;
    return { record: { by: key.address, sig: await W.signMessage(key, W.actionMessage({ v: 1, action: ask, ...rest })) } };
  }
  if (q.ask === 'social.device.add' || q.ask === 'social.device.revoke') {
    let key = keys[old ? 1 : 0];
    if (q.by) key = holder([q.by], 'This wallet doesn’t control that identity.');
    else if (q.id) for (const k of keys) if (await identity(k.address) === q.id) key = k;
    return { record: await signDevice(key, q, ts) };
  }
  const key = holder([q.by], 'This wallet doesn’t control that identity.'), base = { v: 1, action: q.ask, id: q.id, by: key.address, ts, seq: q.seq, prev: q.prev };
  if (q.ask === 'social.id.rotate' && !await claimHolds(q.claim, ts)) throw new Error('The new wallet’s signature is missing or too old. Ask it to sign again.');
  if (q.ask === 'social.id.recovery' && keys.some((k) => q.addresses.includes(k.address))) throw new Error('One of those addresses belongs to this same wallet. If you lose it, you lose that helper too. Choose another wallet.');
  const rec = q.ask === 'social.id.rotate' ? { ...base, to: q.claim.to, keep: q.keep } : { ...base, addresses: q.addresses, need: q.need };
  return { record: { ...rec, sig: await W.signMessage(key, W.actionMessage(rec)) }, writes: true };
}

/** The transactions that write a record on Dogecoin, paid by `key`. The small coin that carries it goes to `to`. */
export async function inscribe(key, utxos, to, record) {
  const data = new TextEncoder().encode(`{"p":"dsocial","rec":${W.canon(record)}}`);
  const built = await W.buildInscription({ key, utxos, to, contentType: 'application/json', data });
  if (W.hex(W.readInscription(built.hexes).data) !== W.hex(data)) throw new Error('Self-check failed. Nothing was sent.');
  return built;
}
/** What writing it costs, before anything is signed: [the network's fee, all of it], in koinu. A signature is always as long as this. */
export function cost(q) {
  const sig = 'A'.repeat(88), base = { v: 1, action: q.ask, id: q.id, by: q.by, ts: now(), seq: q.seq, prev: q.prev, sig };
  const rec = q.ask === 'social.id.write' ? q.rec : q.ask === 'social.id.rotate' ? { ...base, to: q.claim.to, keep: q.keep } : { ...base, addresses: q.addresses, need: q.need };
  return W.inscriptionQuote({ contentType: 'application/json', data: new TextEncoder().encode(`{"p":"dsocial","rec":${W.canon(rec)}}`) });
}

/** What the person is told before they approve: {title, rows: [[name, text]], go, done, warn}. The same words in both wallets. */
export function words(q) {
  const list = (a) => a.join('\n'), kept = (k) => (k.length ? `Posts from ${k.length} ${k.length === 1 ? 'device' : 'devices'}. Anything else posted before stops counting` : 'No earlier posts. All of them stop counting');
  const price = () => { const c = cost(q); return ['Costs', `About Ð ${W.fromKoinu(c.fee)} to the Dogecoin network. Ð ${W.fromKoinu(c.total - c.fee)} more stays in your wallet, on the coin that carries this`]; };
  return {
    'social.wallet.claim': () => ({ title: 'Use this wallet for your identity', go: 'Sign', done: 'Signed.', rows: [['Identity', q.id], ['What it does', 'Shows that you can open this wallet. Nothing moves yet, and it’s free']] }),
    'social.id.recovery': () => (q.addresses.length
      ? { title: 'Choose who can bring you back', go: 'Sign and write it', done: 'Sent to Dogecoin.', rows: [['Identity', q.id], ['Helpers', list(q.addresses)], ['Must agree', `${q.need} of ${q.addresses.length}`], price()], warn: `${q.addresses.length === 1 ? 'That wallet, alone,' : q.need === 1 ? 'Any one of them, alone,' : `Any ${q.need} of them together`} can take over your identity, even without asking you. Only go on if you chose these addresses yourself. Everyone can see them.` }
      : { title: 'Go back to having no helpers', go: 'Sign and write it', done: 'Sent to Dogecoin.', rows: [['Identity', q.id], price()], warn: 'Lose this wallet after that, and nobody can bring your identity back.' }),
    'social.id.rotate': () => ({ title: 'Move your identity to another wallet', go: 'Move it', done: 'Sent to Dogecoin.', rows: [['Identity', q.id], ['New wallet', q.claim.to], ['Stays yours', kept(q.keep)], price()], warn: 'After this, only the new wallet controls your identity. This one can’t take it back. Only go on if the new wallet is yours.' }),
    'social.id.recover': () => ({ title: 'Help bring an identity back', go: 'Sign as a helper', done: 'Signed.', rows: [['Identity', q.id], ['Moves to', q.to], ['Stays theirs', kept(q.keep)], ['Costs', 'Nothing. None of your Dogecoin moves']], warn: 'Only sign if you called or met the person, and they told you their code. A message proves nothing: a thief may be writing from their accounts.' }),
    'social.id.write': () => ({ title: 'Write the recovery to Dogecoin', go: 'Pay and write it', done: 'Sent to Dogecoin.', rows: [['Identity', q.id], ['Moves to', q.rec.to], ['Signed by', `${q.rec.sigs.length} ${q.rec.sigs.length === 1 ? 'helper' : 'helpers'}`], price()] }),
  }[q.ask]?.();
}

/** Eight characters to compare by eye with the page that asked. */
export const deviceCode = async (dev) => (await W.sha256hex(`DSOCIAL-DEVICE:v1\n${dev}`)).slice(0, 8).toUpperCase().replace(/(.{4})/, '$1 ');
/** Messages that must only ever be signed through the questions above, where the person is told what they mean. */
export const isSocial = (m) => /^DSOCIAL-/.test(m) || /^DOGE-ACTION:v1\n/.test(m) && /"action"\s*:\s*"(social|\\u)/i.test(m);
