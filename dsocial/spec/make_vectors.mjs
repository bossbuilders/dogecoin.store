// Writes vectors.jsonl: one question per line with the answer every checker must give ("want").
// The keys below are for tests only and are public. P-256 signatures differ on every run, so run this only when the
// rules change, and read the difference.  node dsocial/spec/make_vectors.mjs
import { writeFileSync } from 'node:fs';
import * as W from '../../store/static/wallet/core.js';
import { rules, canon, sha } from '../rules/rules.mjs';
import { answer } from '../rules/cli.mjs';

const R = rules(W), subtle = globalThis.crypto.subtle;
const out = [];
const b64u = (b) => Buffer.from(b).toString('base64url');
const T = 1798761600;                                                 // 2027-01-01
async function add(name, q, expect) {
  const want = await answer(q);
  if (expect !== undefined && want.refused !== expect) throw new Error(`${name}: expected ${expect}, got ${JSON.stringify(want)}`);
  if (expect === undefined && want.refused) throw new Error(`${name}: refused as ${want.refused}`);
  out.push({ name, q, want });
}
const wallet = async (n) => W.keyFromWIF(await W.wifEncode(Uint8Array.from({ length: 32 }, (_, i) => (i * 11 + n * 17) % 251 + 1), true));
const [alice, bob, carol, dave, erin, mallory] = await Promise.all([1, 2, 3, 4, 5, 6].map(wallet));
const byAddr = (a, b) => (a.address < b.address ? -1 : 1);

async function device() {
  const k = await subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, true, ['sign', 'verify']);
  return { key: k.privateKey, dev: b64u(await subtle.exportKey('raw', k.publicKey)), seq: 0, prev: null };
}
const [phone, laptop, stolen] = [await device(), await device(), await device()];
const r16 = b64u(new Uint8Array(16).fill(7)), msg = b64u(new Uint8Array(32).fill(9));

async function rec(key, fields) { const b = { v: 1, by: key.address, ts: T, ...fields }; return { ...b, sig: await W.signMessage(key, R.recordText(b)) }; }
async function shared(redeem, keys, fields) {
  const b = { v: 1, by: await W.multisigAddress(redeem), redeem: W.hex(redeem), ts: T, ...fields };
  const sigs = await Promise.all(keys.map(async (k) => ({ pub: W.hex(k.pub), sig: await W.signMessage(k, R.recordText(b)) })));
  return { ...b, sigs: sigs.sort((a, c) => (a.pub < c.pub ? -1 : 1)) };
}
async function recover(keys, fields) {
  const b = { v: 1, action: 'social.id.recover', ts: T, ...fields };
  return { ...b, sigs: await Promise.all([...keys].sort(byAddr).map(async (k) => ({ by: k.address, sig: await W.signMessage(k, R.recordText(b)) }))) };
}
async function signHead(d, head, body) {
  const sig = b64u(await subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, d.key, new TextEncoder().encode(R.eventText(head))));
  return body === undefined ? { head, sig } : { head, body, sig };
}
async function event(d, id, kind, ts, fields = {}) {
  const body = { ...fields, r: r16 };
  const head = { v: 1, id, dev: d.dev, seq: d.seq + 1, prev: d.prev, kind, ts, body_hash: await sha(canon(body)) };
  d.seq++; d.prev = await sha(R.eventText(head));
  return signHead(d, head, body);
}
const idOf = async (e) => (await R.checkValue(e)).id;
const check = (name, v, expect, now = T + 60) => add(name, { op: 'check', text: typeof v === 'string' ? v : canon(v), ...(now === null ? {} : { now }) }, expect);

