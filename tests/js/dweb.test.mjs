// ÐWeb in ÐWallet: the site format (same cases as the gateway), the file checks, and the plan.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { deflateRawSync } from 'node:zlib';
import * as W from '../../store/static/wallet/core.js';
import * as D from '../../store/static/wallet/dweb.js';

const enc = (s) => new TextEncoder().encode(s), V = JSON.parse(readFileSync(new URL('../vectors/dweb.json', import.meta.url)));
const rnd = () => W.hex(crypto.getRandomValues(new Uint8Array(32)));
const site = (extra = {}) => Object.entries({ 'index.html': '<h1>Hi</h1>', 'style.css': 'h1{color:gold}', ...extra }).map(([path, t]) => ({ path, data: typeof t === 'string' ? enc(t) : t }));

test('site lists: the same answers as the gateway', () => {
  for (const v of V.sites) { let ok = true; try { D.readSite(enc(v.text)); } catch { ok = false; } assert.equal(ok, v.ok, v.name); }
  for (const [id, code] of V.codes) assert.equal(D.toCode(id), code);
  assert.equal(D.addressOf('https://sites.example', V.codes[0][0]), `https://${V.codes[0][1]}.sites.example/`);
});

function zip(files, { tamper = (x) => x, method = 8 } = {}) {
  const parts = [], dir = []; let at = 0;
  for (const [name, text] of Object.entries(files)) {
    const n = Buffer.from(name), raw = Buffer.from(text), z = method === 8 ? deflateRawSync(raw) : raw, h = Buffer.alloc(30), c = Buffer.alloc(46);
    h.writeUInt32LE(0x04034b50, 0); h.writeUInt16LE(method, 8); h.writeUInt32LE(z.length, 18); h.writeUInt32LE(raw.length, 22); h.writeUInt16LE(n.length, 26);
    c.writeUInt32LE(0x02014b50, 0); c.writeUInt16LE(method, 10); c.writeUInt32LE(z.length, 20); c.writeUInt32LE(raw.length, 24); c.writeUInt16LE(n.length, 28); c.writeUInt32LE(at, 42);
    parts.push(h, n, z); dir.push(tamper(c), n); at += 30 + n.length + z.length;
  }
  const d = Buffer.concat(dir), e = Buffer.alloc(22); e.writeUInt32LE(0x06054b50, 0); e.writeUInt16LE(Object.keys(files).length, 8); e.writeUInt16LE(Object.keys(files).length, 10); e.writeUInt32LE(d.length, 12); e.writeUInt32LE(at, 16);
  return new Uint8Array(Buffer.concat([...parts, d, e]));
}
test('zip files', async () => {
  const f = { 'my site/index.html': '<h1>é</h1>'.repeat(500), 'my site/img/a.svg': '<svg/>', '__MACOSX/x': 'x', 'my site/.DS_Store': 'x' };
  for (const method of [0, 8]) {
    const c = await D.check(await D.unzip(zip(f, { method })));
    assert.deepEqual(c.files.map((x) => x.path), ['/img/a.svg', '/index.html']); assert.deepEqual(c.problems, []);
    assert.equal(new TextDecoder().decode(c.files[1].data), f['my site/index.html']);
  }
  const size = (n) => (c) => { c.writeUInt32LE(n, 24); return c; };
  await assert.rejects(D.unzip(zip({ a: 'x'.repeat(9999) }, { tamper: size(10) })), /can’t be read/);         // says 10 bytes, unpacks to more
  await assert.rejects(D.unzip(zip({ a: 'x' }, { tamper: size(4e9) })), /too big/);
  await assert.rejects(D.unzip(zip({ a: 'x' }, { tamper: (c) => { c.writeUInt16LE(1, 8); return c; } })), /password/);
  await assert.rejects(D.unzip(enc('not a zip at all, sorry about that')), /can’t be read/);
  const c = await D.check(await D.unzip(zip({ '../../etc/x.html': 'x', 'index.html': 'x' })));
  assert.match(c.problems.join(), /rename/);
});

