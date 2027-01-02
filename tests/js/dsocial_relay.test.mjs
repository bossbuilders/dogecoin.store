// The ÐSocial relay: what it lets in, who may read what, and what happens when relays are switched off.
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync, readFileSync, readdirSync, statSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import net from 'node:net';
import { randomBytes } from 'node:crypto';
import { spawn, execFileSync } from 'node:child_process';
import * as W from '../../store/static/wallet/core.js';
import { Relay, makeKey, boxOf, PIECE } from '../../dsocial/relay/relay.mjs';
import { Peer } from '../../dsocial/relay/peer.mjs';
import { cidOf } from '../../dsocial/relay/store.mjs';
import { Person, Device, App, Dogecoin, drop, eid, now, until } from '../../dsocial/relay/testing/people.mjs';

const EASY = { burst: 1e6, perSecond: 1e6 }, URL_A = 'wss://a.example/dsocial';
const temp = (t) => { const d = mkdtempSync(join(tmpdir(), 'relay-')); t.after(() => rmSync(d, { recursive: true, force: true })); return d; };
async function start(t, o = {}) {
  const logs = [], relay = new Relay({ dir: ':memory:', url: URL_A, log: (m) => logs.push(m), ...o, limits: { ...EASY, ...o.limits } });
  relay.port = await relay.listen(o.port || 0); relay.logs = logs;
  let up = true; const stop = relay.stop.bind(relay);
  relay.stop = async () => { if (up) { up = false; await stop(); } };
  t.after(() => relay.stop());
  return relay;
}
const join1 = async (app, p) => { assert.equal(await app.put(p.approval), 'ok'); return p; };
const texts = (items) => items.map((e) => e.body.text).sort();

test('posts go in signed, come out the same, and reach people who are listening', async (t) => {
  const r = await start(t), a = await App.open(r.port), b = await App.open(r.port), p = await Person.make();
  const post = await p.post('much hello');
  assert.equal(await a.put(post), 'device');                                  // nobody has approved this phone yet
  await join1(a, p);
  const heard = []; b.onpush = (m) => heard.push(m);
  await b.ask('sub', { kinds: ['post'], authors: [p.id] });
  assert.equal(await a.put(post), 'ok');
  assert.equal(await b.put(post), 'have');
  assert.equal(JSON.stringify((await b.posts())[0]), JSON.stringify(JSON.parse(JSON.stringify({ body: { r: post.body.r, text: 'much hello' }, head: Object.fromEntries(Object.entries(post.head).sort()), sig: post.sig }))));
  await until(() => heard.length === 1);
  assert.equal(heard[0].item.body.text, 'much hello');
  // comments by what they answer, communities by place, and the newest profile only
  const re = await p.phone.event(p.id, 'comment', { re: await eid(post), text: 'wow' }), at = await p.phone.event(p.id, 'post', { place: 'ds1x', text: 'here' });
  const [old, fresh] = [await p.phone.event(p.id, 'profile', { name: 'old' }, now() - 5), await p.phone.event(p.id, 'profile', { name: 'new' })];
  for (const e of [re, at, fresh, old]) assert.equal(await a.put(e), 'ok');
  assert.deepEqual(texts((await a.ask('get', { re: [await eid(post)] })).items), ['wow']);
  assert.deepEqual(texts((await a.ask('get', { place: 'ds1x' })).items), ['here']);
  assert.deepEqual((await a.ask('get', { authors: [p.id], kinds: ['profile'], current: true })).items.map((e) => e.body.name), ['new']);
  // pages
  const one = (await a.ask('get', { limit: 1 })).items[0], rest = (await a.ask('get', { before: { ts: one.head.ts, id: await eid(one) } })).items;
  assert.equal(rest.length, 4);
  a.close(); b.close();
});