// ---------- text ----------
const canonCase = (name, text, expect) => add(`json: ${name}`, { op: 'canon', text }, expect);
await canonCase('keys are sorted and spaces dropped', ' { "b" : 1, "a":[true,null,false] ,\t"a_1":{} } ');
await canonCase('escapes', '"\\u00e9\\ud83d\\ude00\\/\\b\\f\\n\\r\\t\\u001f\\u007f\\u2028\\"\\\\"');
await canonCase('text beyond English', '{"text":"Ð much wow 🐕 héllo"}');
await canonCase('largest numbers', '[9007199254740991,-9007199254740991,0,-0]');
await canonCase('32 levels', '['.repeat(32) + ']'.repeat(32));
await canonCase('longest key', `{"${'k'.repeat(32)}":1}`);
for (const [name, text] of Object.entries({
  'a repeated key': '{"a":1,"a":1}', 'a repeated key, written another way': '{"a":1,"\\u0061":2}', 'a capital key': '{"Ab":1}', 'a key with an accent': '{"é":1}',
  'a key starting with a digit': '{"1a":1}', 'an empty key': '{"":1}', 'a key that is too long': `{"${'k'.repeat(33)}":1}`, 'a key called __proto__': '{"__proto__":1}',
  'a fraction': '1.0', 'an exponent': '1e3', 'a leading zero': '01', 'a plus sign': '+1', 'a bare minus': '-', 'NaN': 'NaN', 'Infinity': '-Infinity', 'a number too large': '9007199254740992',
  'a very long number': '1'.repeat(400), 'half a character': '"\\ud83d"', 'the wrong half': '"\\ude00"', 'two first halves': '"\\ud83d\\ud83d"', 'a control character': '"a\u0001b"', 'a raw line break': '"a\nb"',
  'an unknown escape': '"\\x41"', 'a short escape': '"\\u12"', 'single quotes': "{'a':1}", 'a trailing comma': '[1,]', 'a trailing comma in an object': '{"a":1,}', 'extra text': '{} {}', 'nothing': '', 'a comment': '{}//',
  'a byte order mark': '\ufeff{}', 'an odd space': '\u00a0{}', '33 levels': '['.repeat(33) + ']'.repeat(33), 'a value on level 33': '['.repeat(32) + '1' + ']'.repeat(32), 'a great many levels': '['.repeat(20000), 'an unfinished string': '"abc', 'True': 'True',
})) await canonCase(`refuses ${name}`, text, 'json');

// ---------- identities ----------
const two = W.sharedScript({ m: 2, pubs: [alice, bob, carol].map((k) => W.hex(k.pub)) });
const backed = W.sharedScript({ m: 1, pubs: [alice, bob].map((k) => W.hex(k.pub)), recovery: { pub: W.hex(carol.pub), after: 8_000_000 } });
const dao = await W.multisigAddress(two);
await add('identity: a person', { op: 'identity', origin: alice.address });
await add('identity: a shared wallet', { op: 'identity', origin: dao });
await add('identity: an executive card', { op: 'identity', origin: 'ab'.repeat(32) + 'i0' });
for (const [name, origin] of Object.entries({ 'a mistyped address': alice.address.slice(0, -1) + (alice.address.endsWith('1') ? '2' : '1'), 'a Bitcoin address': '1BoatSLRHtKNngkdXEeobR76b53LETtpyT', 'an address with a space': alice.address + ' ', 'an inscription written oddly': 'ab'.repeat(32) + 'i00', 'nothing': '' }))
  await add(`identity: refuses ${name}`, { op: 'identity', origin }, 'shape');

// ---------- records ----------
const A = await R.identity(alice.address), D = await R.identity(dao);
const addDev = (d, more = {}) => ({ action: 'social.device.add', id: A, dev: d.dev, msg, exp: T + 31536000, ...more });
const good = await rec(alice, addDev(phone));
await check('record: a device is approved', good);
await check('record: a device is removed', await rec(alice, { action: 'social.device.revoke', id: A, dev: phone.dev, last: null }));
await check('record: a name points to an identity', await rec(bob, { action: 'social.name.bind', id: A, name: 'much-wow.doge' }));
await check('record: recovery wallets', await rec(alice, { action: 'social.id.recovery', id: A, seq: 1, prev: null, addresses: [bob, carol, dave].map((k) => k.address).sort(), need: 2 }));
await check('record: recovery wallets cleared', await rec(alice, { action: 'social.id.recovery', id: A, seq: 2, prev: 'ab'.repeat(32), addresses: [], need: 0 }));
await check('record: a move to a shared wallet', await rec(alice, { action: 'social.id.rotate', id: A, seq: 1, prev: null, to: dao, keep: [{ dev: phone.dev, last: 'cd'.repeat(32) }] }));
await check('record: a recovery', await recover([bob, carol], { id: A, seq: 1, prev: null, to: erin.address, keep: [] }));
const daoDev = { ...addDev(laptop), id: D };
await check('record: a shared wallet, 2 of 3', await shared(two, [alice, carol], daoDev));
await check('record: a shared wallet, 3 of 3', await shared(two, [alice, bob, carol], daoDev));
await check('record: a shared wallet with a backup key', await shared(backed, [bob], { ...daoDev, id: await R.identity(await W.multisigAddress(backed)) }));
await check('record: no clock given', { ...await rec(alice, addDev(phone, { ts: T + 90000 })) }, undefined, null);

