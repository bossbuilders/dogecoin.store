// Dogecoin.Store Wallet core. Fixed vectors were produced by BossOS's DogeKey / tx-lite (the OG Wallet engine),
// so this wallet's keys, addresses and signature hashes match the wallet already used on mainnet.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as W from '../../store/static/wallet/core.js';

const PRIV = Uint8Array.from({ length: 32 }, (_, i) => i + 1);
const rnd = () => W.hex(globalThis.crypto.getRandomValues(new Uint8Array(32)));

test('keys and addresses match OG Wallet (DogeKey)', async () => {
  const wif = await W.wifEncode(PRIV, true);
  assert.equal(wif, 'QNeay4gZVjU5Rkjxa87wZbv8o9UjvdixAeC6oabFL8UKNdKPVdsV');
  const k = await W.keyFromWIF(wif);
  assert.equal(k.address, 'DDCyH9UkeJ6Kv8Jgz3eNhqZeud196bkGTL');
  assert.ok(await W.isAddress(k.address));
  assert.equal(await W.isAddress('1BoatSLRHtKNngkdXEeobR76b53LETtpyT'), false);   // Bitcoin address
  await assert.rejects(W.keyFromWIF('5HueCGU8rMjxEXxiPuD5BDku4MkFqeZyd4dZ1jvhTVqvbTLvyTJ'), /Not a Dogecoin/);
});

test('signature hash matches OG Wallet tx-lite (SIGHASH_ALL)', async () => {
  const k = await W.keyFromWIF(await W.wifEncode(PRIV, true));
  const tx = { version: 1, locktime: 0, vin: [{ txid: '11'.repeat(32), vout: 0, script: new Uint8Array(0) }, { txid: '22'.repeat(32), vout: 7, script: new Uint8Array(0) }],
    vout: [{ value: 1234500000n, script: await W.scriptFor(k.address) }] };
  const h = await W.sighash(tx, 1, W.p2pkhScript(await W.hash160(k.pub)), W.SIGHASH.ALL);
  assert.equal(W.hex(h), '8b3cb2fedcb62b8b076c13d6cd351b96343686f8f66ca9f85ece918aa1441f20');
});

test('key files: OG Wallet format, passphrase required, tamper detected', async () => {
  const k = await W.generateKey();
  const blob = await W.encryptKey(k, 'a long enough passphrase');
  assert.equal(blob.type, 'dogekey.pbkdf2.aesgcm.v1');
  assert.equal((await W.decryptKey(blob, 'a long enough passphrase')).wif, k.wif);
  await assert.rejects(W.decryptKey(blob, 'wrong passphrase!!'), /Wrong passphrase/);
  await assert.rejects(W.decryptKey({ ...blob, address: 'DDCyH9UkeJ6Kv8Jgz3eNhqZeud196bkGTL' }, 'a long enough passphrase'), /damaged/);
  await assert.rejects(W.encryptKey(k, 'short'), /at least 8/);
});

test('signed messages verify (same format the store checks at sign-in)', async () => {
  const k = await W.generateKey();
  const m = 'DOGE-ACTION:v1\n{"action":"store.auth.login"}';
  const s = await W.signMessage(k, m);
  assert.ok(await W.verifyMessage(k.address, m, s));
  assert.equal(await W.verifyMessage(k.address, m + ' ', s), false);
});

test('payments never spend coins that may hold a Doginal', async () => {
  const k = await W.generateKey(), to = await W.generateKey();
  const utxos = [
    { txid: rnd(), vout: 0, koinu: '100000', inscriptions: null },          // small, indexer didn't answer: protected
    { txid: rnd(), vout: 1, koinu: String(3n * W.KOINU), inscriptions: true }, // carries a Doginal: protected
    { txid: rnd(), vout: 0, koinu: String(2n * W.KOINU), inscriptions: false },
    { txid: rnd(), vout: 2, koinu: String(40n * W.KOINU), inscriptions: null }, // big and unknown: allowed
  ];
  const p = await W.buildPayment({ key: k, utxos, to: [{ address: to.address, koinu: String(10n * W.KOINU) }], opReturn: 'BUY|H:1' });
  const t = W.parseTx(p.hex);
  assert.deepEqual(t.vin.map((x) => x.txid), [utxos[3].txid]);
  assert.equal(t.vout[0].value, 10n * W.KOINU);
  assert.equal(await W.addressOfScript(t.vout[0].script), to.address);
  assert.equal(t.vout[1].value, 0n);                                         // proof output
  assert.equal(t.vout[2].value + p.fee + 10n * W.KOINU, 40n * W.KOINU);      // change back to sender
  assert.ok(p.fee > 0n && p.fee < W.KOINU / 100n);
  await assert.rejects(W.buildPayment({ key: k, utxos: utxos.slice(0, 2), to: [{ address: to.address, koinu: String(W.KOINU) }] }), /protected/);
  await assert.rejects(W.buildPayment({ key: k, utxos, to: [{ address: to.address, koinu: '1000' }] }), /0\.01/);
});

test('an order payment and its store fee go out in one transaction', async () => {
  const k = await W.generateKey(), seller = await W.generateKey(), store = await W.generateKey();
  const utxos = [{ txid: rnd(), vout: 0, koinu: String(100n * W.KOINU), inscriptions: false }];
  const p = await W.buildPayment({ key: k, utxos, to: [{ address: seller.address, koinu: String(50n * W.KOINU) }, { address: store.address, koinu: String(W.KOINU) }], opReturn: 'BUY|H:1' });
  const t = W.parseTx(p.hex);
  assert.deepEqual([t.vout[0].value, t.vout[1].value], [50n * W.KOINU, W.KOINU]);
  assert.equal(await W.addressOfScript(t.vout[0].script), seller.address);
  assert.equal(await W.addressOfScript(t.vout[1].script), store.address);
  assert.equal(p.sent, 51n * W.KOINU);
});