test('forged, changed and secret-carrying items are refused', async (t) => {
  const r = await start(t), a = await App.open(r.port), [p, thief] = [await Person.make(), await Person.make()];
  await join1(a, p); await join1(a, thief);
  const post = await p.post('mine');
  assert.equal(await a.put({ ...post, body: { ...post.body, text: 'changed' } }), 'body');
  assert.equal(await a.put({ ...post, head: { ...post.head, ts: post.head.ts - 1 } }), 'signature');
  assert.equal(await a.put(await thief.phone.event(p.id, 'post', { text: 'as you' })), 'device');      // the thief's device, your identity
  assert.equal(await a.put(await thief.record({ action: 'social.device.add', id: p.id, dev: thief.phone.dev, msg: thief.phone.msg, exp: now() + 999 })), 'chain');
  assert.equal(await a.put(await thief.record({ action: 'social.device.revoke', id: p.id, dev: p.phone.dev, last: null })), 'chain');
  assert.equal(await a.put(await p.post('later', now() + 3600)), 'time');
  assert.equal(await a.put(await p.record({ action: 'social.name.bind', name: 'much.doge' })), 'chain');
  const wif = await W.wifEncode(randomBytes(32), true), wif2 = await W.wifEncode(randomBytes(32), false);
  for (const s of [wif, `my key is ${wif2}!`]) assert.equal(await a.put(await p.phone.event(p.id, 'post', { text: s })), 'secret');
  assert.equal(await a.put(await p.phone.event(p.id, 'post', { text: `tips: ${p.wallet.address}` })), 'ok');
  assert.equal(await a.put(await p.phone.event(p.id, 'report', { text: 'x' })), 'report');
  a.close();
});

test('a removed device: only what led up to its last genuine post stays', async (t) => {
  const r = await start(t), a = await App.open(r.port), p = await Person.make();
  await join1(a, p);
  const stolen = await Device.make();
  assert.equal(await a.put(await p.approve(stolen)), 'ok');
  const [one, two, three] = [await stolen.event(p.id, 'post', { text: 'one' }), await stolen.event(p.id, 'post', { text: 'two' }), await stolen.event(p.id, 'post', { text: 'thief' })];
  for (const e of [one, three]) assert.equal(await a.put(e), 'ok');
  assert.equal(await a.auth(p, stolen), 'ok');
  assert.ok((await a.ask('box', { salt: 'x' })).box);
  assert.equal(await a.put(await p.revoke(stolen, await eid(two))), 'ok');
  assert.deepEqual(texts(await a.posts()), []);                                // "two" hasn't arrived, so nothing can be shown to lead up to it
  assert.equal(await a.put(two), 'ok');
  assert.deepEqual(texts(await a.posts()), ['one', 'two']);
  assert.equal(await a.put(three), 'removed');
  assert.equal(await a.put(await stolen.event(p.id, 'post', { text: 'back-dated' }, now() - 60)), 'removed');
  assert.equal((await a.ask('take')).no, 'auth');                              // and it is signed out at once
  assert.equal(await a.auth(p, stolen), 'removed');
  a.close();
});

test('deleting takes the words away for good, whichever comes first', async (t) => {
  const r = await start(t), a = await App.open(r.port), [p, other] = [await Person.make(), await Person.make()];
  await join1(a, p); await join1(a, other);
  const [x, y] = [await p.post('regret'), await p.post('regret too')];
  await a.put(x);
  await a.put(await other.phone.event(other.id, 'delete', { re: await eid(x) }));
  assert.deepEqual(texts(await a.posts()), ['regret']);                        // only your own
  for (const e of [x, y]) assert.equal(await a.put(await p.phone.event(p.id, 'delete', { re: await eid(e) })), 'ok');
  assert.equal(await a.put(y), 'ok');
  assert.equal(await a.put(x), 'have');
  assert.deepEqual(await a.posts(), []);
  const heads = await a.posts({ heads: true });
  assert.equal(heads.length, 2); assert.ok(heads.every((e) => !('body' in e)));
  // stories end after a day
  const s = await p.phone.event(p.id, 'story', { text: 'today' });
  await a.put(s);
  r.clock = () => now() + 86401; r.tidy();
  assert.equal((await a.ask('get', { kinds: ['story'] })).items.length, 0);
  a.close();
});

