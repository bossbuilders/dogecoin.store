// Asks all three checkers the same random questions and stops at the first different answer.
//   cargo build --release --manifest-path dsocial/rules/rust/Cargo.toml && node dsocial/spec/fuzz.mjs [how many] [seed]
import { spawn } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { canon, rules, sha } from '../rules/rules.mjs';
import * as W from '../../store/static/wallet/core.js';

const many = Number(process.argv[2] || 3000), seed = Number(process.argv[3] || Date.now() % 1e9);
let state = seed;                                // mulberry32: the same seed asks the same questions, apart from fresh keys
const rnd = () => { let t = state = state + 0x6d2b79f5 | 0; t = Math.imul(t ^ t >>> 15, t | 1); t ^= t + Math.imul(t ^ t >>> 7, t | 61); return ((t ^ t >>> 14) >>> 0) / 2 ** 32; };
const int = (n) => Math.floor(rnd() * n), pick = (a) => a[int(a.length)];
const here = (p) => fileURLToPath(new URL(p, import.meta.url));
const vectors = readFileSync(here('vectors.jsonl'), 'utf8').trim().split('\n').map((l) => JSON.parse(l).q);
const of = (op) => vectors.filter((q) => q.op === op);
const texts = [...of('canon'), ...of('check')].map((q) => q.text).filter((t) => t.length < 5000);
const good = of('check').filter((q) => q.text.length < 5000 && q.text.startsWith('{"'));
const controls = of('control'), histories = of('history');
const entries = controls.flatMap((q) => q.entries.map((e) => e.rec));
const records = [...histories.flatMap((q) => q.records), ...entries], events = histories.flatMap((q) => q.events);
const keeps = [...histories.flatMap((q) => q.kept), ...entries.flatMap((r) => r.keep || [])];
const lasts = [...new Set(events.map((e) => e.head.prev).filter(Boolean))];