test('a listing signature (SINGLE|ANYONECANPAY) survives the buyer adding inputs and outputs', async () => {
  const k = await W.generateKey(), prev = W.p2pkhScript(await W.hash160(k.pub));
  const base = { version: 1, locktime: 0, vin: [{ txid: 'aa'.repeat(32), vout: 0, script: new Uint8Array(0) }], vout: [{ value: 5n * W.KOINU, script: prev }] };
  const more = { ...base, vin: [...base.vin, { txid: 'bb'.repeat(32), vout: 3, script: new Uint8Array(0) }], vout: [...base.vout, { value: 1n, script: prev }] };
  assert.equal(W.hex(await W.sighash(base, 0, prev, 0x83)), W.hex(await W.sighash(more, 0, prev, 0x83)));
  assert.notEqual(W.hex(await W.sighash(base, 0, prev, 0x01)), W.hex(await W.sighash(more, 0, prev, 0x01)));
});

test('amount parsing', () => {
  assert.equal(W.toKoinu('12.5'), 1250000000n);
  assert.equal(W.fromKoinu(1250000000n), '12.5');
  assert.throws(() => W.toKoinu('1.123456789'));
  assert.throws(() => W.toKoinu('-1'));
});

test('Doginal send: the Doginal coin goes first, whole, to the receiver; fees come from other coins', async () => {
  const vault = await W.generateKey(), spend = await W.generateKey(), friend = await W.generateKey();
  const ins = { txid: rnd(), vout: 0, koinu: '100000' };
  const p = await W.buildDoginalSend({ insKey: vault, ins, payKey: spend, payUtxos: [{ txid: rnd(), vout: 1, koinu: String(3n * W.KOINU), inscriptions: false }], to: friend.address });
  const t = W.parseTx(p.hex);
  assert.equal(t.vin[0].txid, ins.txid);
  assert.equal(t.vout[0].value, 100000n);
  assert.equal(await W.addressOfScript(t.vout[0].script), friend.address);
  assert.equal(await W.addressOfScript(t.vout[1].script), spend.address);
});

test('listing → purchase: seller signs once, buyer completes; seller paid, Doginal delivered first, fee paid', async () => {
  const seller = await W.generateKey(), buyer = await W.generateKey(), vault = await W.generateKey(), feeTo = await W.generateKey();
  const ins = { txid: rnd(), vout: 2, koinu: '100000' };
  const listing = { outpoint: `${ins.txid}:2`, seller: seller.address, price_koinu: String(7n * W.KOINU), value_koinu: '100000',
    fee_koinu: String(W.KOINU / 4n), fee_address: feeTo.address, script_sig: await W.signListing({ key: seller, ins, price: 7n * W.KOINU }) };
  assert.ok(await W.verifyListing(listing));
  assert.equal(await W.verifyListing({ ...listing, price_koinu: String(6n * W.KOINU) }), false);
  const prep = { txid: rnd(), vout: 0, koinu: String(W.PREP) };
  const p = await W.buildPurchase({ key: buyer, utxos: [{ txid: rnd(), vout: 0, koinu: String(20n * W.KOINU), inscriptions: false }], listing, prep, deliverTo: vault.address });
  const t = W.parseTx(p.hex);
  assert.equal(t.vin[0].txid, prep.txid);
  assert.equal(t.vin[1].txid, ins.txid);
  assert.equal(await W.addressOfScript(t.vout[0].script), vault.address);
  assert.equal(t.vout[0].value, W.PREP + 100000n);                       // prep + the whole Doginal coin
  assert.equal(await W.addressOfScript(t.vout[1].script), seller.address);
  assert.equal(t.vout[1].value, 7n * W.KOINU);
  assert.equal(await W.addressOfScript(t.vout[2].script), feeTo.address);
  assert.equal(t.vout[3].value, W.PREP);                                 // new prep coin for next time
  // the seller's signature still holds inside the finished transaction
  const ss = t.vin[1].script, n = ss[0], der = ss.slice(1, n), pub = ss.slice(2 + n);
  const prev = W.p2pkhScript(await W.hash160(pub));
  const h = await W.sighash({ ...t, vin: t.vin.map((x) => ({ ...x, script: new Uint8Array(0) })) }, 1, prev, 0x83);
  const secp = await import('../../store/static/wallet/vendor/noble-secp256k1.esm.js');
  assert.ok(secp.verify(der, h, pub));
});

test('prep coins: two small coins for buying', async () => {
  const k = await W.generateKey();
  const p = await W.buildPrep({ key: k, utxos: [{ txid: rnd(), vout: 0, koinu: String(5n * W.KOINU), inscriptions: false }] });
  const t = W.parseTx(p.hex);
  assert.deepEqual(t.vout.slice(0, 2).map((o) => o.value), [W.PREP, W.PREP]);
  assert.equal(p.prep.length, 2);
});

test('falling-price steps are each a valid listing, going down to the floor', async () => {
  const k = await W.keyFromWIF(await W.wifEncode(Uint8Array.from({ length: 32 }, (_, i) => i + 3), true));
  const ins = { txid: 'ab'.repeat(32), vout: 0, koinu: '100000' };
  const steps = await W.signSteps({ key: k, ins, start: 10n * W.KOINU, floor: W.KOINU, hours: 2, count: 4 });
  assert.deepEqual(steps.map((s) => s.price_koinu), [1000000000, 700000000, 400000000, 100000000]);
  assert.ok(steps[3].starts_at - steps[0].starts_at === 7200);
  for (const s of steps) assert.ok(await W.verifyListing({ outpoint: `${ins.txid}:0`, seller: k.address, price_koinu: s.price_koinu, script_sig: s.script_sig }));
  await assert.rejects(W.signSteps({ key: k, ins, start: W.KOINU, floor: 2n * W.KOINU, hours: 1, count: 3 }));
});