test('mailboxes: only the device that owns one can look inside', async (t) => {
  const r = await start(t), [alice, bob, eve] = await Promise.all([1, 2, 3].map(() => App.open(r.port)));
  const [p, q] = [await Person.make(), await Person.make()];
  await join1(alice, p); await join1(eve, q);
  const d = await drop(p.phone, 'pass', 'sealed');
  assert.equal(await bob.put(d), 'box');                                       // not opened yet
  for (const t of ['take', 'box', 'done', 'file', 'unfile', 'report']) assert.equal((await alice.ask(t)).no, 'auth');
  assert.equal(await alice.auth(p), 'ok');
  assert.equal((await alice.ask('box', { salt: 'pass' })).box, d.to);
  assert.equal(await bob.put(d), 'ok'); assert.equal(await bob.put(d), 'have');
  // someone else, signed in as themselves, knowing the mailbox and even its secret word
  assert.equal(await eve.auth(q), 'ok');
  assert.notEqual((await eve.ask('box', { salt: 'pass' })).box, d.to);
  assert.deepEqual((await eve.ask('take')).items, []);
  const got = (await alice.ask('take', { live: true })).items;
  assert.equal(Buffer.from(got[0].item.ct, 'base64url').toString(), 'sealed');
  await eve.ask('done', { ids: [got[0].id] });                                 // can't empty it either
  assert.equal((await alice.ask('take')).items.length, 1);
  await alice.ask('done', { ids: [got[0].id] });
  assert.equal((await alice.ask('take')).items.length, 0);
  assert.equal(await bob.put(d), 'have');                                      // and nobody can deliver it a second time
  const heard = []; alice.onpush = (m) => heard.push(m); eve.onpush = (m) => assert.fail('eve heard it');
  await eve.ask('take', { live: true });
  await bob.put(await drop(p.phone, 'pass', 'live'));
  await until(() => heard.length === 1);
  // mail is never in what relays and strangers can ask for
  for (const [q, f] of [['get', {}], ['since', { after: 0 }], ['peers', {}]]) assert.ok(!JSON.stringify(await bob.ask(q, f)).includes(d.to));
  // it ends by itself
  r.clock = () => now() + 7200; r.tidy();
  assert.equal(r.store.one('SELECT count(*) n FROM drops').n, 0);
  for (const x of [alice, bob, eve]) x.close();
});

test('signing in needs this relay, this moment, this connection and an approved device', async (t) => {
  const r = await start(t), a = await App.open(r.port), b = await App.open(r.port), p = await Person.make();
  await join1(a, p);
  assert.equal(await a.auth(p, p.phone, { relay: 'wss://evil.example/dsocial' }), 'signature');        // passed on by another relay
  assert.equal(await a.auth(p, p.phone, { nonce: b.hello.nonce }), 'signature');
  assert.equal(await a.auth(p, p.phone, { ts: now() - 700 }), 'time');
  assert.equal(await a.auth(p, await Device.make()), 'device');
  assert.equal(await a.auth(await Person.make(), p.phone), 'device');
  const later = await Device.make(); await a.put(await p.approve(later, { ts: now() - 5 * 86400, days: 1 }));
  assert.equal(await a.auth(p, later), 'expired');
  const spent = a.hello.nonce;
  assert.equal(await a.auth(p), 'ok');
  assert.equal(await a.auth(p, p.phone, { nonce: spent }), 'signature');
  a.close(); b.close();
});

test('files: a one-time ticket to upload, checked bytes, and nothing that runs as a page', async (t) => {
  const r = await start(t, { limits: { filesPerDay: 2 * PIECE } }), a = await App.open(r.port), p = await Person.make(), web = `http://127.0.0.1:${r.port}`;
  await join1(a, p); await a.auth(p);
  const bytes = randomBytes(5000), cid = cidOf(bytes), put = (c, ticket, body) => fetch(`${web}/f/${c}`, { method: 'PUT', body, headers: ticket ? { Authorization: `Bearer ${ticket}` } : {} }).then((x) => x.status);
  const ask = async (b, keep = 'post') => (await a.ask('file', { cid: cidOf(b), size: b.length, keep }));
  assert.equal(await put(cid, null, bytes), 403);
  let { ticket } = await ask(bytes);
  assert.equal(await put(cidOf(Buffer.from('x')), ticket, 'x'), 403);          // for another file
  assert.equal(await put(cid, ticket, randomBytes(5000)), 422);                // other bytes
  assert.equal(await put(cid, ticket, bytes), 403);                            // used up
  ({ ticket } = await ask(bytes));
  assert.equal(await put(cid, ticket, bytes), 201);
  const got = await fetch(`${web}/f/${cid}`);
  assert.deepEqual(Buffer.from(await got.arrayBuffer()), bytes);
  assert.equal(got.headers.get('content-type'), 'application/octet-stream');
  assert.match(got.headers.get('content-security-policy'), /sandbox/);
  assert.equal((await a.ask('file', { cid, size: PIECE + 1, keep: 'post' })).no, 'shape');
  const big = randomBytes(PIECE); assert.equal((await ask(big)).r, 'ok'); assert.equal((await ask(randomBytes(PIECE))).no, 'limit');
  for (const bad of ['/f/../relay.key', '/f/%2e%2e%2frelay.key', `/f/${'a'.repeat(59)}`, '/relay.sqlite', '/']) assert.equal((await fetch(web + bad)).status, 404);
  const other = await Person.make(), b = await App.open(r.port);
  await join1(b, other); await b.auth(other); await b.ask('unfile', { cid });
  assert.equal((await fetch(`${web}/f/${cid}`)).status, 200);                  // not theirs to remove
  await a.ask('unfile', { cid });
  assert.equal((await fetch(`${web}/f/${cid}`)).status, 404);
  const small = Buffer.from('in a message'), m = await ask(small, 'message');
  assert.equal(await put(cidOf(small), m.ticket, small), 201);
  r.clock = () => now() + 31 * 86400; r.tidy();
  assert.equal((await fetch(`${web}/f/${cidOf(small)}`)).status, 404);
  r.limits.traffic = 0; r.clock = now;
  a.close(); b.close();
});

