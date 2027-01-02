// The shared ÐSocial client, against real relays on this computer.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createPrivateKey, createPublicKey, randomBytes } from 'node:crypto';
import * as W from '../../store/static/wallet/core.js';
import { rules, canon } from '../../dsocial/rules/rules.mjs';
import { Relay } from '../../dsocial/relay/relay.mjs';
import { MemoryKeep } from '../../dsocial/client/keep.mjs';
import { Me, x25519Public, b64u } from '../../dsocial/client/me.mjs';
import * as S from '../../store/static/wallet/social.js';
import { Pool } from '../../dsocial/client/pool.mjs';
import { startOf, spoken, FIRST_RECORD } from '../../dsocial/client/chain.mjs';
import * as Profile from '../../dsocial/client/profile.mjs';
import { hasSecret } from '../../dsocial/client/secret.mjs';
import { Person, Device, Dogecoin, eid, now, until } from '../../dsocial/relay/testing/people.mjs';

const R = rules(W), EASY = { burst: 1e6, perSecond: 1e6 };
async function relays(t, n = 3) {
  const all = [];
  for (let i = 0; i < n; i++) { const r = new Relay({ dir: ':memory:', limits: EASY }); r.port = await r.listen(0); r.url = `ws://127.0.0.1:${r.port}/dsocial`; all.push(r); t.after(() => r.off || r.stop()); }
  return all;
}
function pool(t, all) { const p = new Pool({ urls: all.map((r) => r.url), rules: R }).start(); t.after(() => p.stop()); return p; }
const wallet = (key, q) => S.signDevice(key, S.readRequest(q));
async function newMe() { const key = await W.generateKey(), me = await new Me({ keep: new MemoryKeep(), rules: R }).load(); await me.accept(await wallet(key, await me.begin())); return { key, me }; }

test('the message key matches Node’s own X25519', () => {
  for (let i = 0; i < 5; i++) {
    const s = randomBytes(32), k = createPrivateKey({ key: Buffer.concat([Buffer.from('302e020100300506032b656e04220420', 'hex'), s]), format: 'der', type: 'pkcs8' });
    assert.equal(b64u(x25519Public(s)), createPublicKey(k).export({ format: 'jwk' }).x);
  }
});

test('making a device, and what it accepts from a wallet', async () => {
  const key = await W.generateKey(), other = await W.generateKey(), me = await new Me({ keep: new MemoryKeep(), rules: R }).load();
  assert.equal(me.state, 'none');
  const q = await me.begin();
  assert.equal(me.state, 'waiting');
  assert.deepEqual(await me.begin(), q);                                     // asking again keeps the same key
  await assert.rejects(me.event('post', { text: 'early' }), /approved/);
  await assert.rejects(crypto.subtle.exportKey('jwk', me.device.key));       // the key can't be copied out
  const good = await wallet(key, q), strange = { ...q, dev: (await Device.make()).dev };
  await assert.rejects(me.accept(await wallet(key, strange)), /another device/);
  await assert.rejects(me.accept({ ...good, exp: good.exp + 1 }));
  const { sig, ...wrong } = { ...await wallet(other, q), id: good.id };
  await assert.rejects(me.accept({ ...wrong, sig: await W.signMessage(other, R.recordText(wrong)) }), /wrong wallet/);
  await me.accept(good);
  assert.equal(me.state, 'approved');
  await assert.rejects(me.accept(await wallet(other, q)), /another identity/);
  const again = await new Me({ keep: me.keep, rules: R }).load();
  assert.equal(again.id, good.id);                                           // still there after a reload
  me.now = () => now() + 200 * 86400; assert.equal(me.state, 'expired');
  await me.forget(); assert.equal((await new Me({ keep: me.keep, rules: R }).load()).state, 'none');
  for (const bad of [null, {}, { ...q, v: 2 }, { ...q, days: 0 }, { ...q, days: 366 }, { ...q, ask: 'store.auth.login' }, { ...q, dev: '<b>' }]) assert.equal(S.readRequest(bad), null);
});