test('a trade is built the same way by both sides, Doginals mapped 1:1', async () => {
  const a = await W.keyFromWIF(await W.wifEncode(Uint8Array.from({ length: 32 }, (_, i) => i + 40), true));
  const b = await W.keyFromWIF(await W.wifEncode(Uint8Array.from({ length: 32 }, (_, i) => i + 80), true));
  const A = { doginals: [{ id: 'x', txid: '11'.repeat(32), vout: 0, koinu: 100000, address: a.address }], funding: [{ txid: '12'.repeat(32), vout: 0, koinu: 200000000, address: a.address }], doge_koinu: 0, vault: a.address, change: a.address };
  const B = { doginals: [], funding: [{ txid: '21'.repeat(32), vout: 0, koinu: 900000000, address: b.address }], doge_koinu: 500000000, vault: b.address, change: b.address };
  const t1 = await W.buildTrade(A, B), t2 = await W.buildTrade(A, B);
  assert.equal(W.hex(W.serialize(t1)), W.hex(W.serialize(t2)));
  assert.equal(t1.vout[0].value, 100000n);                                 // Doginal coin keeps its value, first output
  assert.equal(await W.addressOfScript(t1.vout[0].script), b.address);
  assert.equal(await W.addressOfScript(t1.vout[1].script), a.address);    // B's DOGE goes to A
  const fee = 200000000n + 900000000n + 100000n - t1.vout.reduce((x, o) => x + o.value, 0n);
  assert.ok(fee > 0n && fee < W.KOINU);
  await assert.rejects(W.buildTrade(A, { ...B, doge_koinu: 900000000 }));  // B can't cover payment + fee
  assert.equal(await W.offerHash({ b: 1, a: [2, { d: 3, c: 'x' }] }), await W.sha256hex('{"a":[2,{"c":"x","d":3}],"b":1}'));
});

test('inscribing: a chain of transactions that carries the file and pays the vault', async () => {
  const k = await W.keyFromWIF(await W.wifEncode(Uint8Array.from({ length: 32 }, (_, i) => i + 9), true));
  const vault = await W.keyFromWIF(await W.wifEncode(Uint8Array.from({ length: 32 }, (_, i) => i + 99), true));
  const data = Uint8Array.from({ length: 5000 }, (_, i) => (i * 7) % 256);
  const utxos = [{ txid: 'aa'.repeat(32), vout: 0, koinu: String(50n * W.KOINU), inscriptions: false }];
  const r = await W.buildInscription({ key: k, utxos, to: vault.address, contentType: 'image/png', data });
  assert.ok(r.txCount >= 4 && r.hexes.length === r.txCount && r.id === r.txids.at(-1) + 'i0');
  const back = W.readInscription(r.hexes);
  assert.equal(back.contentType, 'image/png');
  assert.deepEqual(back.data, data);
  // chain: each tx spends the previous P2SH coin (vout 0) and change (vout 1)
  for (let i = 1; i < r.hexes.length; i++) {
    const t = W.parseTx(r.hexes[i]);
    assert.equal(t.vin[0].txid, r.txids[i - 1]); assert.equal(t.vin[0].vout, 0);
    assert.equal(t.vin[1].txid, r.txids[i - 1]); assert.equal(t.vin[1].vout, 1);
    assert.ok(t.vin[0].script.length <= 1650, 'scriptSig stays standard');
  }
  const last = W.parseTx(r.hexes.at(-1));
  assert.equal(last.vout[0].value, 100000n);
  assert.equal(await W.addressOfScript(last.vout[0].script), vault.address);
  const spent = 50n * W.KOINU - last.vout.slice(1).reduce((a, o) => a + o.value, 0n);
  assert.equal(spent, r.total);
  assert.ok(r.fee < W.KOINU / 2n);
  await assert.rejects(W.buildInscription({ key: k, utxos, to: vault.address, contentType: 'image/png', data: new Uint8Array(600000) }));
  // the platform fee rides in the first transaction, after its change (vout 1 stays the chain's change)
  const feeAddr = (await W.keyFromWIF(await W.wifEncode(Uint8Array.from({ length: 32 }, (_, i) => i + 41), true))).address;
  const rf = await W.buildInscription({ key: k, utxos, to: vault.address, contentType: 'image/png', data, storeFee: { address: feeAddr, koinu: W.KOINU } });
  const t0 = W.parseTx(rf.hexes[0]);
  assert.equal(t0.vout.length, 3);
  assert.equal(await W.addressOfScript(t0.vout[2].script), feeAddr);
  assert.equal(t0.vout[2].value, W.KOINU);
  assert.equal(rf.platformFee, W.KOINU);
  assert.deepEqual(W.readInscription(rf.hexes).data, data);
  const lastF = W.parseTx(rf.hexes.at(-1));
  assert.equal(50n * W.KOINU - lastF.vout.slice(1).reduce((a, o) => a + o.value, 0n), rf.total);
  for (let i = 1; i < rf.hexes.length; i++) assert.equal(W.parseTx(rf.hexes[i]).vin[1].vout, 1);
  // big files: longer chains than one block allows (sent in batches)
  const big = await W.buildInscription({ key: k, utxos, to: vault.address, contentType: 'image/png', data: Uint8Array.from({ length: 60000 }, (_, i) => i % 251) });
  assert.ok(big.txCount > W.INSCRIBE.perBlock + 1);
  assert.equal(W.readInscription(big.hexes).data.length, 60000);
  // small text (e.g. a land parcel) fits in two transactions
  const land = new TextEncoder().encode('{"p":"dogeworld","op":"land","city":"doge-city","x":4,"y":7}');
  const r2 = await W.buildInscription({ key: k, utxos, to: vault.address, contentType: 'application/json', data: land });
  assert.equal(r2.txCount, 2);
  assert.deepEqual(W.readInscription(r2.hexes).data, land);
});