await check('record: refuses a changed field', { ...good, exp: good.exp - 1 }, 'signature');
await check('record: refuses another wallet’s signature', { ...good, sig: (await rec(bob, addDev(phone))).sig }, 'signature');
await check('record: refuses an extra field', { ...good, note: 'hi' }, 'shape');
await check('record: refuses an unknown action', await rec(alice, { ...addDev(phone), action: 'social.device.grant' }), 'shape');
await check('record: refuses a store action', await rec(alice, { ...addDev(phone), action: 'store.order.pay' }), 'shape');
await check('record: refuses the action name constructor', await rec(alice, { ...addDev(phone), action: 'constructor' }), 'shape');
await check('record: refuses an action name inside a list', { ...good, action: [good.action] }, 'shape');
await check('record: refuses an object as an action', { ...good, action: {} }, 'shape');
await check('record: refuses version 2', await rec(alice, addDev(phone, { v: 2 })), 'shape');
await check('record: refuses true as a version', await rec(alice, addDev(phone, { v: true })), 'shape');
await check('record: refuses an approval over a year', await rec(alice, addDev(phone, { exp: T + 31536001 })), 'shape');
await check('record: refuses an approval that ends before it starts', await rec(alice, addDev(phone, { exp: T })), 'shape');
await check('record: refuses time zero', await rec(alice, addDev(phone, { ts: 0, exp: 100 })), 'shape');
await check('record: refuses a date far ahead', await rec(alice, addDev(phone, { ts: T + 661 })), 'time');
await check('record: allows a clock ten minutes fast', await rec(alice, addDev(phone, { ts: T + 660 })));
const offCurve = Buffer.from(phone.dev, 'base64url'); offCurve[64] ^= 1;
await check('record: refuses a device key off the curve', await rec(alice, addDev({ dev: b64u(offCurve) })), 'shape');
const spelled = phone.dev.slice(0, -1) + String.fromCharCode(phone.dev.charCodeAt(86) + 1);
await check('record: refuses a second spelling of a device key', await rec(alice, addDev({ dev: spelled })), 'shape');
await check('record: refuses a compressed device key', await rec(alice, addDev({ dev: b64u(Buffer.concat([Buffer.from([2]), offCurve.subarray(1, 33)])) })), 'shape');
await check('record: refuses a short message key', await rec(alice, addDev(phone, { msg: b64u(new Uint8Array(31)) })), 'shape');
await check('record: refuses a padded signature that is too short', { ...good, sig: Buffer.alloc(64, 1).toString('base64') }, 'shape');
await check('record: refuses line breaks in a signature', { ...good, sig: good.sig.slice(0, 40) + '\n' + good.sig.slice(40) }, 'shape');
for (const name of ['Much.doge', 'a b.doge', '-a.doge', 'a-.doge', 'a.b.doge', 'wow.com', '.doge', 'đoge.doge', `${'a'.repeat(64)}.doge`, 'wow.doge\n'])
  await check(`record: refuses the name ${JSON.stringify(name)}`, await rec(bob, { action: 'social.name.bind', id: A, name }), 'shape');
