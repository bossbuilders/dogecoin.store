// Makes the engine's test vectors with ÐWallet's own signing code, so the Rust engine is checked against the wallet
// players will actually use. Fixed private keys and deterministic signatures (RFC 6979): the files never change unless
// this script does. Run: node world/tests/make_vectors.mjs
import { writeFileSync } from 'node:fs';
import * as W from '../../store/static/wallet/core.js';

const out = new URL('./vectors/', import.meta.url);
const key = async (n, compressed = true) => W.keyFromWIF(await W.wifEncode(Uint8Array.from({ length: 32 }, (_, i) => (i === 31 ? n : 7)), compressed));
const enc = (s) => W.hex(new TextEncoder().encode(s));

// ---------- 1. signatures ----------
const sigs = [];
for (let i = 0; i < 24; i++) {
  const k = await key(1 + i, i % 6 !== 5);
  const msg = i % 4 === 0 ? `DOGE-ACTION:v1\n{"action":"citizen.register","n":${i}}` : `message ${i} ${'é😀'.repeat(i % 3)} ${'x'.repeat(i * 13)}`;
  const sig = await W.signMessage(k, msg);
  sigs.push({ address: k.address, message: msg, sig, valid: true });
  const other = await key(100 + i);
  sigs.push({ address: other.address, message: msg, sig, valid: false });
  sigs.push({ address: k.address, message: msg + '.', sig, valid: false });
  const raw = Uint8Array.from(atob(sig), (c) => c.charCodeAt(0));
  raw[40] ^= 1;
  sigs.push({ address: k.address, message: msg, sig: btoa(String.fromCharCode(...raw)), valid: false });
}
writeFileSync(new URL('sigs.json', out), JSON.stringify(sigs, null, 1) + '\n');

// ---------- 2. a small world ----------
const I = await key(201), A = await key(202), B = await key(203), M = await key(204), F = await key(205);
const industries = ['Food', 'Tech', 'Ride', 'Commerce', 'Property', 'Energy', 'Media', 'Finance', 'Education', 'Healthcare', 'Manufacturing',
  'Agriculture', 'Construction', 'Tourism', 'Logistics', 'Mining', 'Water', 'Telecom', 'Research', 'Entertainment'].map((n) => ({ code: n.toUpperCase(), name: `Ð${n}` }));
const genesis = {
  p: 'dawg', v: 1, op: 'genesis', world: 'testworld', issuer: I.address, fee_address: F.address, start_height: 100, day_blocks: 10,
  fees: { default: 1_000_000, 'citizen.register': 100_000_000, 'ent.register': 1_000_000 }, industries,
  geography: [
    { level: 'world', id: 'testworld', name: 'Test World' },
    { level: 'nation', id: 'genesis', parent: 'testworld', name: 'Genesis' },
    { level: 'region', id: 'genesis-coast', parent: 'genesis', name: 'Genesis Coast' },
    { level: 'city', id: 'doge-city', parent: 'genesis-coast', name: 'Doge City' },
  ],
};
writeFileSync(new URL('phase1-genesis.json', out), JSON.stringify(genesis, null, 1) + '\n');

const tx = (n) => (n.toString(16).padStart(2, '0')).repeat(32);
const issuer = async (k, rec) => ({ ...rec, sig: await W.signMessage(k, 'DAWG-1\n' + W.canon(rec)) });
const act = async (k, a) => { const body = { ...a, by: k.address }; return { ...body, sig: await W.signMessage(k, W.actionMessage(body)) }; };
const ins = (id, to, content, outs = [], ct = 'application/json') => ({ k: 'ins', id, ct, data: typeof content === 'string' ? enc(content) : W.hex(content), to, outs });
const json = (o) => JSON.stringify(o);
const T = 1_800_000_000;
const c1 = `${tx(1)}i0`, c2 = `${tx(2)}i0`, p1 = `${tx(3)}i0`, ch1 = `${tx(20)}i0`;
const blocks = [];
const block = (h, items) => blocks.push({ h, hash: tx(200 + h - 100), t: T + (h - 100) * 60, items });