const bits = ['"', '\\', '\\u', 'd83d', '\\ud83d\\ude00', '\\u0000', '{', '}', '[', ']', ',', ':', ' ', '\n', '\t', '\u000b', '-', '0', '1', '.', 'e', '9007199254740991', 'null', 'true', 'é', '🐕', '\u2028', '\u007f', '_', 'A', '=', '+', '/', '"a":1'];
const odd = () => pick([null, true, false, 0, 1, 2, -1, '', 'a', [], {}, [1], { a: 1 }, 9007199254740991, 'ab'.repeat(32), 'AB'.repeat(32), 'much.doge', '='.repeat(4), 'é']);
function change(v) {                             // one change somewhere inside a value
  if (v === null || typeof v !== 'object' || rnd() < 0.15) {
    if (typeof v === 'string' && v && rnd() < 0.7) { const i = int(v.length); return v.slice(0, i) + pick(['', v[i], 'A', 'a', '0', '1', '_', '-', '=', ' ']) + v.slice(i + int(2)); }
    if (typeof v === 'number' && rnd() < 0.7) return v + int(5) - 2;
    return odd();
  }
  const c = Array.isArray(v) ? [...v] : { ...v }, k = pick(Object.keys(c));
  if (k === undefined) return odd();
  const act = rnd();
  if (act < 0.1) { if (Array.isArray(c)) c.splice(k, 1); else delete c[k]; }
  else if (act < 0.15) { if (Array.isArray(c)) c.push(c[k]); else c.extra = odd(); }
  else if (act < 0.2 && Array.isArray(c)) c.reverse();
  else c[k] = change(c[k]);
  return c;
}
const R = rules(W), subtle = globalThis.crypto.subtle, b64u = (b) => Buffer.from(b).toString('base64url');
async function signedEvent() {                   // a fresh device key and signature, sometimes spoiled by one bit
  const k = await subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, true, ['sign']);
  const jwk = await subtle.exportKey('jwk', k.privateKey);
  const dev = b64u(Buffer.concat([Buffer.from([4]), Buffer.from(jwk.x, 'base64url'), Buffer.from(jwk.y, 'base64url')]));
  const head = { ...events[0].head, dev, ts: 1 + int(1e9), body_hash: await sha(String(rnd())) };
  const sig = Buffer.from(await subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, k.privateKey, new TextEncoder().encode(R.eventText(head))));
  if (rnd() < 0.3) sig[int(64)] ^= 1 << int(8);
  return { op: 'check', text: canon({ head, sig: b64u(sig) }) };
}
async function signedRecord() {                  // the same for a wallet key
  const key = await W.generateKey(), b = { v: 1, action: 'social.name.bind', id: events[0].head.id, name: pick(['wow.doge', 'a.dogecoin']), ts: 1 + int(1e9), by: key.address };
  const sig = Buffer.from(await W.signMessage(key, R.recordText(b)), 'base64');
  if (rnd() < 0.3) sig[int(65)] ^= 1 << int(8);
  return { op: 'check', text: canon({ ...b, sig: sig.toString('base64') }) };
}
const some = (list, n) => Array.from({ length: int(n + 1) }, () => pick(list));
async function question() {
  const r = rnd();
  if (r < 0.3) {
    let t = [...pick(texts)];
    for (let n = 1 + int(3); n; n--) t.splice(int(t.length + 1), int(3), pick(bits));
    return { op: pick(['canon', 'check']), text: t.join('') };
  }
  if (r < 0.6) {
    const q = pick(good); let v;
    try { v = JSON.parse(q.text); } catch { return q; }
    return { ...q, text: JSON.stringify(change(v)), now: pick([q.now, 1, 9007199254740000]) ?? 1 };
  }
  if (r < 0.7) return signedEvent();
  if (r < 0.75) return signedRecord();
  if (r < 0.9) {
    let height = 0;
    return { op: 'control', address: controls[0].address, entries: some(entries, 9).map((rec) => ({ height: height += pick([0, 1, 50, 5000, 10079, 10080, 10081]), rec })), at: pick([height, height + 10079, height + 10080, int(30000)]) };
  }
  const h = pick(histories);
  return { op: 'history', id: h.id, controller: pick(histories).controller, kept: rnd() < 0.5 ? [] : some(keeps, 2).map((k) => ({ ...k, last: pick([k.last, ...lasts]) })), records: some(records, 4), events: some(events, 12) };
}

const questions = [];
while (questions.length < many) { const q = await question(); if (JSON.stringify(q).isWellFormed()) questions.push(q); }
const input = questions.map((q) => JSON.stringify(q)).join('\n') + '\n';
const ask = (name, cmd, args) => new Promise((done, fail) => {
  const p = spawn(cmd, args, { stdio: ['pipe', 'pipe', 'inherit'] }), got = [];
  p.stdout.on('data', (d) => got.push(d)); p.stdin.on('error', () => {});
  p.on('error', fail); p.on('close', (code) => (code ? fail(new Error(`${name} stopped with ${code} (seed ${seed})`)) : done(Buffer.concat(got).toString().trimEnd().split('\n'))));
  p.stdin.end(input);
});
const [js, py, rs] = await Promise.all([
  ask('JavaScript', process.execPath, [here('../rules/cli.mjs')]),
  ask('Python', process.env.PYTHON || 'python3', [here('../rules/dsocial_rules.py')]),
  ask('Rust', here('../rules/rust/target/release/dsocial-rules') + (process.platform === 'win32' ? '.exe' : ''), []),
]);
const tally = {};
questions.forEach((q, i) => {
  if (js[i] !== py[i] || js[i] !== rs[i]) { console.error(`Seed ${seed}, question ${i}:\n${JSON.stringify(q)}\nJavaScript ${js[i]}\nPython     ${py[i]}\nRust       ${rs[i]}`); process.exit(1); }
  const a = JSON.parse(js[i]), k = `${q.op}: ${a.refused || 'answered'}`; tally[k] = (tally[k] || 0) + 1;
});
console.log(`${many} random questions, seed ${seed}: all three agree.`, tally);