test('land parcels and coin splitting for big inscription batches', async () => {
  const p = W.landParcels({ city: 'doge-city', w: 21, h: 20 });
  assert.equal(p.length, 420);
  assert.equal(new Set(p.map((x) => `${x.x},${x.y}`)).size, 420);
  assert.equal(p.filter((x) => x.tier === 'plaza').length, 25);
  assert.equal(p.filter((x) => x.tier === 'main-street').length, 16);
  const k = await W.keyFromWIF(await W.wifEncode(Uint8Array.from({ length: 32 }, (_, i) => i + 5), true));
  const s = await W.buildSplit({ key: k, utxos: [{ txid: 'ab'.repeat(32), vout: 0, koinu: String(100n * W.KOINU), inscriptions: false }], count: 420, each: 5_000_000n });
  const t = W.parseTx(s.hex);
  assert.equal(t.vout.filter((o) => o.value === 5_000_000n).length, 420);
  assert.ok(s.fee > 0n && s.fee < W.KOINU);
});

test('pay links, contacts and look-alike warnings', async () => {
  const store = {};
  globalThis.localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = String(v); } };
  const V = await import('../../store/static/wallet/vault.js');
  const a = 'DDCyH9UkeJ6Kv8Jgz3eNhqZeud196bkGTL';
  assert.deepEqual(V.parsePayUri(`dogecoin:${a}?amount=12.5&label=Coffee`), { address: a, amount: '12.5', label: 'Coffee' });
  assert.equal(V.parsePayUri(a).amount, null);
  assert.equal(V.parsePayUri(`dogecoin:${a}?amount=1e9`).amount, null);
  assert.equal(V.parsePayUri('hello world'), null);
  V.saveContact('Alice', a);
  const fake = a.slice(0, 4) + 'X'.repeat(a.length - 8) + a.slice(-4);
  assert.equal(V.lookalike(fake).name, 'Alice');
  assert.equal(V.lookalike(a), null);
  assert.equal(V.sentBefore(fake), false); V.markSent(fake); assert.equal(V.sentBefore(fake), true);
  assert.equal(V.prefs().fiat, 'CAD'); V.setPref('hide', true); assert.equal(V.prefs().hide, true);
});

test('move everything: Doginal coins go 1:1 first to the new vault, the rest to the new spending address', async () => {
  const [s, v, ns, nv] = await Promise.all([W.generateKey(), W.generateKey(), W.generateKey(), W.generateKey()]);
  const coins = [
    { txid: '11'.repeat(32), vout: 0, koinu: 500_000_000n, inscriptions: false, address: s.address },
    { txid: '22'.repeat(32), vout: 1, koinu: 100_000n, inscriptions: true, address: v.address },
    { txid: '33'.repeat(32), vout: 0, koinu: 100_000n, inscriptions: null, address: s.address },   // unknown: treated as a Doginal
  ];
  const r = await W.buildSweep({ coins, keyOf: (a) => [s, v].find((k) => k.address === a), toSpend: ns.address, toVault: nv.address });
  const tx = W.parseTx(r.hex);
  assert.deepEqual(tx.vin.map((i) => i.txid.slice(0, 2)), ['22', '33', '11']);
  assert.equal(await W.addressOfScript(tx.vout[0].script), nv.address); assert.equal(tx.vout[0].value, 100_000n);
  assert.equal(await W.addressOfScript(tx.vout[1].script), nv.address); assert.equal(tx.vout[1].value, 100_000n);
  assert.equal(await W.addressOfScript(tx.vout[2].script), ns.address);
  assert.equal(tx.vout[2].value + r.fee, 500_000_000n);
  assert.equal(r.doginalCoins, 2);
  await assert.rejects(W.buildSweep({ coins: coins.slice(1), keyOf: (a) => [s, v].find((k) => k.address === a), toSpend: ns.address, toVault: nv.address }), /network fee/);
});

test('shared wallet 2 of 3: same address in any key order, signatures checked, finished with two', async () => {
  const ks = await Promise.all([W.generateKey(), W.generateKey(), W.generateKey()]);
  const pubs = ks.map((k) => W.hex(k.pub));
  const r1 = W.hex(W.multisigScript(pubs, 2)), r2 = W.hex(W.multisigScript([...pubs].reverse(), 2));
  assert.equal(r1, r2);
  const addr = await W.multisigAddress(r1);
  assert.ok(/^[9A]/.test(addr) && await W.isAddress(addr));
  assert.deepEqual(W.readMultisig(r1).m, 2);
  const utxos = [{ txid: 'aa'.repeat(32), vout: 0, koinu: 20n * W.KOINU, inscriptions: false }, { txid: 'bb'.repeat(32), vout: 2, koinu: 1n * W.KOINU, inscriptions: false }];
  const p = await W.buildMultisigPayment({ redeem: r1, utxos, to: [{ address: ks[0].address, koinu: 20n * W.KOINU }] });
  assert.equal(W.parseTx(p.hex).vin.length, 2);
  const s0 = await W.signMultisig(p.hex, r1, ks[0]), s2 = await W.signMultisig(p.hex, r1, ks[2]);
  assert.ok(await W.checkMultisigSigs(p.hex, r1, pubs[0], s0));
  assert.ok(!(await W.checkMultisigSigs(p.hex, r1, pubs[1], s0)));
  await assert.rejects(W.finishMultisig(p.hex, r1, { [pubs[0]]: s0 }), /Needs 2/);
  await assert.rejects(W.finishMultisig(p.hex, r1, { [pubs[0]]: s0, [pubs[1]]: s2 }), /Needs 2/);   // s2 filed under the wrong key
  const fin = await W.finishMultisig(p.hex, r1, { [pubs[0]]: s0, [pubs[2]]: s2 });
  assert.equal(W.stripScripts(fin.hex), p.hex);
  const outsider = await W.generateKey();
  await assert.rejects(W.signMultisig(p.hex, r1, outsider), /isn’t one of/);
});