block(100, [ins(c1, I.address, new Uint8Array([0x89, 0x50, 0x4e, 0x47, 1]), [], 'image/png'), ins(c2, I.address, new Uint8Array([0x89, 0x50, 0x4e, 0x47, 2]), [], 'image/png'),
  ins(p1, I.address, json({ p: 'land', parcel: 1 }))]);
const col = await issuer(I, { p: 'dawg', v: 1, op: 'col', world: 'testworld', kind: 'exec', name: 'DOGExecutive Genesis', items: [
  { n: 1, id: c1, sha256: 'aa'.repeat(32), base: { lead: 7, tech: 4, fin: 5, ops: 6, mkt: 3 }, traits: { fur: 'gold', suit: 'black' }, rarity: '1/1' },
  { n: 2, id: c2, sha256: 'bb'.repeat(32), base: { lead: 3, tech: 8, fin: 4, ops: 5, mkt: 6 }, traits: { fur: 'tan', suit: 'navy' }, rarity: 'common' },
  { n: 3, id: c1 }, // the same card a second time: refused
] });
const fake = await issuer(M, { p: 'dawg', v: 1, op: 'col', world: 'testworld', kind: 'exec', name: 'Fake', items: [{ n: 9, id: c2 }] });
const geo = await issuer(I, { p: 'dawg', v: 1, op: 'geo', world: 'testworld', level: 'district', id: 'harbour', parent: 'doge-city', name: 'Harbour', parcels: [p1] });
const geo2 = await issuer(I, { p: 'dawg', v: 1, op: 'geo', world: 'testworld', level: 'district', id: 'harbour-2', parent: 'doge-city', name: 'Harbour 2', parcels: [p1] });
block(101, [ins(`${tx(10)}i0`, I.address, json(col)), ins(`${tx(11)}i0`, M.address, json(fake)), ins(`${tx(12)}i0`, I.address, json(geo)), ins(`${tx(18)}i0`, I.address, json(geo2))]);
block(102, [{ k: 'mv', id: c1, to: A.address }]);
const regA = await act(A, { action: 'citizen.register', name: 'Alice', nonce: 1, ts: T + 180 });
const regB = await act(B, { action: 'citizen.register', name: 'Bob', nonce: 1, ts: T + 180 });
block(103, [ins(`${tx(13)}i0`, A.address, json({ p: 'dawg', v: 1, op: 'act', acts: [regA] }), [[F.address, 100_000_000], [A.address, 5]]),
  ins(`${tx(14)}i0`, B.address, json({ p: 'dawg', v: 1, op: 'act', acts: [regB] }), [[B.address, 100_000_000]])]);
const forged = { ...(await act(A, { action: 'citizen.register', name: 'Alice2', nonce: 5, ts: T + 240 })), name: 'Changed' };
block(104, [ins(`${tx(15)}i0`, A.address, json({ p: 'dawg', v: 1, op: 'act', acts: [regA, forged] }), [[F.address, 300_000_000]])]);
const charter = await issuer(I, { p: 'dawg', v: 1, op: 'ent', world: 'testworld', n: 1, industry: 'FOOD', name: 'Moon Noodles', founders: [c1], plot: p1, t: T + 300 });
const badCharter = await issuer(I, { p: 'dawg', v: 1, op: 'ent', world: 'testworld', n: 2, industry: 'SPACE', name: 'Nope', t: T + 300 });
block(105, [ins(ch1, A.address, json(charter)), ins(`${tx(21)}i0`, A.address, json(badCharter))]);
const entB = await act(B, { action: 'ent.register', charter: ch1, nonce: 2, ts: T + 360 });
const entA = await act(A, { action: 'ent.register', charter: ch1, nonce: 2, ts: T + 360 });
block(106, [ins(`${tx(16)}i0`, B.address, json({ p: 'dawg', v: 1, op: 'act', acts: [entB] }), [[F.address, 1_000_000]]),
  ins(`${tx(17)}i0`, A.address, json({ p: 'dawg', v: 1, op: 'act', acts: [entA] }), [[F.address, 1_000_000]])]);
