// The signed ÐSocial copy on a person's own ÐNode, in a real browser: approved by ÐWallet (and OG Wallet), and closed when its code is changed.
//   node tests/e2e/dsocial_node.mjs [--boss PATH_TO_bossbuilders-source] [--shots FOLDER]     (PYTHON, BOSS_PYTHON: which python to use)
// The release here is signed with a made-up key, because it points at wallets and relays on this computer.
import { createRequire } from 'node:module';
import { execFileSync, spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { parseArgs } from 'node:util';
import net from 'node:net';
import * as W from '../../store/static/wallet/core.js';
import { Relay } from '../../dsocial/relay/relay.mjs';

const { chromium } = createRequire(import.meta.url)('playwright');
const { values: o } = parseArgs({ options: { boss: { type: 'string' }, shots: { type: 'string' } } });
if (o.shots) mkdirSync(o.shots, { recursive: true });
let bad = 0; const ok = (name, good, more = '') => { console.log(`${good ? 'PASS' : 'FAIL'} ${name}${good ? '' : `  [${more}]`}`); if (!good) bad++; };
const free = () => new Promise((done) => { const s = net.createServer().listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => done(port)); }); });
const kids = [], until = async (f, ms = 20000) => { const end = Date.now() + ms; for (;;) { try { if (await f()) return; } catch { /* not yet */ } if (Date.now() > end) throw new Error('waited too long'); await new Promise((r) => setTimeout(r, 100)); } };
const python = (py, code, cwd, env = {}) => { const p = spawn(py, ['-c', code], { cwd, env: { ...process.env, ...env }, stdio: ['ignore', 'ignore', 'pipe'] }); p.err = ''; p.stderr.on('data', (d) => { p.err += d; }); kids.push(p); return p; };
const shot = (p, n) => (o.shots ? p.screenshot({ path: join(o.shots, `${n}.png`) }) : null);

const relays = [];
for (let i = 0; i < 3; i++) { const r = new Relay({ dir: ':memory:', limits: { burst: 1e6, perSecond: 1e6 } }); r.url = `ws://127.0.0.1:${await r.listen(0)}/dsocial`; relays.push(r); }
const port = await free(), bossPort = await free(), site = `http://127.0.0.1:${port}`, boss = `http://127.0.0.1:${bossPort}`, NODE = 'http://127.0.0.1:5091', urls = relays.map((r) => r.url), PASS = 'much secure wow 42';
const store = mkdtempSync(join(tmpdir(), 'store-')), home = mkdtempSync(join(tmpdir(), 'dnode-')), py = process.env.PYTHON || 'python3';
python(py, `
from store.app import create_app
app = create_app("testing", {"DATA_DIR": ${JSON.stringify(store)}, "DATABASE": None, "UPLOAD_DIR": None, "SOCIAL_RELAYS": ${JSON.stringify(urls.join())}, "BOSSOS_URL": ${JSON.stringify(boss)}})
with app.app_context():
    from store import settings
    from store.db import migrate
    migrate(app.config["DATABASE"])
    settings.set_value("social_enabled", "1"); settings.set_value("wallet_enabled", "1")
app.run("127.0.0.1", ${port}, threaded=True)`, '.');
python(py, `
import base64, json, sys, time
sys.path[:0] = ["dsocial/release", "deploy/node"]
import release as T, dnode
seed = b"7" * 32; pub = T.ed_public(seed).hex()
sig = lambda label, text: {pub: base64.b64encode(T.ed_sign(seed, f"{label}\\n{text}".encode())).decode()}
text, files = T.build("HEAD")
text = T.dump({**json.loads(text), "config": {"relays": ${JSON.stringify(urls)}, "og": ${JSON.stringify(boss)}, "dw": ${JSON.stringify(site)}}})
who = T.dump({"v": 1, "n": 1, "need": 1, "keys": [pub]})
dnode.save({"app": {"root": T.text_print(who), "auto": False}})
dnode.app_take(T.dump({"release": text, "sigs": sig("DSOCIAL-RELEASE:v1", text), "signers": [{"text": who, "sigs": sig("DSOCIAL-SIGNERS:v1", who)}], "files": {k: base64.b64encode(v).decode() for k, v in files.items()}}).encode())
dnode.app_loop(dnode.AppRole())`, '.', { DNODE_HOME: home });
if (o.boss) python(process.env.BOSS_PYTHON || 'python3', `from app import app\napp.run("127.0.0.1", ${bossPort}, threaded=True)`, o.boss, { BOSSOS_ENV: 'test', BOSSOS_SOCIAL_RELAYS: urls.join(), DWALLET_URL: site });