test('what the wallet signs: its own identity only, and a fresh address that comes back from any backup', async () => {
  const key = await W.generateKey(), me = await new Me({ keep: new MemoryKeep(), rules: R }).load(), q = await me.begin();
  const fresh = await S.socialKey(key), same = await S.socialKey(await W.keyFromWIF(await W.wifEncode(key.priv, true)));
  assert.equal(fresh.address, same.address); assert.notEqual(fresh.address, key.address);
  assert.equal((await S.socialKey(await W.keyFromWIF(await W.wifEncode(new Uint8Array(32).fill(7), true)))).address, 'DGyFSNwPoir6gWPHnAToQybYkYL45pPBAf');      // OG Wallet must give this too
  await me.accept(await wallet(fresh, q));
  assert.equal(me.id, await S.identity(fresh.address));
  assert.equal(me.request().id, me.id);                                      // a renewal names the identity
  await assert.rejects(wallet(key, me.request()), /doesn’t control/);
  const off = await S.signDevice(fresh, S.readRequest({ v: 1, ask: 'social.device.revoke', dev: me.dev, last: null, id: me.id }));
  assert.equal((await R.checkValue(off)).type, 'record');
  assert.equal(S.readRequest({ v: 1, ask: 'social.device.revoke', dev: me.dev, last: null }), null);
  assert.ok(S.isSocial(R.recordText(off))); assert.ok(S.isSocial('DOGE-ACTION:v1\n{"action":"\\u0073ocial.device.add"}')); assert.ok(!S.isSocial('DOGE-ACTION:v1\n{"action":"store.auth.login"}'));
});

test('a post is sent when two relays have it, and waits safely until then', async (t) => {
  const all = await relays(t), p = pool(t, all), { me } = await newMe();
  const counts = []; const { id } = await me.event('post', { text: 'hello' });
  const [r] = await p.flush(me, (i, n) => counts.push([i, n]));
  assert.deepEqual([r.id, r.sent, r.have], [id, true, 3]); assert.deepEqual(counts.map((c) => c[1]), [1, 2, 3]);
  assert.equal((await me.outbox()).length, 0);
  for (const r of all.slice(1)) { r.off = true; await r.stop(); }
  await until(() => p.online === 1);
  await me.event('post', { text: 'one relay' });
  const [s] = await p.flush(me);
  assert.deepEqual([s.sent, s.have], [false, 1]);
  assert.equal((await me.outbox()).length, 1);                               // kept for another try
  const again = new Relay({ dir: ':memory:', limits: EASY, url: all[1].url }); await again.listen(all[1].port); t.after(() => again.stop());
  await until(async () => (await p.flush(me)).every((x) => x.sent) && !(await me.outbox()).length);
  const got = await p.get({ kinds: ['post'], authors: [me.id] });
  assert.deepEqual(got.items.map((e) => e.item.body.text), ['one relay', 'hello']);
  // the chain is whole: every event names the one before, also when several are made at once
  const many = await Promise.all([1, 2, 3, 4].map((i) => me.event('post', { text: String(i) })));
  const heads = many.map((m) => m.item.head).sort((a, b) => a.seq - b.seq);
  assert.ok(heads.every((h, i) => !i || h.seq === heads[i - 1].seq + 1)); assert.equal(new Set(heads.map((h) => h.prev)).size, 4);
});

test('a lying relay can hide things but can’t invent them', async (t) => {
  const all = await relays(t), p = pool(t, all), { me } = await newMe(), eve = await Person.make();
  await me.event('post', { text: 'true words' }); await p.flush(me);
  const liar = all[0], real = liar.find.bind(liar), fake = await eve.phone.event(me.id, 'post', { text: 'as if from me' });
  liar.find = (...a) => [...real(...a).map((e) => ({ ...e, body: e.body?.replace('true', 'false') ?? null })), { head: canon(fake.head), sig: fake.sig, body: canon(fake.body) }];
  const { items } = await p.get({ kinds: ['post'] });
  assert.deepEqual(items.map((e) => e.item.body.text), ['true words']);
  assert.equal(items[0].from.length, 2);
  liar.find = () => [];
  assert.equal((await p.get({ kinds: ['post'] })).items.length, 1);
  // live posts are checked the same way
  const heard = [], stop = p.listen({ kinds: ['post'] }, (e) => heard.push(e));
  await new Promise((ok) => setTimeout(ok, 50));
  liar.tell(fake); await me.event('post', { text: 'live' }); await p.flush(me);
  await until(() => heard.length); await new Promise((ok) => setTimeout(ok, 50));
  assert.deepEqual(heard.map((e) => e.item.body.text), ['live']); stop();
});

