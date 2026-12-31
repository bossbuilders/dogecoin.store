// Writes tests/fixtures/shared_wallets.json: finished shared-wallet spends (and some that must fail) for
// tests/app/test_shared_wallet_scripts.py, which checks them with its own small Dogecoin script interpreter.
import { writeFileSync } from 'node:fs';
import * as W from '../../store/static/wallet/core.js';

const key = async (n) => W.keyFromWIF(await W.wifEncode(Uint8Array.from({ length: 32 }, (_, i) => (i * 7 + n) % 251 + 1), true));
const ks = await Promise.all(Array.from({ length: 16 }, (_, i) => key(i + 1)));
const pub = (k) => W.hex(k.pub);
const coin = (i, koinu, extra = {}) => ({ txid: (i + 10).toString(16).padStart(2, '0').repeat(32), vout: i % 3, koinu: BigInt(koinu), inscriptions: false, dunes: false, ...extra });
const cases = [];
async function add(name, redeem, unsigned, sigs, expect, extra = {}) {
  let fin = null, error = null;
  try { fin = (await W.finishMultisig(unsigned, redeem, sigs)).hex; } catch (e) { error = e.message; }
  cases.push({ name, redeem: W.hex(redeem), unsigned, final: fin, error, expect, ...extra });
}
async function sigsOf(unsigned, redeem, keys) { const o = {}; for (const k of keys) o[pub(k)] = await W.signMultisig(unsigned, redeem, k); return o; }

// 1 of 1, 2 of 3, 15 of 15
for (const [m, n] of [[1, 1], [2, 3], [15, 15]]) {
  const r = W.sharedScript({ m, pubs: ks.slice(0, n).map(pub) });
  const p = await W.buildMultisigPayment({ redeem: r, utxos: [coin(1, 50n * W.KOINU), coin(2, 3n * W.KOINU)], to: [{ address: ks[15].address, koinu: 51n * W.KOINU }] });
  await add(`${m} of ${n}`, r, p.hex, await sigsOf(p.hex, r, ks.slice(n - m, n)), true);
}
// with a backup key: members' branch, backup branch after the time, backup branch before the time (must fail)
const after = 5_200_000;
const rr = W.sharedScript({ m: 2, pubs: ks.slice(0, 3).map(pub), recovery: { pub: pub(ks[14]), after } });
const pm = await W.buildMultisigPayment({ redeem: rr, utxos: [coin(3, 9n * W.KOINU)], to: [{ address: ks[15].address, koinu: 2n * W.KOINU }] });
await add('2 of 3 with backup: members', rr, pm.hex, await sigsOf(pm.hex, rr, [ks[0], ks[2]]), true);
const pb = await W.buildMultisigPayment({ redeem: rr, utxos: [coin(4, 9n * W.KOINU)], to: [{ address: ks[15].address, koinu: 2n * W.KOINU }], recover: true });
await add('2 of 3 with backup: backup key after the time', rr, pb.hex, await sigsOf(pb.hex, rr, [ks[14]]), true, { height: after + 1 });
cases.push({ ...cases[cases.length - 1], name: 'backup key one block too early', height: after, expect: false });
const early = W.parseTx(pb.hex); early.locktime = after - 1;
const earlyHex = W.hex(W.serialize(early));
const es = await sigsOf(earlyHex, rr, [ks[14]]);
let ef = null; try { ef = (await W.finishMultisig(earlyHex, rr, es)).hex; } catch (e) { ef = null; }
cases.push({ name: 'backup key with a locktime before the time', redeem: W.hex(rr), unsigned: earlyHex, final: ef, error: ef ? null : 'refused', expect: false, height: after + 1 });
await add('one member alone (2 of 3 with backup)', rr, pm.hex, await sigsOf(pm.hex, rr, [ks[1]]), false);
// largest wallet with a backup key: 13 people
const r13 = W.sharedScript({ m: 13, pubs: ks.slice(0, 13).map(pub), recovery: { pub: pub(ks[14]), after: 1_900_000_000 } });
const p13 = await W.buildMultisigPayment({ redeem: r13, utxos: [coin(5, 9n * W.KOINU)], to: [{ address: ks[15].address, koinu: 2n * W.KOINU }] });
await add('13 of 13 with backup (time-based)', r13, p13.hex, await sigsOf(p13.hex, r13, ks.slice(0, 13)), true, { mtp: 0 });
const p13b = await W.buildMultisigPayment({ redeem: r13, utxos: [coin(6, 9n * W.KOINU)], to: [{ address: ks[15].address, koinu: 2n * W.KOINU }], recover: true });
await add('13-person backup key after its date', r13, p13b.hex, await sigsOf(p13b.hex, r13, [ks[14]]), true, { mtp: 1_900_000_001 });
// an older BossOS treasury: keys not sorted
const legacyKeys = [pub(ks[3]), pub(ks[1]), pub(ks[2])];
if ([...legacyKeys].sort().join() === legacyKeys.join()) legacyKeys.reverse();
const rl = W.concat([0x52], ...legacyKeys.map((p) => W.concat([33], W.unhex(p))), [0x53, 0xae]);
const pl = await W.buildMultisigPayment({ redeem: rl, utxos: [coin(7, 9n * W.KOINU)], to: [{ address: ks[15].address, koinu: 2n * W.KOINU }] });
await add('older BossOS treasury (unsorted keys)', rl, pl.hex, await sigsOf(pl.hex, rl, [ks[1], ks[3]]), true);
// an edit: everything moves to the new wallet
const rn = W.sharedScript({ m: 2, pubs: [pub(ks[0]), pub(ks[4]), pub(ks[5])] });
const held = [coin(8, 100_000n, { inscriptions: true }), coin(9, 3n * W.KOINU), coin(10, 1_000_000n, { inscriptions: false, dunes: true }), coin(11, 500_000n, { inscriptions: null, dunes: null })];
const mv = await W.buildMigration({ redeem: rr, toAddress: await W.multisigAddress(rn), utxos: held });
await add('edit: move everything', rr, mv.hex, await sigsOf(mv.hex, rr, [ks[0], ks[1]]), true,
  { migration: { to: W.hex(rn), coins: Object.fromEntries(held.map((c) => [`${c.txid}:${c.vout}`, String(c.koinu)])) } });
writeFileSync(new URL('../fixtures/shared_wallets.json', import.meta.url), JSON.stringify({ cases }, null, 1));
console.log(cases.length, 'cases');