test('what’s refused before anyone pays', async () => {
  const bad = async (extra, re) => assert.match((await D.check(site(extra))).problems.join('\n'), re);
  const wif = (await W.generateKey()).wif;
  assert.ok(wif);
  await bad({ 'notes.txt': `key: ${wif}` }, /private key/);
  await bad({ 'app.js': 'x="-----BEGIN RSA PRIVATE KEY-----"' }, /private key/);
  for (const n of ['.env', '.git-credentials', 'server.key', 'wallet.dat', 'dogecoin-store-wallet-D1234.json', 'store.sqlite3']) await bad({ [n]: 'x' }, /looks private/);
  await bad({ 'form.php': '<?php' }, /running server/); await bad({ 'setup.exe': 'x' }, /kind of file/); await bad({ 'my photo.png': 'x' }, /rename/); await bad({ 'e.css': '' }, /empty/);
  await bad({ 'big.png': new Uint8Array(500_001) }, /501 KB/); await bad({ 'a.png': new Uint8Array(499_000), 'b.png': new Uint8Array(499_999), 'c.png': new Uint8Array(9000) }, /Together/);
  assert.match((await D.check([{ path: 'home.html', data: enc('x') }])).problems.join(), /index\.html/);
  assert.match((await D.check([])).problems.join(), /Pick/);
  const almost = wif.slice(0, -1) + (wif.endsWith('A') ? 'B' : 'A');
  assert.deepEqual((await D.check(site({ 'a.txt': almost }))).problems, []);                                  // wrong checksum: only looks like a key
  const w = (await D.check(site({ 'a.html': '<script src="https://cdn.example/x.js"></script><form>', 'b.html': '<a href="https://shop.example">ok</a>' }))).warnings.join('\n');
  assert.match(w, /a\.html loads something/); assert.match(w, /form/); assert.doesNotMatch(w, /b\.html/);
});

test('the plan: every part signed first, exact price, each paid from the last one’s change', async () => {
  const key = await W.generateKey(), to = (await W.generateKey()).address, house = (await W.generateKey()).address;
  const c = await D.check(site({ 'a.txt': 'same', 'b.txt': 'same', 'big.svg': `<svg>${'x'.repeat(40_000)}</svg>` }));
  const start = [{ txid: rnd(), vout: 1, koinu: '1500000000', inscriptions: false, dunes: false }, { txid: rnd(), vout: 0, koinu: '900000000000', inscriptions: false, dunes: true }];
  const p = await D.plan({ key, utxos: start, to, title: 'Test', files: c.files, price: () => ({ address: house, flat: 200_000_000n }) });
  assert.equal(p.fresh, 4);                                                                                  // a.txt and b.txt are one file on the chain
  const spent = new Set(), made = new Map(start.map((u) => [`${u.txid}:${u.vout}`, BigInt(u.koinu)]));
  let paid = 0n, kept = 0n, fees = 0n; const back = await W.scriptFor(key.address), mine = await W.scriptFor(to), h = await W.scriptFor(house);
  for (const ch of p.chains) for (const x of ch.hexes) {
    const t = W.parseTx(x), id = await W.txid(W.unhex(x)); let inn = 0n, out = 0n;
    for (const v of t.vin) { const k = `${v.txid}:${v.vout}`; assert.ok(made.has(k) && !spent.has(k)); spent.add(k); inn += made.get(k); }
    t.vout.forEach((o, i) => { made.set(`${id}:${i}`, o.value); out += o.value; if (W.hex(o.script) === W.hex(h)) paid += o.value; if (W.hex(o.script) === W.hex(mine)) kept += o.value; });
    fees += inn - out;
  }
  assert.ok(!spent.has(`${start[1].txid}:0`));                                                               // the Dunes coin isn't touched
  assert.equal(p.total, 1_000_000_000n); assert.ok(paid === p.platformFee && paid > 800_000_000n); assert.equal(kept, 500_000n);      // five at one price, network cost included
  assert.equal(fees + paid + kept, p.total); assert.equal(fees, p.fee);
  let left = 0n; for (const [k, v] of made) if (!spent.has(k) && k !== `${start[1].txid}:0`) left += v;
  assert.equal(left + fees, 1_500_000_000n); assert.ok(back);
  const m = D.readSite(W.readInscription(p.chains.at(-1).hexes).data);
  assert.equal(m.map['/a.txt'], m.map['/b.txt']); assert.equal(p.code, D.toCode(p.id));
  // an update pays only for what changed, and points back
  const c2 = await D.check(site({ 'a.txt': 'new', 'b.txt': 'same', 'big.svg': `<svg>${'x'.repeat(40_000)}</svg>` }));
  const q = await D.plan({ key, utxos: start, to, title: 'Test', files: c2.files, prev: p.id, have: p.ids });
  assert.equal(q.fresh, 1); assert.equal(D.readSite(W.readInscription(q.chains.at(-1).hexes).data).prev, p.id);
  await assert.rejects(D.plan({ key, utxos: [{ ...start[0], koinu: '5000000' }], to, files: c.files }), /Not enough/);
  assert.equal(W.spendable({ koinu: '900000000', inscriptions: false, dunes: false, reserved: true }), false);
});

test('quick page can’t be used to sneak code in', () => {
  const x = '"><script>alert(1)</script>', [f] = D.quickPage({ name: x, line: x, about: x, links: [{ label: x, url: 'https://a.example/"><script>' }] }), t = new TextDecoder().decode(f.data);
  assert.ok(!/<script/i.test(t)); assert.throws(() => D.quickPage({ name: 'a', links: [{ url: 'javascript:alert(1)' }] }), /can’t be used/); assert.throws(() => D.quickPage({ name: ' ' }), /name/);
});