test('limits: speed, one identity, one mailbox, connections, space, broken frames', async (t) => {
  const r = await start(t, { limits: { burst: 20, perSecond: 0.001, perIp: 2 } }), a = await App.open(r.port), b = await App.open(r.port);
  await assert.rejects(App.open(r.port));
  const seen = new Set(); for (let i = 0; i < 30; i++) seen.add((await a.ask('peers')).no);
  assert.ok(seen.has('slow')); a.close(); b.close();

  const s = await start(t, { limits: { perDay: 2, perBox: 1, boxes: 1 } }), c = await App.open(s.port), p = await Person.make();
  await join1(c, p); await c.auth(p); await c.ask('box', { salt: '' });
  assert.equal((await c.ask('box', { salt: 'two' })).no, 'limit');
  assert.equal(await c.put(await drop(p.phone, '', 'a')), 'ok'); assert.equal(await c.put(await drop(p.phone, '', 'b')), 'limit');
  const first = await p.post('1'); await c.put(first); await c.put(await p.post('2'));
  assert.equal(await c.put(await p.post('3')), 'limit');
  assert.equal(await c.put(await p.phone.event(p.id, 'delete', { re: await eid(first) })), 'ok');      // deleting always works
  s.limits.storage = 1; s.usedAt = 0;
  const q = await Person.make();
  assert.equal(await c.put(q.approval), 'full');
  assert.equal(await c.put(await p.revoke(p.phone, null)), 'ok');                                      // and so does shutting out a device
  for (const bad of ['{', '[]', '{"t":"get"}', '{"t":"get","q":1,"q":2}', 'x'.repeat(70000)]) {
    const x = await App.open(s.port); x.ws.send(bad); await x.closed;
  }
  assert.equal((await c.ask('constructor')).no, 'frame');
  for (const [k, f] of [['get', { authors: ["' OR 1=1"] }], ['get', { limit: 0 }], ['get', { re: {} }], ['since', { after: -1 }], ['ids', { day: 1, after: 'x' }], ['records', { ids: [] }]]) assert.equal((await c.ask(k, f)).no, 'shape');
  assert.equal(await c.put(null), 'shape'); assert.equal((await c.ask('put')).no !== undefined, true);
  c.close();
});

test('WebSocket messages in parts work, unmasked ones do not', async (t) => {
  const r = await start(t);
  const raw = (frames) => new Promise((ok) => {
    const s = net.connect(r.port, '127.0.0.1'); let got = Buffer.alloc(0), sent = false;
    s.write('GET /dsocial HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n');
    s.on('data', (d) => { got = Buffer.concat([got, d]); if (!sent && got.includes('hello')) { sent = true; frames.forEach((f) => s.write(f)); setTimeout(() => s.destroy(), 300); } });
    s.on('close', () => ok(got.toString('latin1'))); s.on('error', () => {});
  });
  const f = (b0, text) => Buffer.concat([Buffer.from([b0, 0x80 | text.length, 0, 0, 0, 0]), Buffer.from(text)]);
  const parts = await raw([f(0x01, '{"t":"pe'), f(0x89, 'hi'), f(0x80, 'ers","q":7}')]);
  assert.match(parts, /s3pPLMBiTxaQ9kYGzzhZRbK\+xOo=/); assert.match(parts, /"q":7/);
  assert.doesNotMatch(await raw([Buffer.from([0x81, 0x02, 0x7b, 0x7d])]), /"q"/);
});