test('a removed device is seen as removed, and only its genuine posts are shown', async (t) => {
  const all = await relays(t), p = pool(t, all), owner = await Person.make(), stolen = await Device.make();
  for (const x of [owner.approval, await owner.approve(stolen)]) await p.put(x);
  const mine = await stolen.event(owner.id, 'post', { text: 'mine' }), theirs = await stolen.event(owner.id, 'post', { text: 'thief' });
  for (const e of [mine, theirs]) await p.put(e);
  assert.equal(await p.standing(owner.id, stolen.dev), 'approved');
  const off = await owner.revoke(stolen, await eid(mine));
  // one relay never passes the removal on
  const quiet = all[0], put = quiet.put.bind(quiet); quiet.put = async (x) => (x.action === 'social.device.revoke' ? 'ok' : put(x));
  await p.put(off);
  assert.equal(await p.standing(owner.id, stolen.dev), 'removed');
  assert.equal(await p.standing(owner.id, owner.phone.dev), 'approved');
  assert.equal(await p.standing(owner.id, (await Device.make()).dev), 'unknown');
  assert.deepEqual((await p.get({ authors: [owner.id], kinds: ['post'] })).items.map((e) => e.item.body.text), ['mine']);
});

test('signing in to relays, and no relay can use it at another', async (t) => {
  const all = await relays(t, 2), p = pool(t, all), { me } = await newMe();
  assert.equal(await p.lines[0].signIn(me), 'device');                       // it doesn't know this device yet
  await p.put(me.approval);
  for (const l of p.lines) assert.equal(await l.signIn(me), 'ok');
  assert.ok((await p.lines[0].ask('box', { salt: '' })).box);
  const claim = await me.relayAuth(all[0].url, 'x');
  await p.lines[1].open(); p.lines[1].signed = false;
  assert.equal((await p.lines[1].ask('auth', claim)).no, 'signature');
});

test('a profile: written, read on another device, and the newest one wins', async (t) => {
  const all = await relays(t), p = pool(t, all), { key, me } = await newMe(), jpeg = b64u(Buffer.concat([Buffer.from([0xff, 0xd8, 0xff]), randomBytes(200)]));
  assert.equal((await Profile.latest(p, me.id)).item, null);
  const first = await Profile.write({ name: ' Much\u202e  Doge ', about: 'wow', link: 'dogecoin.store/shop', tips: key.address, pic: jpeg }, null, W);
  await me.event('profile', { ...first.body, later: 'kept' }); await p.flush(me);
  const got = await Profile.latest(p, me.id), v = await Profile.read(got.item.item.body, W);
  assert.deepEqual({ ...v, pic: !!v.pic }, { name: 'Much Doge', about: 'wow', link: 'https://dogecoin.store/shop', tips: key.address, pic: true });
  // the same second, from another device whose clock is behind
  const two = await new Me({ keep: new MemoryKeep(), rules: R, now: () => now() - 60 }).load(); await two.begin(); two.now = now; await two.accept(await wallet(key, two.request())); two.now = () => now() - 60;
  const next = await Profile.write({ name: 'Newer' }, got.item.item.body, W);
  assert.equal(next.body.later, 'kept'); assert.equal(next.body.about, undefined); assert.equal(next.body.pic, jpeg); assert.equal(next.body.r, undefined);
  await two.event('profile', next.body, { after: got.item.item.head.ts }); await p.flush(two);
  assert.equal((await Profile.latest(p, me.id)).item.item.body.name, 'Newer');
});

