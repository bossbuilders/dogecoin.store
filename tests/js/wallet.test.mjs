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
  await assert.rejects(W.encryptKey(k, 'short'), /at least 10/);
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
