// The shop inside a site: its keys, locked orders, price checks and matching payments.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createECDH, webcrypto as wc } from 'node:crypto';
import * as W from '../../store/static/wallet/core.js';
import * as S from '../../store/static/wallet/shop.js';

const enc = new TextEncoder(), b64 = (u) => Buffer.from(u).toString('base64url');
async function lock(keys, plain) {                                              // what the shop page does, written a second time with other tools
  const a = createECDH('prime256v1'); const e = a.generateKeys(), shared = a.computeSecret(Buffer.from(keys.pub, 'base64url'));
  const k = await wc.subtle.deriveKey({ name: 'HKDF', hash: 'SHA-256', salt: e, info: enc.encode(`dweb-order:v1 ${keys.box}`) }, await wc.subtle.importKey('raw', shared, 'HKDF', false, ['deriveKey']), { name: 'AES-GCM', length: 256 }, false, ['encrypt']);
  const iv = wc.getRandomValues(new Uint8Array(12));
  return { v: 1, box: keys.box, e: b64(e), iv: b64(iv), c: b64(new Uint8Array(await wc.subtle.encrypt({ name: 'AES-GCM', iv }, k, enc.encode(plain)))) };
}
const order = (x = {}) => JSON.stringify({ v: 1, site: 'S', code: 'ABC234', items: [['1', 2]], amount: '2500012345', name: 'Ann', contact: 'ann@example.com', address: '', note: '', at: 1000, ...x });

test('public keys are worked out right', () => {
  for (const d of [1n, 2n, 3n, 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632550n, BigInt(`0x${W.hex(wc.getRandomValues(new Uint8Array(31)))}`)]) {
    const e = createECDH('prime256v1'); e.setPrivateKey(d.toString(16).padStart(64, '0'), 'hex');
    assert.equal(W.hex(S.publicOf(d)), e.getPublicKey('hex'));
  }
});

test('only the shop can open an order', async () => {
  const me = await W.generateKey(), k = await S.shopKeys(me), again = await S.shopKeys(await W.keyFromWIF(me.wif)), other = await S.shopKeys(await W.generateKey());
  assert.deepEqual([again.pub, again.box, again.secret], [k.pub, k.box, k.secret]);                                // the key file brings the shop back
  assert.equal(await W.sha256hex(k.secret), k.box); assert.ok(!W.hex(me.priv).includes(k.secret));
  const o = await lock(k, order()), t = await S.openOrder(again, o);
  assert.deepEqual([t.code, t.amount, t.items, t.name], ['ABC234', 2500012345n, [['1', 2]], 'Ann']);
  await assert.rejects(S.openOrder(other, o));
  await assert.rejects(S.openOrder(k, { ...o, c: o.c.slice(0, -4) + 'AAAA' }));
  for (const bad of [{ code: '<b>' }, { amount: '-5' }, { amount: 5 }, { items: [] }, { items: [['1', 0]] }, { items: [['1', 1.5]] }]) await assert.rejects(S.openOrder(k, await lock(k, order(bad))), /not an order/, JSON.stringify(bad));
  assert.equal((await S.openOrder(k, await lock(k, order({ name: 'x'.repeat(5000), note: 7 })))).name.length, 80);
});

test('an order is checked against the shop’s own prices', () => {
  const shop = { items: [{ id: '1', name: 'Pizza', price: '10' }, { id: '2', name: 'Pop', price: '2.5' }], ship: '5' }, o = (items, amount) => ({ items, amount });
  assert.equal(S.judge(o([['1', 2]], 25n * W.KOINU + 77n), shop), '');
  assert.match(S.judge(o([['1', 2], ['2', 1]], 25n * W.KOINU + 77n), shop), /too low: it should be 27\.5/);
  assert.match(S.judge(o([['9', 1]], 25n * W.KOINU), shop), /doesn’t have/); assert.match(S.judge(o([['1', 1]], 25n * W.KOINU), null), /didn’t come from/);
});

test('one payment is for one order', () => {
  const o = (id, amount, at, paid) => ({ id, amount: BigInt(amount), at, paid }), h = (txid, d, time) => ({ txid, delta_koinu: d, time, confirmations: 1 }), T = 1_700_000_000;
  assert.deepEqual(Object.keys(S.payments([o('a', 100, T * 1000), o('b', 100, T * 1000 + 5), o('c', 200, T * 1000)], [h('t1', 100, T + 60), h('t2', 199, T), h('t3', -200, T)])), ['a']);
  assert.deepEqual(S.payments([o('a', 100, T * 1000, 't1'), o('b', 100, T * 1000)], [h('t1', 100, T + 60)]), {});
  assert.deepEqual(S.payments([o('a', 100, T * 1000)], [h('old', 100, T - 10000)]), {});                              // a payment from before the order
  assert.deepEqual(Object.keys(S.payments([o('a', 100, T * 1000)], [h('new', 100, null)])), ['a']);
});

test('the shop’s files', async () => {
  const keys = await S.shopKeys(await W.generateKey()), photo = { path: 'p1.jpg', data: Uint8Array.of(1) }, base = { name: '<b>Ann’s</b>', pay: 'D1', keys, products: [{ name: 'Pizza', price: '10.50', photo }, { name: 'Pop', price: '2' }] };
  const { shop, files } = S.shopFiles({ ...base, ship: '0', wallet: 'https://w.example/' });
  assert.deepEqual(files.map((f) => f.path), ['index.html', 'shop.json', 'p1.jpg']); assert.deepEqual(S.readShop(files[1].data), shop);
  assert.deepEqual(shop.items, [{ id: '1', name: 'Pizza', price: '10.5', photo: '/p1.jpg' }, { id: '2', name: 'Pop', price: '2' }]); assert.ok(!('ship' in shop) && !('deliver' in shop));
  const html = new TextDecoder().decode(files[0].data);
  assert.ok(!html.includes('<b>Ann') && html.split('<script>').length === 2 && html.split('</script>').length === 2 && !html.includes(W.hex(Buffer.from(keys.secret))) && !JSON.stringify(shop).includes(keys.secret));
  for (const [x, re] of [[{ products: [] }, /Add a product/], [{ products: [{ name: 'a', price: 'ten' }] }, /price/], [{ products: [{ name: 'a', price: '0.01' }] }, /at least/], [{ products: [{ name: '', price: '1' }] }, /needs a name/], [{ name: ' ' }, /name/], [{ ship: 'x' }, /Delivery/]]) assert.throws(() => S.shopFiles({ ...base, ...x }), re);
});