test('reports stay with the operator, who can block on this relay', async (t) => {
  const dir = temp(t), r = await start(t, { dir }), a = await App.open(r.port), [p, q] = [await Person.make(), await Person.make()];
  await join1(a, p); await join1(a, q);
  const post = await q.post('spam spam'); await a.put(post); await a.auth(p);
  assert.equal((await a.ask('report', { about: await eid(post), reason: 'spam', note: 'look\u001b[2J' })).r, 'ok');
  for (const [k, f] of [['get', {}], ['since', { after: 0 }]]) assert.ok(!JSON.stringify(await a.ask(k, f)).includes('look'));
  const cli = (...x) => execFileSync(process.execPath, ['dsocial/relay/main.mjs', ...x, '--data', dir], { encoding: 'utf8', stdio: 'pipe' });
  const list = cli('reports'); assert.match(list, /spam/); assert.ok(!list.includes('\u001b'));
  cli('block', q.id);
  assert.deepEqual(await a.posts(), []);
  assert.equal(await a.put(await q.post('again')), 'blocked');
  cli('unblock', q.id);
  assert.equal(await a.put(await q.post('better')), 'ok');
  assert.equal(JSON.parse(cli('status')).reports, 1);
  a.close();
});

// ---------- several relays ----------
async function three(t, opts = {}) {
  const dirs = [temp(t), temp(t), temp(t)], relays = [], peers = [], ports = [];
  for (let i = 0; i < 3; i++) { relays[i] = await start(t, { dir: dirs[i], url: `wss://r${i}.example/dsocial` }); ports[i] = relays[i].port; }
  const follow = (i) => { peers[i] = ports.filter((_, j) => j !== i).map((p) => new Peer(relays[i], `ws://127.0.0.1:${p}/dsocial`, { retry: 0.05, ...opts }).start()); };
  for (let i = 0; i < 3; i++) follow(i);
  const off = async (i) => { await Promise.all(peers[i].map((p) => p.stop())); await relays[i].stop(); };
  t.after(() => Promise.all(peers.flat().map((p) => p.stop())));
  return { dirs, relays, ports, peers, off, on: async (i, o = {}) => { relays[i] = await start(t, { dir: dirs[i], url: `wss://r${i}.example/dsocial`, port: ports[i], ...o }); follow(i); } };
}
const shows = (relay, want) => until(async () => { const a = await App.open(relay.port), got = texts(await a.posts({ limit: 200 })); a.close(); return JSON.stringify(got) === JSON.stringify([...want].sort()); });

test('switch-off: any one of three relays can stop, and catches up when it returns', async (t) => {
  const n = await three(t), p = await Person.make(), friend = await Person.make(), want = [];
  const send = async (i, text) => { const a = await App.open(n.ports[i]); await a.put(p.approval); assert.equal(await a.put(await p.post(text)), 'ok'); a.close(); want.push(text); };
  await send(0, 'first');
  for (const r of n.relays) await shows(r, want);
  // the friend's mailbox is on all three; each message is left with every relay that answers
  const d = await drop(friend.phone, 'pass', 'hi friend');
  for (let i = 0; i < 3; i++) { const a = await App.open(n.ports[i]); await a.put(friend.approval); await a.auth(friend); await a.ask('box', { salt: 'pass' }); a.close(); }
  for (let gone = 0; gone < 3; gone++) {
    await n.off(gone);
    await assert.rejects(App.open(n.ports[gone]));
    const left = [0, 1, 2].filter((i) => i !== gone);
    await send(left[0], `while ${gone} was off`);
    await shows(n.relays[left[1]], want);
    for (const i of left) { const a = await App.open(n.ports[i]); assert.match(await a.put(d), /ok|have/); a.close(); }
    await n.on(gone);
    await shows(n.relays[gone], want);
  }
  const seen = new Set();
  for (let i = 0; i < 3; i++) { const a = await App.open(n.ports[i]); await a.auth(friend); for (const x of (await a.ask('take')).items) seen.add(x.id); a.close(); }
  assert.equal(seen.size, 1);                                                  // three copies, one message
  assert.ok(n.relays.every((r, i, all) => r.store.top() > 0 && r.in.digest(Math.floor(now() / 86400)) === all[0].in.digest(Math.floor(now() / 86400))));
});