block(107, [{ k: 'mv', id: c1, to: B.address }]);
block(108, []);
block(109, []);
writeFileSync(new URL('phase1-blocks.jsonl', out), blocks.map((b) => JSON.stringify(b)).join('\n') + '\n');
writeFileSync(new URL('phase1-people.json', out), JSON.stringify({ issuer: I.address, alice: A.address, bob: B.address, mallory: M.address, fee: F.address, c1, c2, p1, ch1 }, null, 1) + '\n');

// ---------- 3. shared wallets sign: a business owned by its members ----------
// Same genesis. A shared wallet S (2 of 3: A, B, C) holds the charter; S2 is its new form after a change (A, B, D).
const C = await key(206), D = await key(207), K9 = await key(208);
const pubOf = (k) => W.hex(k.pub);
const S = W.sharedScript({ m: 2, pubs: [pubOf(A), pubOf(B), pubOf(C)] }), S2 = W.sharedScript({ m: 2, pubs: [pubOf(A), pubOf(B), pubOf(D)] });
const SB = W.sharedScript({ m: 1, pubs: [pubOf(D)], recovery: { pub: pubOf(K9), after: 5_300_000 } });
const sAddr = await W.multisigAddress(S), s2Addr = await W.multisigAddress(S2), sbAddr = await W.multisigAddress(SB);
// ÐWallet's own helpers: sharedWorldAction, then signAsMember by each member (an outsider's signature is added by hand)
const byShared = async (redeem, keys, a) => {
  const { action, nonce, ts, ...fields } = a;
  let body = await W.sharedWorldAction(redeem, action, fields, nonce, ts);
  const plain = { ...body };
  for (const k of keys) {
    body = W.readMultisig(redeem).pubs.includes(pubOf(k)) ? await W.signAsMember(body, k)
      : { ...body, sigs: { ...(body.sigs || {}), [pubOf(k)]: await W.signMessage(k, W.actionMessage(plain)) } };
  }
  return body;
};
const sb = [];
const sblock = (h, items) => sb.push({ h, hash: tx(100 + h - 100), t: T + (h - 100) * 60, items });
const paid = (n) => [[F.address, n]];
const charter2 = await issuer(I, { p: 'dawg', v: 1, op: 'ent', world: 'testworld', n: 7, industry: 'FOOD', name: 'Ðoge Bakery', t: T });
const ch7 = `${tx(70)}i0`, card = `${tx(71)}i0`;
sblock(100, [ins(ch7, sAddr, json(charter2)), ins(card, A.address, new Uint8Array([0x89, 0x50, 0x4e, 0x47, 7]), [], 'image/png')]);
const col2 = await issuer(I, { p: 'dawg', v: 1, op: 'col', world: 'testworld', kind: 'exec', name: 'Genesis', items: [{ n: 1, id: card }] });
sblock(101, [ins(`${tx(72)}i0`, I.address, json(col2))]);
const oneSig = await byShared(S, [A], { action: 'ent.register', charter: ch7, nonce: 1, ts: T + 120 });                 // 1 of 2: refused
const outsider = await byShared(S, [A, K9], { action: 'ent.register', charter: ch7, nonce: 1, ts: T + 120 });          // not a member: refused
const sameTwice = { ...oneSig, sigs: { ...oneSig.sigs, [pubOf(A)]: oneSig.sigs[pubOf(A)] } };                        // still 1 member
const wrongScript = await byShared(S2, [A, B], { action: 'ent.register', charter: ch7, nonce: 1, ts: T + 120 });        // S2 isn't the holder
const withSig = { ...(await byShared(S, [A, B], { action: 'ent.register', charter: ch7, nonce: 1, ts: T + 120 })), sig: 'x' };
const good = await byShared(S, [B, C], { action: 'ent.register', charter: ch7, nonce: 1, ts: T + 120 });
const tampered = { ...(await byShared(S, [A, B], { action: 'ent.register', charter: ch7, nonce: 2, ts: T + 120 })), nonce: 3 };
sblock(102, [ins(`${tx(73)}i0`, A.address, json({ p: 'dawg', v: 1, op: 'act', acts: [oneSig, outsider, sameTwice, wrongScript, withSig, good, tampered] }), paid(10_000_000))]);
const named = await byShared(S, [A, C], { action: 'ent.wallet', charter: ch7, wallet: sAddr, nonce: 2, ts: T + 180 });
const execNamed = await act(A, { action: 'exec.wallet', n: 1, wallet: sbAddr, nonce: 1, ts: T + 180 });
const execByOther = await act(B, { action: 'exec.wallet', n: 1, wallet: sbAddr, nonce: 1, ts: T + 180 });
const backupSigns = await byShared(SB, [K9], { action: 'citizen.register', name: 'Backup', nonce: 1, ts: T + 180 });  // the backup key isn't a member
const sbSigns = await byShared(SB, [D], { action: 'citizen.register', name: 'Dee Inc', nonce: 1, ts: T + 180 });
sblock(103, [ins(`${tx(74)}i0`, A.address, json({ p: 'dawg', v: 1, op: 'act', acts: [named, execNamed, execByOther, backupSigns, sbSigns] }), paid(110_000_000))]);
sblock(104, [{ k: 'mv', id: ch7, to: s2Addr }]);                                                                   // the change: everything moves
const oldForm = await byShared(S, [A, B], { action: 'ent.wallet', charter: ch7, wallet: s2Addr, nonce: 3, ts: T + 300 });
const newForm = await byShared(S2, [A, D], { action: 'ent.wallet', charter: ch7, wallet: s2Addr, nonce: 1, ts: T + 300 });
const again = await byShared(S2, [B, D], { action: 'ent.wallet', charter: ch7, wallet: s2Addr, nonce: 2, ts: T + 300 });
sblock(105, [ins(`${tx(75)}i0`, A.address, json({ p: 'dawg', v: 1, op: 'act', acts: [oldForm, newForm, again] }), paid(3_000_000))]);
// scripts no wallet makes, an action claiming one wallet with another's script, a person with a script, a repeat
const raw = (bytes) => Uint8Array.from(bytes);
const unsortedB = (() => { const ks = [pubOf(A), pubOf(B)].sort().reverse();
  const multi = W.concat([0x51], ...ks.map((k) => W.concat([33], W.unhex(k))), [0x52, 0xae]);
  return W.concat([0x63], multi, [0x67, 3, 0xe0, 0xde, 0x50, 0xb1, 0x75, 33], W.unhex(pubOf(K9)), [0xac, 0x68]); })();