for (const [name, f] of Object.entries({
  'need above the number of wallets': { addresses: [bob.address], need: 2 }, 'need of zero': { addresses: [bob.address], need: 0 }, 'a repeated wallet': { addresses: [bob.address, bob.address], need: 2 },
  'wallets out of order': { addresses: [bob, carol].map((k) => k.address).sort().reverse(), need: 1 }, 'a shared wallet as recovery wallet': { addresses: [dao], need: 1 },
  'a first record that names an earlier one': { addresses: [bob.address], need: 1, prev: 'ab'.repeat(32) }, 'a later record that names none': { addresses: [bob.address], need: 1, seq: 2 },
})) await check(`record: refuses ${name}`, await rec(alice, { action: 'social.id.recovery', id: A, seq: 1, prev: null, ...f }), 'shape');
const keep = [phone, laptop].map((d) => ({ dev: d.dev, last: 'cd'.repeat(32) })).sort((a, b) => (a.dev < b.dev ? 1 : -1));
await check('record: refuses kept devices out of order', await rec(alice, { action: 'social.id.rotate', id: A, seq: 1, prev: null, to: bob.address, keep }), 'shape');
await check('record: refuses a move to the same wallet', await rec(alice, { action: 'social.id.rotate', id: A, seq: 1, prev: null, to: alice.address, keep: [] }), 'shape');
const rc = await recover([bob, carol], { id: A, seq: 1, prev: null, to: erin.address, keep: [] });
await check('record: refuses a recovery with one bad signature', { ...rc, sigs: [rc.sigs[0], { ...rc.sigs[1], sig: rc.sigs[0].sig }] }, 'signature');
await check('record: refuses a recovery signed twice by one wallet', { ...rc, sigs: [rc.sigs[0], rc.sigs[0]] }, 'shape');
await check('record: refuses a shared wallet with too few signatures', await shared(two, [alice], daoDev), 'signature');
await check('record: refuses a shared wallet with an outsider', await shared(two, [alice, bob, dave], daoDev), 'signature');
await check('record: refuses the backup key as a signer', await shared(backed, [carol], daoDev), 'signature');
await check('record: refuses another shared wallet’s script', { ...await shared(two, [alice, bob], daoDev), by: await W.multisigAddress(backed) }, 'signature');
await check('record: refuses a plain signature for a shared wallet', { ...await rec(alice, daoDev), by: dao }, 'shape');
const odd = W.hex(two);
for (const [name, h] of Object.entries({ 'more signers needed than keys': '54' + odd.slice(2), 'a repeated key': odd.slice(0, 70) + odd.slice(2, 70) + odd.slice(138), 'a key off the curve': odd.slice(0, 6) + '00'.repeat(31) + '05' + odd.slice(70) })) {
  const redeem = W.unhex(h), b = { v: 1, by: await W.multisigAddress(redeem), redeem: h, ts: T, ...daoDev };
  const sigs = [alice, bob].map((k) => W.hex(k.pub)).sort();
  await check(`record: refuses a script with ${name}`, { ...b, sigs: await Promise.all(sigs.map(async (pub) => ({ pub, sig: await W.signMessage([alice, bob].find((k) => W.hex(k.pub) === pub), R.recordText(b)) }))) }, 'signature');
}

// ---------- events ----------
const e1 = await event(phone, A, 'profile', T, { name: 'Alice 🐕' }), e2 = await event(phone, A, 'post', T + 10, { text: 'Much hello' });
await check('event: the first from a device', e1);
await check('event: one that follows another', e2);
await check('event: a deleted one keeps its header', { head: e2.head, sig: e2.sig });
await check('event: an unknown kind is allowed', await signHead(phone, { ...e1.head, kind: 'something_new' }, e1.body));
const N = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551n, raw = Buffer.from(e1.sig, 'base64url');
const flip = Buffer.from((N - BigInt('0x' + raw.subarray(32).toString('hex'))).toString(16).padStart(64, '0'), 'hex');
await check('event: the other form of the same signature has the same ID', { ...e1, sig: b64u(Buffer.concat([raw.subarray(0, 32), flip])) });
await check('event: refuses a changed body', { ...e2, body: { ...e2.body, text: 'Such change' } }, 'body');
await check('event: refuses a changed header', { ...e2, head: { ...e2.head, ts: T + 11 } }, 'signature');
await check('event: refuses another device’s signature', { ...e1, sig: (await signHead(laptop, e1.head)).sig }, 'signature');
await check('event: refuses a signature of zeros', { ...e1, sig: b64u(new Uint8Array(64)) }, 'signature');
await check('event: refuses a signature number that is too large', { ...e1, sig: b64u(Buffer.concat([raw.subarray(0, 32), Buffer.alloc(32, 255)])) }, 'signature');
await check('event: refuses a body without its random value', { ...e1, body: { name: 'x' } }, 'shape');
await check('event: refuses a null body', { ...e1, body: null }, 'shape');
await check('event: refuses an extra header field', await signHead(phone, { ...e1.head, to: A }, e1.body), 'shape');
await check('event: refuses a date far ahead', await signHead(phone, { ...e1.head, ts: T + 661 }, e1.body), 'time');
await check('event: refuses a first event that names an earlier one', await signHead(phone, { ...e1.head, prev: 'ab'.repeat(32) }, e1.body), 'shape');
const sized = async (n) => { const b = { text: '', r: r16 }, h = { ...e1.head, kind: 'post' }; const base = Buffer.byteLength(canon(await signHead(phone, { ...h, body_hash: await sha(canon(b)) }, b))); b.text = 'é' + 'x'.repeat(n - base - 2); return signHead(phone, { ...h, body_hash: await sha(canon(b)) }, b); };
await check('event: exactly 32 KB', await sized(32768));
await check('event: refuses one byte over 32 KB', await sized(32769), 'size');