test('a relay that lost everything, and one with a gap, are made whole again', async (t) => {
  const n = await three(t, { compareEvery: 0.05 }), p = await Person.make(), a = await App.open(n.ports[0]);
  await a.put(p.approval); for (const x of ['a', 'b', 'c']) await a.put(await p.post(x, now() - 40 * 86400 * (x === 'a') ));
  assert.equal(await a.put(await p.post('old')), 'ok'); a.close();
  for (const r of n.relays) await shows(r, ['b', 'c', 'old']);                 // "a" is dated before the approval
  // a hole that no position can show
  const r1 = n.relays[1], hole = r1.store.one("SELECT eid,ts FROM events WHERE body LIKE '%\"b\"%'");
  r1.store.run('DELETE FROM events WHERE eid=?', hole.eid); r1.store.run('DELETE FROM log WHERE id=?', hole.eid); r1.in.days.clear();
  for (const x of n.peers[1]) x.link.close();
  await shows(r1, ['b', 'c', 'old']);
  await n.off(2); rmSync(n.dirs[2], { recursive: true }); await n.on(2);
  await shows(n.relays[2], ['b', 'c', 'old']);
  for (const x of n.peers[0]) assert.ok(x.state === 'live' || x.why);
});

test('a home node feeds a public relay that has lost its posts, without anyone connecting to it', async (t) => {
  const pub = await start(t), home = await start(t, { url: '' }), p = await Person.make(), a = await App.open(home.port);
  await a.put(p.approval); await a.put(await p.post('kept at home')); a.close();
  const peer = new Peer(home, `ws://127.0.0.1:${pub.port}/dsocial`, { compareEvery: 0.05 }).start(); t.after(() => peer.stop());
  await shows(pub, ['kept at home']);
  // a node that keeps only device approvals takes no posts
  const small = await start(t), q = new Peer(small, `ws://127.0.0.1:${pub.port}/dsocial`, { copy: 'records' }).start(); t.after(() => q.stop());
  await until(() => small.store.one('SELECT count(*) n FROM records').n === 1); await until(() => q.state === 'live');
  assert.equal(small.store.one('SELECT count(*) n FROM events').n, 0);
});

test('a relay that sends forgeries is refused and then left alone', async (t) => {
  const bad = await start(t), good = await start(t), p = await Person.make(), a = await App.open(bad.port);
  await a.put(p.approval);
  for (let i = 0; i < 12; i++) await a.put(await p.post(`true ${i}`));
  a.close();
  bad.store.run("UPDATE events SET body=replace(body,'true','false')");         // its operator rewrites what people said
  const peer = new Peer(good, `ws://127.0.0.1:${bad.port}/dsocial`, { retry: 0.05 }).start(); t.after(() => peer.stop());
  await until(() => peer.penalty > 60);
  assert.equal(good.store.one('SELECT count(*) n FROM events').n, 0);
  assert.equal(good.refusals.body, 10);
});

test('a relay announces itself once its operator has approved it', async (t) => {
  const key = await makeKey(), r = await start(t, { key }), a = await App.open(r.port), op = await Person.make();
  assert.equal(a.hello.relay, key.dev);
  assert.deepEqual((await a.ask('peers')).items, []);
  await a.put(await op.approve(key)); await r.announce(); await r.announce();
  const { items } = await a.ask('peers');
  assert.equal(items.length, 1); assert.equal(items[0].body.url, URL_A); assert.equal(items[0].head.id, op.id);
  r.clock = () => now() + 8 * 86400; r.store.sweep(r.clock());
  assert.deepEqual((await a.ask('peers')).items, []);
  a.close();
});