test('a profile can’t carry a trick, a bad address or a private key', async () => {
  for (const bad of ['javascript:alert(1)', 'http://a.example', 'https://u:p@a.example', 'data:text/html,x', 'nodots', 'a b.example', `https://a.example/${'x'.repeat(300)}`]) assert.equal(Profile.webLink(bad), null, bad);
  assert.equal(Profile.webLink('a.example:8443/x'), 'https://a.example:8443/x');
  for (const bad of [b64u(Buffer.from('<svg onload=alert(1)>'.repeat(9))), 'x"onerror="', b64u(Buffer.concat([Buffer.from([0xff, 0xd8, 0xff]), randomBytes(13000)])), 7, null]) assert.equal(Profile.picture(bad), null);
  assert.deepEqual(await Profile.read({ name: { a: 1 }, about: 5, link: [], tips: 'D123', pic: {} }, W), { name: '', about: '', link: null, pic: null, tips: null });
  assert.equal([...(await Profile.read({ name: '🐕'.repeat(900) }, W)).name].length, 40);
  assert.equal((await Profile.write({ tips: 'DGyFSNwPoir6gWPHnAToQybYkYL45pPBAg' }, null, W)).field, 'tips');
  assert.equal((await Profile.write({ link: 'http://a.example' }, null, W)).field, 'link');
  const { key, me } = await newMe(); me.secret = (s) => hasSecret(s, W);
  await assert.rejects(me.event('profile', { about: `mine is ${await W.wifEncode(key.priv, true)}` }), /private key/);
  assert.equal((await me.outbox()).length, 0);
});

test('an identity that moved: believed when two relays read it on Dogecoin, and never on one relay’s word', async (t) => {
  const d = await Dogecoin.start(t), all = []; let chained = 0;
  for (let i = 0; i < 3; i++) { const r = new Relay({ dir: ':memory:', limits: EASY, dawg: d.url }); r.port = await r.listen(0); r.url = `ws://127.0.0.1:${r.port}/dsocial`; await r.chain.turn; clearTimeout(r.chain.timer); all.push(r); t.after(() => r.stop()); }
  const p = pool(t, all), who = await Person.make(), next = await W.generateKey(), lost = await Device.make();
  const reach = async (n) => { for (chained = 0; chained < n; chained++) await all[chained].chain.read(); await p.records([who.id], true); return p.control(who.id); };
  const mine = await who.post('mine'), other = await lost.event(who.id, 'post', { text: 'left behind' });
  for (const x of [who.approval, await who.approve(lost), mine, other]) await p.put(x);
  assert.deepEqual([(await reach(0)).controller, (await p.control(who.id)).sure], [who.wallet.address, true]);
  d.add(await who.onChain('social.id.rotate', { to: next.address, keep: [{ dev: who.phone.dev, last: await eid(mine) }] }));
  assert.equal((await reach(1)).controller, who.wallet.address);               // one relay can't move anybody
  const c = await reach(2); assert.deepEqual([c.controller, c.moved, c.sure], [next.address, true, true]);
  assert.deepEqual((await p.get({ kinds: ['post'] })).items.map((e) => e.item.body.text), ['mine']);
  assert.equal(await p.standing(who.id, who.phone.dev), 'moved');
  await reach(3); const old = who.wallet; who.wallet = next; await p.put(await who.approve(who.phone));
  assert.equal(await p.standing(who.id, who.phone.dev), 'approved');
  await p.put(await who.post('from the new wallet')); assert.equal((await p.get({ kinds: ['post'] })).items.length, 2);
  // this browser, when the wallet answers
  const me = await new Me({ keep: new MemoryKeep(), rules: R }).load(); await me.begin();
  const d2 = { dev: me.device.dev, msg: me.device.msg };
  const fromNew = await who.approve(d2); who.wallet = old; const fromOld = await who.approve(d2);
  await assert.rejects(me.accept(fromNew), /wrong wallet/); await assert.rejects(me.accept(fromOld, next.address), /moved to another wallet/);
  await me.accept(fromNew, next.address); assert.equal(me.id, who.id);
});