test('accounts: the single-wallet format moves in; accounts are added, switched and removed', async () => {
  const store = {};
  globalThis.localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = String(v); }, removeItem: (k) => { delete store[k]; } };
  const V = await import('../../store/static/wallet/vault.js?accounts');
  const a = await W.generateKey();
  store['dsw.v1'] = JSON.stringify({ v: 1, spend: await W.encryptKey(a, 'pass phrase 1'), vault: null });
  assert.equal(V.accounts().length, 1); assert.equal(V.saved().spend.address, a.address);
  const { keys } = await V.create('pass phrase 2', null, { asNew: true, name: 'Business' });
  assert.deepEqual(V.accounts().map((x) => x.name), ['My wallet', 'Business']);
  assert.equal(V.saved().spend.address, keys.spend.address);
  assert.equal(JSON.parse(store['dsw.v1']).spend.address, keys.spend.address);      // older pages see the active one
  V.useAccount(V.accounts()[0].id); assert.equal((await V.unlock('pass phrase 1')).spend.address, a.address);
  await assert.rejects(V.unlock('pass phrase 2'));
  V.forget(); assert.deepEqual(V.accounts().map((x) => x.name), ['Business']);
  V.siteUsed('https://dogecoin.store', 'sign', a.address); assert.equal(V.sites()[0].kinds.sign, 1);
  V.revokeSite('https://dogecoin.store'); assert.ok(V.siteRevoked('https://dogecoin.store')); assert.equal(V.sites().length, 0);
  V.allowSite('https://dogecoin.store'); assert.ok(!V.siteRevoked('https://dogecoin.store'));
});

test('a trade can never sign away coins that aren’t in my own offer', async () => {
  const k = async (n) => W.keyFromWIF(await W.wifEncode(Uint8Array.from({ length: 32 }, (_, i) => i + n), true));
  const thief = await k(1), me = await k(50), t = (c) => c.repeat(32);
  const D = 100_000_000;
  // the thief lists my 1,000 DOGE coin as part of what THEY give, with the change going to them
  const theirs = { doginals: [], funding: [{ txid: t('a1'), vout: 0, koinu: 2 * D, address: thief.address }, { txid: t('b1'), vout: 0, koinu: 1000 * D, address: me.address }], doge_koinu: 5 * D, vault: thief.address, change: thief.address };
  const mine = { doginals: [], funding: [{ txid: t('b2'), vout: 0, koinu: 10 * D, address: me.address }], doge_koinu: D, vault: me.address, change: me.address };
  assert.throws(() => W.checkTheirOffer(theirs, [me.address]), /your own address/);
  assert.throws(() => W.checkTheirOffer({ ...theirs, funding: theirs.funding.slice(0, 1), vault: me.address }, [me.address]));
  W.checkTheirOffer({ ...theirs, funding: theirs.funding.slice(0, 1) }, [me.address]);
  const signed = W.parseTx(await W.signTrade(await W.buildTrade(theirs, mine), [me], mine));
  assert.deepEqual(signed.vin.map((v) => v.script.length > 0), [false, false, true]);      // only my own offer's coin
});

// ---------- tokens ----------
const D1 = '6582830:1', D2 = '6582830:2';
const dcoin = (dunes, over = {}) => ({ txid: rnd(), vout: 0, koinu: '100000', inscriptions: false, dunes, ...over });

test('coins holding Dunes, or that nobody can vouch for, are kept aside', () => {
  const c = (o) => W.spendable({ koinu: '40000000000', inscriptions: false, dunes: false, ...o });
  assert.ok(c({}));
  assert.ok(!c({ dunes: true }) && !c({ inscriptions: true }) && !c({ disputed: true }) && !c({ inscriptions: null, dunes: true }));
  assert.ok(c({ dunes: null }) && !c({ dunes: null, koinu: '99999999' }) && !c({ inscriptions: null, dunes: null, koinu: '100000' }));
});

test('typed amounts are never misread', () => {
  assert.equal(W.toUnits('1,234,567.5', 2), 123456750n);
  assert.equal(W.toUnits(' 0.00000001 ', 8), 1n);
  for (const bad of ['1,5', '1,50', '1.2.3', '-1', '1e5', '', '.5', '5.', '1 000', '0x10', '1,2345', '1.234']) assert.throws(() => W.toUnits(bad, 2), undefined, bad);
  assert.throws(() => W.toUnits('1.5', 0), /whole/);
  assert.equal(W.fromUnits(123456750n, 2), '1234567.5');
  assert.equal(W.fromUnits(0n, 8), '0');
  for (let i = 0; i < 200; i++) { const n = BigInt(Math.floor(Math.random() * 1e15)), d = i % 19; assert.equal(W.toUnits(W.fromUnits(n, d), d), n); }
});

test('DRC-20 transfer text', () => {
  assert.equal(new TextDecoder().decode(W.drc20Transfer('dogi', '250.5')), '{"p":"drc-20","op":"transfer","tick":"dogi","amt":"250.5"}');
  assert.equal(JSON.parse(new TextDecoder().decode(W.drc20Transfer('"\\a!', '1'))).tick, '"\\a!');
  for (const [t, a] of [['dog', '1'], ['doges', '1'], ['dogi', '0'], ['dogi', '0.0'], ['dogi', '1,000'], ['dogi', '-1']]) assert.throws(() => W.drc20Transfer(t, a));
});