test('the program runs, keeps its key private, and nothing it stores or logs holds a secret', async (t) => {
  const dir = temp(t), port = 20000 + Math.floor(Math.random() * 20000), p = await Person.make();
  const run = spawn(process.execPath, ['dsocial/relay/main.mjs', 'run', '--data', dir, '--port', String(port), '--url', URL_A]); t.after(() => run.kill('SIGKILL'));
  let out = ''; run.stdout.on('data', (d) => { out += d; }); run.stderr.on('data', (d) => { out += d; });
  await until(() => out.includes('relay on'));
  const a = await App.open(port), wif = await W.wifEncode(p.wallet.priv, true);
  await a.put(p.approval); await a.put(await p.post('public words')); await a.auth(p); await a.ask('box', { salt: 'pass' }); await a.put(await drop(p.phone, 'pass', 'x'));
  assert.equal(await a.put(await p.post(wif)), 'secret');
  a.close();
  const done = new Promise((ok) => run.on('exit', ok)); run.kill('SIGTERM'); assert.equal(await done, 0);
  assert.equal(statSync(join(dir, 'relay.key')).mode & 0o077, 0);
  const jwk = JSON.parse(readFileSync(join(dir, 'relay.key'), 'utf8'));
  for (const f of readdirSync(dir).filter((f) => f.startsWith('relay.sqlite'))) {
    const all = readFileSync(join(dir, f)).toString('latin1');
    for (const s of [wif, W.hex(p.wallet.priv), jwk.key.d, jwk.msg_key.d]) assert.ok(!all.includes(s), f);
  }
  for (const s of [wif, 'public words', p.id, p.wallet.address, '"d"']) assert.ok(!out.includes(s));
});

test('a website can ask which devices an identity has, and hears about removals', async (t) => {
  const r = await start(t), a = await App.open(r.port), p = await join1(a, await Person.make()), other = await join1(a, await Person.make());
  const ask = (q) => fetch(`http://127.0.0.1:${r.port}/dsocial?records=${q}`);
  assert.deepEqual((await (await ask(p.id)).json()).items.map((x) => x.sig), [p.approval.sig]);
  assert.equal(await a.put(await p.revoke(p.phone, null)), 'ok');
  assert.ok((await (await ask(p.id)).json()).items.some((x) => x.action === 'social.device.revoke' && x.dev === p.phone.dev));
  assert.ok(!(await (await ask(p.id)).text()).includes(other.id));
  for (const bad of ['', 'ds1', `${p.id},${other.id}`, "' OR 1=1"]) assert.equal((await ask(encodeURIComponent(bad))).status, 400);
  a.close();
});

const wallets = (n) => Promise.all(Array.from({ length: n }, () => W.generateKey()));
const addresses = (ws) => ws.map((w) => w.address).sort();
async function reading(t, d, o = {}) { const r = await start(t, { dawg: d.url, ...o }); await r.chain.turn; clearTimeout(r.chain.timer); return r; }

test('an identity moves to a new wallet: what it kept stays, and the old wallet can do nothing more', async (t) => {
  const d = await Dogecoin.start(t), r = await reading(t, d), a = await App.open(r.port), p = await Person.make(), old = p.wallet, [next, other] = await wallets(2);
  await join1(a, p);
  const tablet = await Device.make(); assert.equal(await a.put(await p.approve(tablet)), 'ok');
  const [one, two] = [await p.post('one'), await p.post('two')], lost = await tablet.event(p.id, 'post', { text: 'not kept' });
  for (const e of [one, lost]) assert.equal(await a.put(e), 'ok');
  assert.equal(await a.auth(p), 'ok'); assert.ok((await a.ask('box', { salt: '' })).box);
  d.add(await p.onChain('social.id.rotate', { to: next.address, keep: [{ dev: p.phone.dev, last: await eid(two) }] }));
  assert.equal(await r.chain.read(), 1);
  assert.deepEqual(texts(await a.posts()), []);                                // "two" is missing, so nothing leads up to what was kept
  assert.equal(await a.put(two), 'ok');
  assert.deepEqual(texts(await a.posts()), ['one', 'two']);
  assert.equal(await a.put(await p.post('three')), 'device');                  // the new wallet hasn't approved this phone
  assert.equal((await a.ask('take')).no, 'auth');
  assert.equal(await a.auth(p), 'expired');
  assert.equal(await a.put(await p.approve(await Device.make())), 'moved');    // the old wallet
  p.wallet = other; assert.equal(await a.put(await p.approve(p.phone)), 'moved');
  p.wallet = next; const again = await p.approve(p.phone); assert.equal(await a.put(again), 'ok');
  assert.equal(await a.auth(p), 'ok');
  const now1 = await a.ask('records', { ids: [p.id] });
  assert.deepEqual([now1.items.length, now1.left, now1.chain.entries.length, now1.chain.entries[0].rec.to], [1, 0, 1, next.address]);
  const web = await (await fetch(`http://127.0.0.1:${r.port}/dsocial?records=${p.id}`)).json();
  assert.deepEqual(web.chain, JSON.parse(JSON.stringify(now1.chain)));
  // the network replaces that block: the old wallet is in control again, and everything of then is back
  d.drop(1); d.wait(1); assert.equal(await r.chain.read(), 1);
  assert.deepEqual(texts(await a.posts()), ['not kept', 'one', 'two']);
  p.wallet = old; assert.equal(await a.put(await p.approve(await Device.make())), 'ok');
  a.close();
});