const offCurve = (() => { const k = W.unhex(pubOf(A)); k.set([0xff, 0xff, 0xff, 0xff], 28);
  return W.concat([0x51, 33], k, [33], W.unhex(pubOf(B)), [0x52, 0xae]); })();
const asScript = async (redeem, keys, a) => {
  const body = { ...a, by: await W.multisigAddress(redeem), redeem: W.hex(redeem) };
  const msg = W.actionMessage(body), sigs = {}; for (const k of keys) sigs[pubOf(k)] = await W.signMessage(k, msg);
  return { ...body, sigs };
};
const odd1 = await asScript(unsortedB, [A], { action: 'citizen.register', name: 'Odd', nonce: 1, ts: T + 360 });
const odd2 = await asScript(offCurve, [B], { action: 'citizen.register', name: 'Odd', nonce: 1, ts: T + 360 });
const swapped = { ...(await byShared(S2, [A, B], { action: 'citizen.register', name: 'Swap', nonce: 3, ts: T + 360 })), by: sAddr };
const personScript = { ...(await act(A, { action: 'citizen.register', name: 'Al', nonce: 2, ts: T + 360, redeem: W.hex(S) })) };
const execAgain = await act(A, { action: 'exec.wallet', n: 1, wallet: sbAddr, nonce: 3, ts: T + 360 });
sblock(106, [ins(`${tx(76)}i0`, A.address, json({ p: 'dawg', v: 1, op: 'act', acts: [odd1, odd2, swapped, personScript, execAgain] }), paid(500_000_000))]);
writeFileSync(new URL('shared-blocks.jsonl', out), sb.map((b) => JSON.stringify(b)).join('\n') + '\n');
writeFileSync(new URL('shared-people.json', out), JSON.stringify({ S: sAddr, S2: s2Addr, SB: sbAddr, ch7, card, alice: A.address, redeems: [W.hex(S), W.hex(S2), W.hex(SB)] }, null, 1) + '\n');
console.log('vectors written');