test('sending Dunes: exact amount out, everything else back, whatever else is on the coins', async () => {
  const me = await W.generateKey(), pay = await W.generateKey(), to = (await W.generateKey()).address;
  const utxos = [{ txid: rnd(), vout: 1, koinu: '500000000', inscriptions: false, dunes: false }];
  for (let i = 0; i < 25; i++) {
    const coins = Array.from({ length: 1 + (i % 4) }, () => dcoin([{ id: D1, amount: String(1 + Math.floor(Math.random() * 1e6)) }, ...(Math.random() < 0.6 ? [{ id: D2, amount: '7' }] : [])]));
    const all = coins.reduce((a, c) => a + BigInt(c.dunes[0].amount), 0n), amount = i % 3 ? 1n + BigInt(Math.floor(Math.random() * Number(all))) : all;
    const p = await W.buildDuneSend({ holdKey: me, coins, id: D1, amount: amount > all ? all : amount, to, payKey: pay, payUtxos: utxos });
    const t = W.parseTx(p.hex), went = W.whereDunesGo(p.hex, new Map(coins.map((c) => [`${c.txid}:${c.vout}`, c.dunes])));
    assert.deepEqual(went[1], { [D1]: amount > all ? all : amount });
    assert.equal(W.hex(t.vout[0].script), W.hex(await W.scriptFor(me.address)));
    assert.equal(W.hex(t.vout[1].script), W.hex(await W.scriptFor(to)));
    assert.equal(W.hex(t.vout[3].script), W.hex(await W.scriptFor(pay.address)));
    assert.ok(p.fee > 0n && p.fee < 10_000_000n);
  }
  const big = 2n ** 128n - 1n, one = [dcoin([{ id: D1, amount: String(big) }])];
  await W.buildDuneSend({ holdKey: me, coins: one, id: D1, amount: big, to, payKey: pay, payUtxos: utxos });
  const go = (o) => W.buildDuneSend({ holdKey: me, coins: [dcoin([{ id: D1, amount: '5' }])], id: D1, amount: 5n, to, payKey: pay, payUtxos: utxos, ...o });
  await go({});
  await assert.rejects(go({ amount: 6n }), /don’t have/);
  await assert.rejects(go({ amount: 0n }), /above zero/);                        // 0 would mean "all of it" on the chain
  await assert.rejects(go({ to: me.address }), /own address/);
  await assert.rejects(go({ coins: [dcoin([{ id: D1, amount: '5' }], { inscriptions: true })] }), /share a coin/);
  await assert.rejects(go({ coins: [dcoin([{ id: D1, amount: '5' }], { inscriptions: null })] }), /share a coin/);
  await assert.rejects(go({ payUtxos: [{ ...utxos[0], dunes: true }] }), /spendable/);
});

test('moving to a new key puts loose Dunes on their own coin', async () => {
  const a = await W.generateKey(), s = await W.generateKey(), v = await W.generateKey();
  const dog = { txid: rnd(), vout: 0, koinu: '100000', inscriptions: true, dunes: false, address: a.address }, dune = { ...dcoin([]), dunes: true, address: a.address };
  const p = await W.buildSweep({ coins: [dog, { txid: rnd(), vout: 0, koinu: '900000000', inscriptions: false, dunes: false, address: a.address }, dune], keyOf: () => a, toSpend: s.address, toVault: v.address });
  assert.equal(W.parseTx(p.hex).vin[0].txid, dune.txid);
});

test('inscribing at one price: the customer pays it exactly, the network takes its cost, the store gets the rest', async () => {
  const k = await W.generateKey(), store = (await W.generateKey()).address, prices = [[30000, '150000000'], [100000, '250000000']];
  assert.deepEqual([1, 30000, 30001, 100000, 100001].map((n) => W.flatPrice(prices, n)), [150000000n, 150000000n, 250000000n, 250000000n, null]);
  assert.equal(W.flatPrice([], 5), null);
  const data = new Uint8Array(30000).fill(3), storeFee = { address: store, flat: 150000000n };
  const coin = (v, i) => ({ txid: String(i + 1).padStart(64, '0'), vout: 0, koinu: String(v), inscriptions: false });
  const q = W.inscriptionQuote({ contentType: 'image/png', data, storeFee });
  const r = await W.buildInscription({ key: k, utxos: [coin(100n * W.KOINU, 0)], to: k.address, contentType: 'image/png', data, storeFee });
  assert.deepEqual([q.total, q.fee, q.platformFee, q.txCount], [r.total, r.fee, r.platformFee, r.txCount]);
  assert.equal(r.total, 150000000n);
  // just enough works, a koinu less doesn't, and what's left is never a coin too small to travel
  const tight = await W.buildInscription({ key: k, utxos: [coin(150000000n + W.DUST, 0)], to: k.address, contentType: 'image/png', data, storeFee });
  assert.equal(W.parseTx(tight.hexes.at(-1)).vout[1].value, W.DUST);
  await assert.rejects(W.buildInscription({ key: k, utxos: [coin(150000000n + W.DUST - 1n, 0)], to: k.address, contentType: 'image/png', data, storeFee }), /Not enough/);
  // one coin covers the price but not the change: the wallet takes a second one instead of giving up
  const two = await W.buildInscription({ key: k, utxos: [coin(150000001n, 0), coin(5n * W.DUST, 1)], to: k.address, contentType: 'image/png', data, storeFee });
  assert.ok(two.total === 150000000n && W.parseTx(two.hexes[0]).vin.length === 2);
  // the network costs more than the price: the store gets nothing, and the quote says what it really costs
  const low = { address: store, flat: 10000000n }, lq = W.inscriptionQuote({ contentType: 'image/png', data, storeFee: low });
  const lr = await W.buildInscription({ key: k, utxos: [coin(100n * W.KOINU, 0)], to: k.address, contentType: 'image/png', data, storeFee: low });
  assert.ok(lr.platformFee === 0n && lr.total === lq.total && lr.total > 30000000n && W.parseTx(lr.hexes[0]).vout.length === 2);
});