test('recovery wallets take an identity back from a thief', async (t) => {
  const d = await Dogecoin.start(t), r = await reading(t, d), a = await App.open(r.port), p = await Person.make(), [thief, back] = await wallets(2), helpers = await wallets(3);
  await join1(a, p);
  const mine = await p.post('mine'); assert.equal(await a.put(mine), 'ok');
  d.add(await p.onChain('social.id.recovery', { addresses: addresses(helpers), need: 2 })); await r.chain.read();
  assert.deepEqual(texts(await a.posts()), ['mine']);
  const good = { prev: p.tip, seq: p.seq + 1 };
  d.add(await p.onChain('social.id.rotate', { to: thief.address, keep: [] }));
  await r.chain.read();
  p.wallet = thief; const phone = p.phone, his = p.phone = await Device.make();
  assert.equal(await a.put(await p.approve(his)), 'ok'); assert.equal(await a.put(await p.post('send me coins')), 'ok');
  assert.equal(await a.put(await p.revoke(phone, null)), 'ok');                // he even removes the owner's phone
  assert.deepEqual(texts(await a.posts()), ['send me coins']);
  const keep = [{ dev: phone.dev, last: await eid(mine) }];
  d.add(await p.recover(helpers.slice(0, 1), back.address, keep, good)); assert.equal(await r.chain.read(), 1);
  assert.deepEqual(texts(await a.posts()), ['send me coins']);                 // one helper isn't enough
  d.add(await p.recover(helpers.slice(1), back.address, keep, good)); await r.chain.read();
  assert.deepEqual(texts(await a.posts()), ['mine']);
  assert.equal(await a.put(await p.post('still me')), 'device');
  p.wallet = back; p.phone = phone; assert.equal(await a.put(await p.approve(phone)), 'ok');
  assert.equal(await a.put(await p.post('home again')), 'ok');
  assert.deepEqual(texts(await a.posts()), ['home again', 'mine']);
  assert.equal((await a.ask('records', { ids: [p.id] })).chain.entries.length, 3);      // the recovery that didn't count isn't passed on
  // a relay that starts today ends up with the same
  const b = await reading(t, d, { url: 'wss://b.example/dsocial' }), peer = new Peer(b, `ws://127.0.0.1:${r.port}/dsocial`, { retry: 0.05 }).start(); t.after(() => peer.stop());
  const c = await App.open(b.port);
  await until(async () => (await c.posts()).length === 2 && peer.state === 'live');
  const day = Math.floor(now() / 86400); assert.equal(b.in.digest(day), r.in.digest(day));
  a.close(); c.close();
});

test('records that aren’t genuine, and a ÐAWG that can’t answer', async (t) => {
  const d = await Dogecoin.start(t), r = await reading(t, d), a = await App.open(r.port), p = await Person.make(), [x, y] = await wallets(2);
  await join1(a, p);
  const move = await p.onChain('social.id.rotate', { to: x.address, keep: [] });
  d.add({ ...move, to: y.address }, 'nonsense', JSON.stringify(move, null, 1), { ...move, sig: 'x' }, p.approval);
  assert.equal(await r.chain.read(), 0);
  const ask = async () => (await a.ask('records', { ids: [p.id] })).chain;
  assert.deepEqual(JSON.parse(JSON.stringify(await ask())), { at: 1, entries: [] });
  assert.equal(await a.put(await (await Person.make()).record({ action: 'social.device.add', id: p.id, dev: p.phone.dev, msg: p.phone.msg, exp: now() + 99 })), 'owner');
  d.down = true; await assert.rejects(r.chain.read(), /behind/);
  assert.equal((await ask()).at, 1);                                           // a short gap is fine
  r.clock = () => now() + 1900; assert.equal(await ask(), null);               // after that it says it doesn't know
  d.down = false; d.add(move); await r.chain.read(); assert.equal((await ask()).entries.length, 1);
  const none = await start(t), b = await App.open(none.port); assert.equal((await b.ask('records', { ids: [p.id] })).chain, null);
  a.close(); b.close();
});