// ---------- drops ----------
const drop = { v: 1, to: 'ef'.repeat(32), exp: T + 86400, ct: b64u(new Uint8Array(50).fill(3)) };
await check('drop: a good one', drop);
await check('drop: refuses one that has ended', { ...drop, exp: T + 60 }, 'time');
await check('drop: refuses one kept over 30 days', { ...drop, exp: T + 60 + 2592001 }, 'time');
await check('drop: refuses a named sender', { ...drop, from: A }, 'shape');
await check('drop: refuses padding', { ...drop, ct: drop.ct + '=' }, 'shape');
await check('drop: refuses nothing inside', { ...drop, ct: '' }, 'shape');
await check('refuses a list', '[]', 'shape');
await check('refuses an empty object', '{}', 'shape');
await check('refuses plain text', '"hello"', 'shape');

// ---------- who controls an identity ----------
const friends = [bob, carol, dave], set = (fs, need, more) => ({ action: 'social.id.recovery', id: A, addresses: fs.map((k) => k.address).sort(), need, ...more });
const s1 = await rec(alice, set(friends, 2, { seq: 1, prev: null })), i1 = await idOf(s1);
const control = (name, entries, at) => add(`control: ${name}`, { op: 'control', address: alice.address, entries: entries.map(([height, r]) => ({ height, rec: r })), at });
await control('nothing on chain', [], 100);
await control('recovery wallets are set at once the first time', [[100, s1]], 100);
const moved = await rec(alice, { action: 'social.id.rotate', id: A, seq: 2, prev: i1, to: erin.address, keep: [{ dev: phone.dev, last: phone.prev }] }), i2 = await idOf(moved);
await control('a move', [[100, s1], [200, moved]], 300);
await control('the same record twice counts once', [[100, s1], [150, s1], [200, moved], [201, moved]], 300);
await control('a record after the block asked about', [[100, s1], [200, moved]], 199);
await control('the old wallet can do nothing after a move', [[100, s1], [200, moved], [210, await rec(alice, { action: 'social.id.rotate', id: A, seq: 3, prev: i2, to: mallory.address, keep: [] })]], 300);
await control('the first of two moves wins', [[100, s1], [200, moved], [200, await rec(alice, { action: 'social.id.rotate', id: A, seq: 2, prev: i1, to: mallory.address, keep: [] })]], 300);
await control('someone else’s record is passed over', [[100, await rec(mallory, { action: 'social.id.rotate', id: A, seq: 1, prev: null, to: bob.address, keep: [] })]], 300);
// a thief has Alice's wallet: moves the identity, then tries to replace the recovery wallets
const theft = await rec(alice, { action: 'social.id.rotate', id: A, seq: 2, prev: i1, to: mallory.address, keep: [{ dev: stolen.dev, last: 'aa'.repeat(32) }] }), i3 = await idOf(theft);
const grab = await rec(mallory, set([mallory], 1, { seq: 3, prev: i3 })), i4 = await idOf(grab);
const rescue = await recover([bob, dave], { id: A, seq: 2, prev: i1, to: erin.address, keep: [{ dev: phone.dev, last: phone.prev }] });
await control('a new recovery list waits 10,080 blocks', [[100, s1], [200, theft], [201, grab]], 10280);
await control('and then counts', [[100, s1], [200, theft], [201, grab]], 10281);
await control('recovery undoes a theft and what the thief kept', [[100, s1], [200, theft], [201, grab], [5000, rescue]], 20000);
await control('recovery comes too late', [[100, s1], [200, theft], [201, grab], [10281, rescue]], 20000);
await control('one recovery wallet is not enough', [[100, s1], [200, await recover([bob], { id: A, seq: 2, prev: i1, to: mallory.address, keep: [] })]], 300);
await control('an outsider’s signature spoils a recovery', [[100, s1], [200, await recover([bob, carol, mallory], { id: A, seq: 2, prev: i1, to: mallory.address, keep: [] })]], 300);
await control('no recovery wallets, no recovery', [[200, rc]], 300);
const i5 = await idOf(rescue);
await control('a recovery signed before the last one no longer counts', [[100, s1], [200, theft], [300, rescue], [400, await recover([bob, carol], { id: A, seq: 2, prev: i1, to: mallory.address, keep: [] })]], 500);
await control('a second recovery that follows the first', [[100, s1], [200, theft], [300, rescue], [400, await recover([bob, carol], { id: A, seq: 3, prev: i5, to: dave.address, keep: [] })]], 500);