test('the time to inscribe: small files take a block, big ones wait for more, one after another', () => {
  assert.deepEqual([[2], [24], [2, 2, 2], [25], [71], [71, 71], [349]].map(W.inscribeMinutes), [1, 1, 1, 3, 5, 8, 24]);
});

test('nodes pass on everything the wallet makes, small coins included', async () => {
  // Dogecoin Core 1.14.6+, GetDogecoinMinRelayFee: 0.001 DOGE per kB, plus 0.01 for every output under 0.01 that isn't a message
  const [a, b, c] = [await W.generateKey(), await W.generateKey(), await W.generateKey()];
  let n = 0; const coin = (v, k, more = {}) => ({ txid: (++n).toString(16).padStart(64, '0'), vout: 0, koinu: String(v), inscriptions: false, address: k.address, ...more });
  const travels = (hex, ins, small, name) => {
    const t = W.parseTx(hex), by = new Map(ins.map((u) => [u.txid, BigInt(u.koinu)]));
    const paid = t.vin.reduce((x, i) => x + by.get(i.txid), 0n) - t.vout.reduce((x, o) => x + o.value, 0n);
    const dust = t.vout.filter((o) => o.value < 1_000_000n && o.script[0] !== 0x6a).length;
    assert.equal(dust, small, `${name}: small coins`);
    const least = BigInt(Math.ceil(hex.length / 2 / 10)) * 1000n + 1_000_000n * BigInt(dust);
    assert.ok(paid >= least, `${name}: pays ${paid}, nodes ask ${least}`);
    assert.ok(paid <= least + 1_100_000n + BigInt(hex.length / 2) * 1000n, `${name}: not much more than needed`);
  };
  const dog = (v = 100_000n, k = b) => coin(v, k, { inscriptions: true });

  for (const [v, small] of [[100_000n, 1], [999_999n, 1], [1_000_000n, 0]]) {
    const ins = dog(v), pay = [coin(W.KOINU, a)];
    travels((await W.buildDoginalSend({ insKey: b, ins, payKey: a, payUtxos: pay, to: c.address })).hex, [ins, ...pay], small, `sending a Doginal on ${v}`);
  }
  // a purse of tiny coins: it takes as many as the fee needs
  const ins = dog(), tiny = Array.from({ length: 5 }, () => coin(900_000n, a));
  travels((await W.buildDoginalSend({ insKey: b, ins, payKey: a, payUtxos: tiny, to: c.address })).hex, [ins, ...tiny], 1, 'paid with tiny coins');
  await assert.rejects(W.buildDoginalSend({ insKey: b, ins, payKey: a, payUtxos: [coin(500_000n, a)], to: c.address }), /Not enough/);

  const side = (k, n_, doge = 0) => ({ vault: k.address, change: k.address, doginals: Array.from({ length: n_ }, () => dog(100_000n, k)), funding: [coin(3n * W.KOINU, k)], doge_koinu: doge });
  for (const [x, y, d, small] of [[1, 0, 200_000_000, 1], [10, 10, 0, 20], [1, 0, 500_000, 2]]) {
    const A = side(a, x), B = side(b, y, d), tx = await W.buildTrade(A, B);
    for (const [k, o] of [[a, A], [b, B]]) await W.signTrade(tx, [k], o);
    travels(W.hex(W.serialize(tx)), [...A.doginals, ...A.funding, ...B.doginals, ...B.funding], small, `trade ${x} for ${y}`);
  }

  const all = [dog(), dog(), dog(5_000_000n), coin(2n * W.KOINU, a)];
  travels((await W.buildSweep({ coins: all, keyOf: (x) => [a, b].find((k) => k.address === x), toSpend: c.address, toVault: c.address })).hex, all, 2, 'moving everything');

  const dunes = [coin(100_000n, b, { dunes: [{ id: '5000000:7', amount: '50' }] })], pay = [coin(W.KOINU, a)];
  travels((await W.buildDuneSend({ holdKey: b, coins: dunes, id: '5000000:7', amount: 20n, to: c.address, payKey: a, payUtxos: pay })).hex, [...dunes, ...pay], 2, 'sending Dunes');

  const sale = dog(), price = 1_000_000n, fee = { fee_koinu: '1000000', fee_address: c.address };
  const listing = { outpoint: `${sale.txid}:0`, seller: b.address, price_koinu: String(price), value_koinu: sale.koinu, script_sig: await W.signListing({ key: b, ins: sale, price }), ...fee };
  const prep = coin(W.PREP, a), purse = [coin(W.KOINU, a)];
  travels((await W.buildPurchase({ key: a, utxos: purse, listing, prep, deliverTo: a.address })).hex, [sale, prep, ...purse], 0, 'buying at the lowest price');
  const p2 = [coin(5n * W.KOINU, a)];
  travels((await W.buildPrep({ key: a, utxos: p2 })).hex, p2, 0, 'prep coins');
  travels((await W.buildPayment({ key: a, utxos: p2, to: [{ address: c.address, koinu: W.DUST }], opReturn: 'DSF:abc' })).hex, p2, 0, 'a payment with a message');
});

test('ÐAWG Protocol: world actions and issuer records are signed over the canonical form', async () => {
  const k = await W.keyFromWIF(await W.wifEncode(Uint8Array.from({ length: 32 }, (_, i) => i + 9), true));
  const a = await W.signWorldAction(k, 'citizen.register', { name: 'Alice' }, 1, 1_800_000_000);
  const { sig, ...body } = a;
  assert.equal(body.by, k.address);
  assert.ok(await W.verifyMessage(k.address, 'DOGE-ACTION:v1\n' + W.canon(body), sig));
  assert.ok(!(await W.verifyMessage(k.address, 'DOGE-ACTION:v1\n' + W.canon({ ...body, name: 'Bob' }), sig)));
  await assert.rejects(W.signWorldAction(k, 'x', {}, 0));
  const r = await W.signIssuerRecord(k, { p: 'dawg', v: 1, op: 'key', world: 'w', new: k.address });
  assert.ok(await W.verifyMessage(k.address, 'DAWG-1\n' + W.canon({ p: 'dawg', v: 1, op: 'key', world: 'w', new: k.address }), r.sig));
  const batch = JSON.parse(W.actionBatch([a, a]));
  assert.equal(batch.op, 'act');
  assert.equal(W.actionFees({ default: 1_000_000, 'citizen.register': 100_000_000 }, batch.acts), 200_000_000n);
});