test('a thief moves an identity, and two of three helpers bring it back from the beginning', async (t) => {
  const d = await Dogecoin.start(t, FIRST_RECORD), all = [];
  for (let i = 0; i < 3; i++) { const r = new Relay({ dir: ':memory:', limits: EASY, dawg: d.url }); r.port = await r.listen(0); r.url = `ws://127.0.0.1:${r.port}/dsocial`; await r.chain.turn; clearTimeout(r.chain.timer); all.push(r); t.after(() => r.stop()); }
  const p = pool(t, all), who = await Person.make(), id = who.id, key = who.wallet, fresh = await W.generateKey(), bad = await W.generateKey(), helpers = await Promise.all([1, 2, 3].map(() => W.generateKey())), lost = await Device.make();
  const read = async () => { for (const r of all) await r.chain.read(); }, now_ = async () => { await p.records([id], true); return p.control(id); };
  const ask = (q, ...keys) => S.answer(keys, S.readRequest({ v: 1, id, ...q }));
  const mine = await who.post('mine'); for (const x of [who.approval, mine]) await p.put(x);

  // choosing helpers, as the app asks and the wallet signs
  const c0 = await now_(); assert.deepEqual([c0.tip, c0.seq, c0.recovery, c0.sure], [null, 0, null, true]);
  const list = (await ask({ ask: 'social.id.recovery', by: key.address, seq: 1, prev: null, addresses: helpers.map((h) => h.address).sort(), need: 2 }, key)); assert.ok(list.writes);
  assert.equal(await p.fate(id, list.record), 'wait');
  d.add(list.record); assert.equal(await p.fate(id, list.record), 'wait'); await read(); assert.equal(await p.fate(id, list.record), 'counts');

  // the thief has the wallet: approves a device, moves the identity and leaves the owner's posts behind
  const { record: taken } = await ask({ ask: 'social.device.add', dev: lost.dev, msg: lost.msg, days: 30 }, key); await p.put(taken); await p.put(await lost.event(id, 'post', { text: 'send me Dogecoin' }));
  const claimOf = async (k) => (await S.answer([k, k], S.readRequest({ v: 1, ask: 'social.wallet.claim', id }))).record, c1 = await now_();
  const move = { ask: 'social.id.rotate', by: key.address, seq: 2, prev: c1.tip, keep: [] };
  await assert.rejects(ask({ ...move, claim: { ...await claimOf(bad), to: fresh.address } }, key), /new wallet’s signature/);
  await assert.rejects(ask({ ...move, claim: await claimOf(bad) }, fresh), /doesn’t control/);
  const gone = (await ask({ ...move, claim: await claimOf(bad) }, key)).record; d.add(gone); await read();
  const c2 = await now_(); assert.equal(c2.controller, bad.address); assert.equal((await p.get({ kinds: ['post'] })).items.length, 0);

  // the owner: every device since the beginning is listed, also the thief's
  const from = await startOf(R, c2.counted, c2.first); assert.deepEqual(from, { prev: null, seq: 1, wallets: [key.address, bad.address] });
  const { list: devs, answered } = await p.devices(id, from.wallets); assert.equal(answered, 3);
  assert.deepEqual(devs.map((x) => x.dev).sort(), [who.phone.dev, lost.dev].sort());
  const own = devs.find((x) => x.dev === who.phone.dev); assert.equal(own.last, await eid(mine));
  const q = { id, prev: from.prev, seq: from.seq, to: (await claimOf(fresh)).to, keep: [{ dev: own.dev, last: own.last }], ts: now() }, base = { v: 1, action: 'social.id.recover', ...q };

  // the code belongs to exactly this request
  const code = await spoken(R, base); assert.match(code, /^\d{12}$/); assert.equal(await spoken(R, { ...base, sigs: [] }), code); assert.notEqual(await spoken(R, { ...base, to: bad.address }), code);
  const signs = await Promise.all(helpers.slice(0, 2).map((h) => ask({ ask: 'social.id.recover', ...q, helpers: c2.recovery.addresses }, h)));
  await assert.rejects(ask({ ask: 'social.id.recover', ...q, helpers: c2.recovery.addresses }, bad), /isn’t one of the helpers/);
  const sigs = signs.map((s) => s.record).sort((a, b) => (a.by < b.by ? -1 : 1)), rec = { ...base, sigs };
  assert.equal(await p.fate(id, { ...rec, sigs: sigs.slice(0, 1) }), 'lost');              // one isn't enough
  d.add(await (async () => { const r = { v: 1, id, ts: now(), action: 'social.id.recovery', seq: 3, prev: c2.tip, by: bad.address, addresses: [], need: 0 }; return { ...r, sig: await W.signMessage(bad, R.recordText(r)) }; })()); await read();
  assert.equal(await p.fate(id, rec), 'wait');                                              // the thief clearing the list changes nothing for a week
  const w = await ask({ ask: 'social.id.write', rec }, fresh); assert.ok(w.writes); assert.deepEqual(w.record, rec);
  d.add(w.record); await read(); assert.equal(await p.fate(id, rec), 'counts');
  const c3 = await now_(); assert.deepEqual([c3.controller, c3.pending, c3.recovery.need], [fresh.address, null, 2]);
  assert.deepEqual((await p.get({ kinds: ['post'] })).items.map((e) => e.item.body.text), ['mine']);
  assert.equal(await p.fate(id, (await ask({ ...move, seq: 3, prev: c2.tip, claim: await claimOf(fresh) }, key)).record), 'lost');      // the old wallet can write, but nothing counts

  // this browser is approved by the wallet it moved to
  const me = await new Me({ keep: new MemoryKeep(), rules: R }).load(); await me.begin();
  const a = (await S.answer([await W.generateKey(), fresh], S.readRequest(me.request({ id, by: fresh.address })))).record; await me.accept(a, fresh.address);
  await p.put(a); assert.equal(await p.standing(id, me.dev), 'approved');
});