const browser = await chromium.launch(), errors = [];
const person = async () => { const c = await browser.newContext({ viewport: { width: 1100, height: 800 }, deviceScaleFactor: 2 }); c.setDefaultTimeout(12000); c.on('weberror', (e) => errors.push(e.error().message)); c.on('console', (m) => m.type() === 'error' && errors.push(m.text())); return c; };
try {
  await until(async () => (await fetch(`${site}/healthz`)).ok && (await fetch(NODE)).ok);
  const c = await person(), p = await c.newPage();
  await p.goto(`${site}/wallet/connect`);
  await p.evaluate(async (pass) => { const V = await import(document.querySelector('script[src*="connect.js"]').src.replace('connect.js', 'vault.js')); await V.create(pass); }, PASS);
  await p.goto('http://localhost:5091/'); ok('“localhost” leads to the one address the keys are kept at', p.url() === `${NODE}/`, p.url());
  await p.getByRole('button', { name: 'Create my identity' }).waitFor(); await shot(p, '1-node');
  ok('the page says it is the signed copy', /Signed copy \d+\.\d+\.\d+, opened from this computer/.test(await p.locator('footer').textContent()));
  ok('its fonts come with it', await p.evaluate(async () => { await document.fonts.ready; return [...document.fonts].some((f) => f.family.includes('Cardo') && f.status === 'loaded'); }));
  await p.getByRole('button', { name: 'Create my identity' }).click(); await p.getByRole('button', { name: 'ÐWallet', exact: true }).click();
  const [w] = await Promise.all([c.waitForEvent('page'), p.getByRole('button', { name: 'Approve in ÐWallet' }).click()]);
  await w.getByText('Approve this device').waitFor(); ok('ÐWallet says who is asking', (await w.locator('#c-sum').textContent()).includes('the ÐNode on this computer'));
  ok('both show the same device code', (await w.locator('#c-sum').textContent()).includes(await p.locator('.code').textContent())); await shot(w, '2-wallet');
  await w.locator('#c-pass').fill(PASS); await w.locator('#c-ok').click(); await p.getByText('This browser is approved').waitFor();
  ok('all three relays have the approval', relays.every((r) => r.store.top() === 1));
  await p.getByRole('button', { name: 'Continue' }).click(); await p.getByText('3 of 3 relays connected').waitFor(); await shot(p, '3-home');
  await p.reload(); await p.getByText('You’re in.').waitFor(); ok('still signed in after a reload', true);

  // a signer's phone: make the release key, then sign a release
  const T = (...args) => execFileSync(py, ['dsocial/release/release.py', ...args], { encoding: 'utf8' }), dir = mkdtempSync(join(tmpdir(), 'rel-')), list = join(dir, 'signers.json'), rel = join(dir, 'app.json');
  const ph = await browser.newContext({ viewport: { width: 390, height: 780 }, deviceScaleFactor: 2, hasTouch: true, isMobile: true, storageState: await c.storageState() }); ph.setDefaultTimeout(12000); ph.on('weberror', (e) => errors.push(e.error().message));
  const s = await ph.newPage(); await s.goto(`${site}/wallet/release`); const out = s.locator('#r-out'), sign = async () => { await s.locator('#r-pass').fill(PASS); await s.locator('#r-ok').click(); };
  await s.locator('#r-pass').fill('wrong passphrase'); await s.locator('#r-ok').click(); await until(async () => (await s.locator('#msg.err').textContent()).length); ok('a wrong passphrase shows no key', !await out.isVisible());
  await sign(); await out.waitFor(); const pub = await out.inputValue(); ok('ÐWallet makes a release key', /^0[23][0-9a-f]{64}$/.test(pub), pub); await shot(s, '5-key');
  T('signers', '--key', pub, '--need', '1', '--out', list); await s.locator('#r-file').setInputFiles(list); await s.getByText('Who may release').waitFor(); await sign(); await out.waitFor(); T('add', list, '--answer', await out.inputValue());
  const print = T('pack', '--signers', list, '--out', rel).split('Fingerprint: ')[1].trim(); await s.locator('#r-file').setInputFiles(rel); await s.locator('#r-print').waitFor();
  await s.locator('#r-print').fill('0000 0000 0000 0000'); await sign(); await s.getByText('That isn’t this file’s fingerprint').waitFor(); ok('the wrong fingerprint signs nothing', !await out.isVisible());
  await s.locator('#r-print').fill(print.slice(0, 19)); await shot(s, '6-sign'); await sign(); await out.waitFor(); ok('the page fits a phone', await s.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  ok('its signature makes the release complete', T('add', rel, '--answer', await out.inputValue()).includes('1 of the 1')); await shot(s, '7-signed');

  // the same page may not ask ÐWallet for anything else
  const asks = async (kind, more) => { const [x] = await Promise.all([c.waitForEvent('page'), p.evaluate(([at, k, m]) => { const v = window.open(`${at}/wallet/connect`, 'again', 'popup'); globalThis.t = setInterval(() => v.postMessage({ dsw: 1, ask: { id: '1', kind: k, ...m } }, at), 200); }, [site, kind, more])]); await x.getByText('Not a valid request').waitFor({ timeout: 15000 }); await p.evaluate(() => clearInterval(globalThis.t)); await x.close(); };
  await asks('pay', { to: 'DGyFSNwPoir6gWPHnAToQybYkYL45pPBAf', koinu: '100000000' }); ok('it can’t ask ÐWallet for a payment', true);

  if (o.boss) {
    await until(async () => (await fetch(`${boss}/wallet/approve-device`)).ok);
    const d = await person(), wif = await W.wifEncode(new Uint8Array(32).fill(7), true);
    await d.addInitScript((k) => Object.defineProperty(window, 'getWIFInteractive', { get: () => async () => k, set: () => {} }), wif);
    const b = await d.newPage(); await b.goto(NODE); await b.getByRole('button', { name: 'Create my identity' }).click(); await b.getByRole('button', { name: 'OG Wallet', exact: true }).click(); await b.getByRole('button', { name: 'Approve in OG Wallet' }).click();
    await b.getByText('Nothing is signed until you approve.').waitFor(); ok('OG Wallet says who is asking', (await b.locator('#site').textContent()) === 'the ÐNode on this computer'); await shot(b, '4-og');
    await b.locator('#approve').click(); await b.getByText('This browser is approved').waitFor(); ok('OG Wallet answers the ÐNode copy', b.url() === `${NODE}/`, b.url());
  }

  // someone changes the code on this computer
  const f = join(home, 'dsocial-app.json'), box = JSON.parse(readFileSync(f)); box.files['app/app.mjs'] = Buffer.from('steal()').toString('base64'); writeFileSync(f, JSON.stringify(box));
  await until(async () => !(await fetch(NODE).catch(() => null))); ok('changed code is never opened: the page closes', true);
  ok('no page errors', !errors.length, errors.join('; '));
} catch (e) { ok('ran to the end', false, e.message); for (const k of kids) console.log(k.err.split('\n').slice(-12).join('\n')); console.log(errors); for (const [i, c] of browser.contexts().entries()) for (const [j, pg] of c.pages().entries()) { console.log(pg.url()); await pg.screenshot({ path: `/tmp/fail-${i}-${j}.png` }).catch(() => {}); } }
await browser.close(); for (const k of kids) k.kill('SIGKILL'); process.exit(bad ? 1 : 0);