test('shared wallets: 1 to 15 people, a backup key, older OG Wallet scripts, moving everything', async () => {
  const ks = await Promise.all(Array.from({ length: 16 }, () => W.generateKey()));
  const pubs = ks.map((k) => W.hex(k.pub));
  assert.equal(W.readMultisig(W.sharedScript({ m: 1, pubs: pubs.slice(0, 1) })).n, 1);
  assert.equal(W.readMultisig(W.sharedScript({ m: 15, pubs: pubs.slice(0, 15) })).n, 15);
  assert.throws(() => W.sharedScript({ m: 1, pubs }), /1 to 15/);
  assert.throws(() => W.sharedScript({ m: 2, pubs: [pubs[0], pubs[0], pubs[1]] }), /twice/);
  const rec = { pub: pubs[15], after: 5_300_000 };
  const r13 = W.sharedScript({ m: 7, pubs: pubs.slice(0, 13), recovery: rec });
  assert.ok(r13.length <= 520);
  assert.deepEqual(W.readMultisig(r13).recovery, rec);
  assert.throws(() => W.sharedScript({ m: 7, pubs: pubs.slice(0, 14), recovery: rec }), /1 to 13/);
  assert.throws(() => W.sharedScript({ m: 1, pubs: pubs.slice(0, 2), recovery: { pub: pubs[0], after: 9 } }), /backup key must not/);
  const sorted = [...pubs.slice(0, 3)].sort(), unsorted = [sorted[2], sorted[0], sorted[1]];
  const legacy = W.concat([0x52], ...unsorted.map((p) => W.concat([33], W.unhex(p))), [0x53, 0xae]);
  assert.equal(W.readMultisig(legacy).legacy, true);
  assert.equal(W.readMultisig(W.multisigScript(unsorted, 2)).legacy, false);
  assert.throws(() => W.readMultisig(W.concat(r13.slice(0, -1), [0x00])), /Not a shared/);
  const r = W.multisigScript(pubs.slice(0, 3), 2), here = await W.multisigAddress(r);
  const coins = [{ txid: 'aa'.repeat(32), vout: 0, koinu: 100_000n, inscriptions: true, dunes: false }];
  await assert.rejects(W.buildMigration({ redeem: r, utxos: coins, toAddress: here }), /different address/);
  await assert.rejects(W.buildMigration({ redeem: r, utxos: coins, toAddress: ks[0].address }), /plain coins/);
  await assert.rejects(W.buildMigration({ redeem: r, utxos: [{ ...coins[0], disputed: true }], toAddress: ks[0].address }), /disagree/);
});

test('a shared wallet acts in DogeWorld: each member signs the same body', async () => {
  const ks = await Promise.all([W.generateKey(), W.generateKey(), W.generateKey()]);
  const r = W.sharedScript({ m: 2, pubs: ks.map((k) => W.hex(k.pub)) });
  let a = await W.sharedWorldAction(r, 'ent.wallet', { charter: 'ab'.repeat(32) + 'i0', wallet: await W.multisigAddress(r) }, 1, 1_800_000_000);
  assert.equal(a.by, await W.multisigAddress(r));
  a = await W.signAsMember(a, ks[0]); a = await W.signAsMember(a, ks[2]);
  assert.deepEqual(Object.keys(a.sigs).sort(), [W.hex(ks[0].pub), W.hex(ks[2].pub)].sort());
  const { sigs, ...plain } = a;
  for (const k of [ks[0], ks[2]]) assert.ok(await W.verifyMessage(k.address, W.actionMessage(plain), sigs[W.hex(k.pub)]));
  await assert.rejects(W.signAsMember(a, await W.generateKey()), /isn’t one of/);
});

test('pay by name: a ÐTag only counts with its owner’s signature', async () => {
  const a = await W.generateKey(), b = await W.generateKey(), c = await W.generateKey();
  const row = { tag: 'doge-bakery', address: a.address, redeem: null, sigs: { [a.address]: await W.signMessage(a, W.paytagClaim('doge-bakery', a.address)) } };
  assert.ok(await W.checkPaytag(row, '@Doge-Bakery'));
  assert.ok(!(await W.checkPaytag(row, '@doge-bakerz')));                                   // another name
  assert.ok(!(await W.checkPaytag({ ...row, address: b.address, sigs: { [b.address]: row.sigs[a.address] } }, '@doge-bakery')));
  assert.ok(!(await W.checkPaytag({ ...row, sigs: { [a.address]: 'not base64!' } }, '@doge-bakery')));
  const r = W.hex(W.sharedScript({ m: 2, pubs: [a, b, c].map((k) => W.hex(k.pub)) })), addr = await W.multisigAddress(r);
  const sig = async (k) => W.signMessage(k, W.paytagClaim('farm', addr, r));
  const one = { tag: 'farm', address: addr, redeem: r, sigs: { [W.hex(a.pub)]: await sig(a) } };
  assert.ok(!(await W.checkPaytag(one, '@farm')));                                           // 1 of 2
  const two = { ...one, sigs: { ...one.sigs, [W.hex(c.pub)]: await sig(c) } };
  assert.ok(await W.checkPaytag(two, '@farm'));
  assert.ok(!(await W.checkPaytag({ ...two, address: a.address }, '@farm')));                 // script isn't that address's
});
