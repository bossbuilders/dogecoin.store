// Multi-part assets and private files (store/static/wallet/asset.js).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import * as A from '../../store/static/wallet/asset.js';
import * as W from '../../store/static/wallet/core.js';

const text = (s) => new TextEncoder().encode(s), str = (b) => new TextDecoder().decode(b);

test('split, manifest and reassembly', async () => {
  const data = Uint8Array.from({ length: 2500 }, (_, i) => i % 256), p = await A.plan(data, 1000);
  assert.deepEqual(p.parts.map((x) => x.size), [1000, 1000, 500]);
  const ids = ['a', 'b', 'c'].map((c) => c.repeat(64) + 'i0');
  const m = JSON.parse(str(await A.manifest({ name: 'x', plan: p, ids })));
  assert.deepEqual(await A.assemble(m, p.parts.map((x) => x.data)), data);
  await assert.rejects(A.assemble(m, [p.parts[1].data, p.parts[0].data, p.parts[2].data]));
  await assert.rejects(A.assemble(m, [p.parts[0].data, p.parts[1].data]));
  await assert.rejects(A.manifest({ plan: p, ids: ids.slice(1) }), /aren’t inscribed/);
  assert.equal(JSON.parse(str(await A.manifest({ name: 'secret-name.txt', plan: p, ids, encrypted: true }))).name, undefined);
});

test('private files open only with their code or key', async () => {
  const code = A.newCode(), data = text('such privacy'), a = await A.newRecipient(), b = await A.newRecipient(), c = await A.newRecipient();
  const blob = await A.encrypt(data, { name: 'n.txt', mime: 'text/plain', code, recipients: [a.publicKey] });
  assert.ok(!str(blob).includes('such privacy') && !str(blob).includes('n.txt'));
  const o = await A.decrypt(blob, { code: code.toLowerCase().replaceAll('-', ' ') });
  assert.equal(str(o.data), 'such privacy'); assert.equal(o.name, 'n.txt');
  assert.equal(str((await A.decrypt(blob, { recipient: a })).data), 'such privacy');
  await assert.rejects(A.decrypt(blob, { recipient: b }));
  await assert.rejects(A.decrypt(blob, { code: A.newCode() }), /doesn’t open/);
  await assert.rejects(A.decrypt(blob, { code: 'short' }), /recovery code/);
  for (const i of [20, blob.length - 1, blob.length - 20]) { const t = blob.slice(); t[i] ^= 1; await assert.rejects(A.decrypt(t, { code })); }
  // someone added later, without inscribing again
  const g = await A.grant(blob, { code }, b.publicKey);
  assert.equal(str((await A.decryptWithGrant(blob, g, b)).data), 'such privacy');
  await assert.rejects(A.decryptWithGrant(blob, g, c));
  assert.notDeepEqual(await A.encrypt(data, { code }), await A.encrypt(data, { code }));   // fresh key every time
  await assert.rejects(A.encrypt(data, {}));
  assert.equal(new Set(Array.from({ length: 50 }, A.newCode)).size, 50);
});

test('the shared fixture: what ÐWallet inscribes is what Python rebuilds', async () => {
  const fx = JSON.parse(fs.readFileSync(new URL('../fixtures/dnode_asset.json', import.meta.url)));
  const start = [];                                                   // each inscription begins where the chain of coins does
  const ids = await Promise.all(fx.private.txs.map((h) => W.txid(Uint8Array.from(Buffer.from(h, 'hex')))));
  fx.private.txs.forEach((h, i) => { if (i === 0 || W.parseTx(h).vin[0].txid !== ids[i - 1]) start.push(i); });
  const pieces = start.map((s, k) => W.readInscription(fx.private.txs.slice(s, start[k + 1])));
  const m = JSON.parse(str(pieces.at(-1).data));
  const blob = await A.assemble(m, pieces.slice(0, -1).map((x) => x.data));
  assert.equal(str((await A.decrypt(blob, { code: fx.code })).data), 'much secret, very private');
});
