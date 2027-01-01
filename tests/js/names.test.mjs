// Names in ÐWallet: the lock that fixes every letter (the open standard's own cases), and who gets paid.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as W from '../../store/static/wallet/core.js';
import * as secp from '../../store/static/wallet/vendor/noble-secp256k1.esm.js';
import * as N from '../../store/static/wallet/names.js';

const push = (h) => { const b = W.unhex(h); return !b.length ? Uint8Array.of(0) : b.length === 1 && b[0] >= 1 && b[0] <= 16 ? Uint8Array.of(0x50 + b[0]) : W.concat([b.length], b); };
const coin = (koinu, x = 'ab') => ({ txid: x.repeat(32), vout: 0, koinu: String(koinu), inscriptions: false, dunes: false });

test('the lock is the standard’s lock', async () => {
  for (const v of JSON.parse(readFileSync(new URL('../vectors/name-lock.json', import.meta.url))).vectors) {
    const l = await W.fixedLock(W.unhex(v.pubkey), v.pushes_hex.map(push));
    assert.equal(W.hex(l), v.redeem_hex); assert.equal(W.hex(await W.hash160(l)), v.p2sh_hash160);
  }
});

// The network checks each signature against the key it's locked with. The pretend chain in the phone tests doesn't, so it's done here.
async function signed(r, spend, locker) {
  const [commit, reveal] = r.hexes.map(W.parseTx), good = async (tx, i, prev, pub) => { const sig = W.stackOf(tx.vin[i].script).at(-2); assert.equal(sig.at(-1), 1); return secp.verify(sig.slice(0, -1), await W.sighash(tx, i, prev), pub, { strict: true }); };
  const own = await W.scriptFor(spend.address), lock = W.stackOf(reveal.vin[0].script).at(-1);
  assert.ok(await good(commit, 0, own, spend.pub) && await good(reveal, 1, own, spend.pub) && await good(reveal, 0, lock, locker || lock.slice(1, 34)));
}

test('names, and what isn’t one', () => {
  for (const [s, w] of [['Maria.DOGE', 'maria.doge'], [' ｍaria.dogecoin ', 'maria.dogecoin'], ['a-1.doge', 'a-1.doge']]) assert.equal(N.normal(s), w);
  for (const s of ['', 'maria', '.doge', 'a.b.doge', '-a.doge', 'a-.doge', 'a_b.doge', 'jоn.doge', '\u212a.doge', 'maria．doge', 'a.dogee', `${'a'.repeat(64)}.doge`, 'D8mZ.eth']) assert.equal(N.normal(s), null, s);
});

test('two transactions: the first hides the name, the second can’t be changed', async () => {
  const spend = await W.generateKey(), vault = await W.generateKey(), utxos = [coin(5n * W.KOINU)];
  const r = await N.build({ spend, holder: vault, utxos, name: 'maria.doge', price: () => ({ address: vault.address, flat: 3n * W.KOINU / 2n }) });
  assert.equal(r.hexes.length, 2); await signed(r, spend, null);
  assert.ok(!r.hexes[0].includes(Buffer.from('maria').toString('hex')) && r.hexes[1].includes(Buffer.from('maria.doge').toString('hex')));
  const [commit, reveal] = r.hexes.map(W.parseTx), st = W.stackOf(reveal.vin[0].script), lock = st.at(-1);
  assert.deepEqual([reveal.vin[0].txid, reveal.vin[0].vout, reveal.vin[1].txid, reveal.vin[1].vout], [r.txids[0], 0, r.txids[0], 1]);
  assert.equal(W.hex(commit.vout[0].script), W.hex(W.p2shScript(await W.hash160(lock))));
  assert.equal(W.hex(lock), W.hex(await W.fixedLock(lock.slice(1, 34), st.slice(0, -2).map((d) => push(W.hex(d))))));
  assert.notEqual(W.hex(lock.slice(1, 34)), W.hex(spend.pub)); assert.notEqual(W.hex(lock.slice(1, 34)), W.hex(vault.pub));   // a key for this once only
  assert.equal(await W.addressOfScript(reveal.vout[0].script), vault.address);
  assert.ok(r.total === 3n * W.KOINU / 2n && r.platformFee > W.KOINU);                                                          // one price, network cost included
  const again = await N.build({ spend, holder: vault, utxos, name: 'maria.doge' });
  assert.notEqual(W.hex(W.parseTx(again.hexes[0]).vout[0].script), W.hex(commit.vout[0].script));                              // so it can’t be guessed from the first transaction
});

test('what a name points at is signed by whoever holds it', async () => {
  const spend = await W.generateKey(), vault = await W.generateKey(), site = `${'cd'.repeat(32)}i0`;
  const r = await N.build({ spend, holder: vault, utxos: [coin(5n * W.KOINU)], name: 'maria.doge', record: { site, address: spend.address } }), lock = W.stackOf(W.parseTx(r.hexes[1]).vin[0].script).at(-1);
  assert.equal(W.hex(lock.slice(1, 34)), W.hex(vault.pub));
  await signed(r, spend, vault.pub);
  const back = W.readInscription(r.hexes);
  assert.deepEqual([back.contentType, JSON.parse(new TextDecoder().decode(back.data))], ['application/json', { p: 'dns', op: 'config', name: 'maria.doge', site, address: spend.address }]);
  await assert.rejects(N.build({ spend, holder: vault, utxos: [coin(5n * W.KOINU)], name: 'Maria.doge' }), /letters/);
  await assert.rejects(N.build({ spend, holder: vault, utxos: [coin(5n * W.KOINU)], name: 'maria.doge', record: { url: `https://a.example/${'x'.repeat(2000)}` } }), /too long/);
  for (const l of [1, 20, 21, 63]) await N.build({ spend, holder: vault, utxos: [coin(5n * W.KOINU)], name: `${'a'.repeat(l)}.dogecoin` });
});

test('who gets paid, and when to be careful', () => {
  const i = { name: 'maria.doge', free: false, pay: 'D1', final: true, held: 5000 };
  assert.deepEqual(N.payTo(i, 'D1'), { address: 'D1', warn: '', bad: false });
  assert.match(N.payTo(i).warn, /haven’t paid/); assert.equal(N.payTo(i).bad, false);
  assert.match(N.payTo(i, 'D2').warn, /different address/); assert.equal(N.payTo(i, 'D2').bad, true);
  assert.match(N.payTo({ ...i, final: false }, 'D1').warn, /less than an hour/); assert.match(N.payTo({ ...i, held: 100, age: 900 }, 'D1').warn, /new holder/); assert.match(N.payTo({ ...i, held: 100, age: 103 }, 'D1').warn, /registered in/);
  assert.throws(() => N.payTo({ name: 'x.doge', free: true }), /Nobody/); assert.throws(() => N.payTo({ ...i, pay: null }), /can’t be paid/);
  assert.equal(N.tagLink('maria.doge', '5', { gateway: 'https://sites.example', wallet: 'x' }), 'https://maria.doge.sites.example/.dweb/pay?amount=5');
  assert.equal(N.tagLink('maria.doge', '', { gateway: '', wallet: 'https://w.example/wallet/' }), 'https://w.example/wallet/#pay=maria.doge');
});
