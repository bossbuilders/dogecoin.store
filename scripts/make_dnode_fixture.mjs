// Regenerates tests/fixtures/dnode_asset.json: a small public asset and a private one, inscribed with ÐWallet's own code.
// Test keys only. Run: node scripts/make_dnode_fixture.mjs > tests/fixtures/dnode_asset.json
import * as W from '../store/static/wallet/core.js';
import * as A from '../store/static/wallet/asset.js';
const key = await W.keyFromWIF(await W.wifEncode(Uint8Array.from({ length: 32 }, (_, i) => i + 9), true));
let n = 0;
async function inscribe(data, contentType) {
  const utxos = [{ txid: (++n).toString(16).padStart(64, '0'), vout: 0, koinu: String(50n * W.KOINU), inscriptions: false }];
  return W.buildInscription({ key, utxos, to: key.address, contentType, data });
}
async function asset(data, opts) {
  const p = await A.plan(data, 900), txs = [], ids = [];
  for (const x of p.parts) { const r = await inscribe(x.data, 'application/octet-stream'); txs.push(...r.hexes); ids.push(r.id); }
  const m = await inscribe(await A.manifest({ ...opts, plan: p, ids }), 'application/json');
  txs.push(...m.hexes);
  return { id: m.id, parts: ids, sha256: p.sha256, txs };
}
const file = Uint8Array.from({ length: 4000 }, (_, i) => (i * i + 7) % 251), code = A.newCode();
const secret = await A.encrypt(new TextEncoder().encode('much secret, very private'), { name: 'plan.txt', mime: 'text/plain', code });
console.log(JSON.stringify({ file: Buffer.from(file).toString('hex'), code, public: await asset(file, { name: 'doge.bin', mime: 'application/octet-stream' }), private: await asset(secret, { encrypted: true, name: 'plan.txt' }) }));