test('what a wallet is asked about an identity is read strictly, and written small', async () => {
  const a = (await Promise.all([1, 2].map(async () => (await W.generateKey()).address))).sort(), by = (await W.generateKey()).address, id = await S.identity(by), q = { v: 1, ask: 'social.id.recovery', id, by, seq: 1, prev: null, addresses: a, need: 1 };
  assert.ok(S.readRequest(q));
  for (const x of [{ by: undefined }, { seq: 2 }, { prev: 'a'.repeat(64) }, { addresses: [...a].reverse() }, { addresses: [a[0], a[0]] }, { addresses: [] }, { need: 0 }, { need: 3 }, { addresses: ['<b>', a[0]] }, { id: undefined }]) assert.equal(S.readRequest({ ...q, ...x }), null, JSON.stringify(x));
  const w = S.words(S.readRequest(q)); assert.match(w.warn, /alone,/); assert.match(JSON.stringify(w.rows), /Dogecoin network/);
  const key = await W.generateKey(), utxos = [{ txid: 'cd'.repeat(32), vout: 1, koinu: '300000000', confirmations: 9, inscriptions: false, dunes: false }];
  const full = { v: 1, action: 'social.id.recover', id, ts: now(), seq: 1, prev: null, to: by, keep: await Promise.all(Array.from({ length: 16 }, async () => ({ dev: (await Device.make()).dev, last: 'a'.repeat(64) }))), sigs: await Promise.all(Array.from({ length: 15 }, async () => { const k = await W.generateKey(); return { by: k.address, sig: await W.signMessage(k, 'x') }; })) };
  full.keep.sort((x, y) => (x.dev < y.dev ? -1 : 1)); full.sigs.sort((x, y) => (x.by < y.by ? -1 : 1));
  const big = S.readRequest({ v: 1, ask: 'social.id.write', id, rec: full }), built = await S.inscribe(key, utxos, key.address, big.rec); assert.ok(built.hexes.length < 10, built.hexes.length);
  assert.equal(built.fee, S.cost(big).fee);
  for (const m of ['DSOCIAL-MOVE:v1\n{}', 'DOGE-ACTION:v1\n{"action":"social.id.rotate"}']) assert.ok(S.isSocial(m));
});