// ---------- which events count ----------
const e3 = await event(phone, A, 'post', T + 20, { text: 'Third' });
const l1 = await event(laptop, A, 'profile', T + 30, { name: 'Alice' }), l2 = await event(laptop, A, 'follow', T + 30), l3 = await event(laptop, A, 'keys', T + 31), p4 = await event(phone, A, 'keys', T + 31);
const base = { op: 'history', id: A, controller: alice.address, kept: [] };
const addLaptop = await rec(alice, addDev(laptop));
const all = [e1, e2, e3, l1, l2, l3, p4];
await add('history: no approval, nothing counts', { ...base, records: [], events: all });
await add('history: approved devices, newest profile wins, message keys per device', { ...base, records: [good, addLaptop], events: all });
await add('history: an approval by someone else is passed over', { ...base, records: [await rec(mallory, addDev(phone))], events: all });
await add('history: a removed device keeps its real history', { ...base, records: [good, await rec(alice, { action: 'social.device.revoke', id: A, dev: phone.dev, last: await idOf(e2) })], events: all });
const fake = await signHead(phone, { ...e3.head, ts: T + 1, kind: 'profile' }, e3.body);
await add('history: a back-dated post from a stolen device is dropped', { ...base, records: [good, await rec(alice, { action: 'social.device.revoke', id: A, dev: phone.dev, last: await idOf(e3) })], events: [...all, fake] });
await add('history: a gap stops the chain until the missing event arrives', { ...base, records: [good, await rec(alice, { action: 'social.device.revoke', id: A, dev: phone.dev, last: await idOf(e3) })], events: [e1, e3] });
await add('history: a device removed with no real events', { ...base, records: [good, await rec(alice, { action: 'social.device.revoke', id: A, dev: phone.dev, last: null })], events: all });
await add('history: approving a removed device again changes nothing', { ...base, records: [await rec(alice, { action: 'social.device.revoke', id: A, dev: phone.dev, last: await idOf(e1), ts: T + 5 }), await rec(alice, addDev(phone, { ts: T + 9 }))], events: all });
await add('history: after the approval ends', { ...base, records: [await rec(alice, addDev(phone, { exp: T + 15 }))], events: all });
await add('history: after a move, kept events stay and old approvals stop', { ...base, controller: erin.address, kept: [{ dev: phone.dev, last: await idOf(e2) }], records: [good, addLaptop], events: all });
await add('history: a wrong place number ends the chain', { ...base, records: [good, await rec(alice, { action: 'social.device.revoke', id: A, dev: phone.dev, last: await idOf(await signHead(phone, { ...e3.head, seq: 9 }, e3.body)) })], events: [e1, e2, await signHead(phone, { ...e3.head, seq: 9 }, e3.body)] });
const twins = await Promise.all(['one', 'two'].map(async (name) => { const b = { name, r: r16 }; return signHead(phone, { ...e1.head, body_hash: await sha(canon(b)) }, b); }));
await add('history: at the same second the lower ID wins', { ...base, records: [good], events: twins });
await add('history: another identity’s events are passed over', { ...base, records: [good], events: [e1, await signHead(phone, { ...e1.head, id: D }, e1.body)] });

const [r1, r2, r3] = [await event(laptop, A, 'relay', T + 40), await event(laptop, A, 'relay', T + 41), await event(phone, A, 'relay', T + 40)];
await add('history: relay notices, newest per relay', { ...base, records: [good, addLaptop], events: [r1, r2, r3] });

writeFileSync(new URL('vectors.jsonl', import.meta.url), out.map((x) => JSON.stringify(x)).join('\n') + '\n');
console.log(`${out.length} vectors`);
