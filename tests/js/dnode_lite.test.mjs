// Ðnode Lite: an asset rebuilt on the device from raw transactions, and what happens when they're tampered with.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import * as W from '../../store/static/wallet/core.js';
import { rebuild } from '../../store/static/js/dnode-lite.js';
import { decrypt } from '../../store/static/wallet/asset.js';

const fx = JSON.parse(fs.readFileSync(new URL('../fixtures/dnode_asset.json', import.meta.url)));
const all = new Map();
for (const h of [...fx.public.txs, ...fx.private.txs]) all.set(await W.txid(Uint8Array.from(Buffer.from(h, 'hex'))), h);
// what a node sends: the content-carrying transactions, last to first (it leaves out the one that only funds them)
const send = (change = (x) => x) => async (id) => { const out = []; for (let t = id; all.has(t) && all.has(W.parseTx(all.get(t)).vin[0].txid); t = W.parseTx(all.get(t)).vin[0].txid) out.push(all.get(t)); return change(out); };

test('rebuilds public and private assets', async () => {
  const p = await rebuild(fx.public.id, send());
  assert.equal(Buffer.from(p.data).toString('hex'), fx.file);
  const s = await rebuild(fx.private.id, send());
  assert.equal(new TextDecoder().decode((await decrypt(s.data, { code: fx.code })).data), 'much secret, very private');
});
test('refuses missing, changed or swapped transactions', async () => {
  for (const f of [(x) => x.slice(1), (x) => x.slice(0, -1), (x) => [], (x) => x.map((h) => h.replace(/..$/, 'ff')), (x) => fx.private.txs]) await assert.rejects(rebuild(fx.public.id, send(f)));
  await assert.rejects(rebuild('nope', send()), /asset id/);
  await assert.rejects(rebuild(fx.public.parts[0], send()));
});
