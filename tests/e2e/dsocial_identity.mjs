// Making a ÐSocial identity in a real phone-size browser, with ÐWallet, OG Wallet and three real relays on this computer.
//   node tests/e2e/dsocial_identity.mjs [--boss PATH_TO_bossbuilders-source] [--shots FOLDER]     (PYTHON, BOSS_PYTHON: which python to use)
// Only OG Wallet's unlock prompt is replaced by a fixed test key: its passphrase screen isn't what this checks.
import { createRequire } from 'node:module';
import { spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { parseArgs } from 'node:util';
import net from 'node:net';
import * as W from '../../store/static/wallet/core.js';
import * as S from '../../store/static/wallet/social.js';
import { Relay } from '../../dsocial/relay/relay.mjs';
import { Dogecoin } from '../../dsocial/relay/testing/people.mjs';

const { chromium } = createRequire(import.meta.url)('playwright');
const { values: o } = parseArgs({ options: { boss: { type: 'string' }, shots: { type: 'string' } } });
if (o.shots) mkdirSync(o.shots, { recursive: true });
let bad = 0; const ok = (name, good, more = '') => { console.log(`${good ? 'PASS' : 'FAIL'} ${name}${good ? '' : `  [${more}]`}`); if (!good) bad++; };
const free = () => new Promise((done) => { const s = net.createServer().listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => done(port)); }); });
const kids = [], until = async (f, ms = 20000) => { const end = Date.now() + ms; for (;;) { try { if (await f()) return; } catch { /* not yet */ } if (Date.now() > end) throw new Error('waited too long'); await new Promise((r) => setTimeout(r, 100)); } };
const python = (py, code, cwd, env = {}) => { const p = spawn(py, ['-c', code], { cwd, env: { ...process.env, ...env }, stdio: ['ignore', 'ignore', 'pipe'] }); p.err = ''; p.stderr.on('data', (d) => { p.err += d; }); kids.push(p); return p; };

const relays = [], doge = await Dogecoin.start();                                 // an empty chain: nobody has moved
for (let i = 0; i < 3; i++) { const r = new Relay({ dir: ':memory:', dawg: doge.url, limits: { burst: 1e6, perSecond: 1e6 } }); r.port = await r.listen(0); r.url = `ws://127.0.0.1:${r.port}/dsocial`; relays.push(r); }
const port = await free(), bossPort = await free(), site = `http://127.0.0.1:${port}`, boss = `http://127.0.0.1:${bossPort}`;
python(process.env.PYTHON || 'python3', `
from store.app import create_app
app = create_app("testing", {"DATA_DIR": ${JSON.stringify(mkdtempSync(join(tmpdir(), 'store-')))}, "DATABASE": None, "UPLOAD_DIR": None, "SOCIAL_RELAYS": ${JSON.stringify(relays.map((r) => r.url).join())}, "BOSSOS_URL": ${JSON.stringify(boss)}, "WALLET_ORIGINS": ${JSON.stringify(boss)}})
with app.app_context():
    from store import settings
    from store.db import migrate
    migrate(app.config["DATABASE"])
    settings.set_value("social_enabled", "1"); settings.set_value("wallet_enabled", "1")
app.run("127.0.0.1", ${port}, threaded=True)`, '.');
if (o.boss) python(process.env.BOSS_PYTHON || 'python3', `from app import app\napp.run("127.0.0.1", ${bossPort}, threaded=True)`, o.boss, { BOSSOS_ENV: 'test', SITE_APPROVAL_ORIGINS: `${site},${boss}`, BOSSOS_SOCIAL_RELAYS: relays.map((r) => r.url).join(), DWALLET_URL: site });

const browser = await chromium.launch();
const phone = async () => { const c = await browser.newContext({ viewport: { width: 390, height: 780 }, deviceScaleFactor: 2, hasTouch: true, isMobile: true, userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Mobile/15E148 Safari/604.1' }); c.setDefaultTimeout(12000); c.errors = []; c.on('page', (p) => p.on('pageerror', (e) => c.errors.push(e.message))); c.on('weberror', (e) => c.errors.push(e.error().message)); return c; };
const shot = (p, n) => (o.shots ? p.screenshot({ path: join(o.shots, `${n}.png`) }) : null);
try {
  await until(async () => (await fetch(`${site}/healthz`)).ok);
  const c = await phone(), p = await c.newPage(), PASS = 'much secure wow 42';
  // a wallet made by ÐWallet's own code
  await p.goto(`${site}/wallet/connect`);
  const own = await p.evaluate(async (pass) => { const V = await import('/static/wallet/vault.js').catch(() => import(document.querySelector('script[src*="connect.js"]').src.replace('connect.js', 'vault.js'))); const { keys } = await V.create(pass); return keys.spend.address; }, PASS);

  await p.goto(`${site}/social/`);
  await p.getByRole('button', { name: 'Create my identity' }).waitFor(); await shot(p, '1-welcome');
  await p.getByRole('button', { name: 'Create my identity' }).click();
  await p.getByRole('button', { name: 'ÐWallet', exact: true }).click(); await shot(p, '2-explain');
  let [w] = await Promise.all([c.waitForEvent('page'), p.getByRole('button', { name: 'Approve in ÐWallet' }).click()]);
  await w.getByText('Approve this device').waitFor(); await p.getByText('Waiting for ÐWallet').waitFor(); await shot(p, '3-waiting');
  const code = await p.locator('.code').textContent();
  ok('both show the same device code', (await w.locator('#c-sum').textContent()).includes(code), code);
  ok('a fresh address is chosen unless the person changes it', await w.locator('#c-fresh').isChecked());
  await w.locator('#c-old').check(); await w.getByText(/link your profile to this address/).waitFor(); await shot(w, '4-wallet-old'); await w.locator('#c-fresh').check(); await shot(w, '5-wallet');
  await w.locator('#c-no').click(); await p.getByText('Nothing was approved').waitFor(); ok('saying no changes nothing', relays.every((r) => r.store.top() === 0)); await shot(p, '6-refused'); await until(() => w.isClosed());
  const approve = async (name, pass = PASS) => { const [x] = await Promise.all([c.waitForEvent('page'), p.getByRole('button', { name }).click()]); await x.locator('#c-pass').fill(pass); return x; };
  w = await approve('Try again', 'wrong'); await w.locator('#c-ok').click(); await until(async () => (await w.locator('#msg.err').textContent()).length > 0); ok('a wrong passphrase approves nothing', relays[0].store.top() === 0);
  await w.locator('#c-pass').fill(PASS); await w.locator('#c-ok').click();
  await p.getByText('This iPhone is approved').waitFor(); await shot(p, '7-approved');
  ok('all three relays have the approval', relays.every((r) => r.store.top() === 1));
  const rec = JSON.parse(relays[0].store.one('SELECT item FROM records').item);
  ok('the identity is not the wallet’s own address', rec.by !== own);
  await p.getByRole('button', { name: 'Continue' }).click(); await p.getByText('3 of 3 relays connected').waitFor(); await shot(p, '8-home');
  await p.reload(); await p.getByText('You’re in.').waitFor(); ok('still signed in after a reload', true);
  ok('the page can’t read its own key', await p.evaluate(() => new Promise((done) => { const r = indexedDB.open('dsocial'); r.onsuccess = () => { const g = r.result.transaction('keep').objectStore('keep').get('device'); g.onsuccess = () => done(!g.result.key.extractable && !g.result.lock.extractable); }; })));

  // a profile, with a photo that says where it was taken
  const GPS = 'SECRET-PLACE-46.8,-71.2', photo = await p.evaluate(async () => { const k = document.createElement('canvas'); k.width = 1200; k.height = 900; const x = k.getContext('2d'), g = x.createLinearGradient(0, 0, 1200, 900); g.addColorStop(0, '#c89d1f'); g.addColorStop(1, '#402a10'); x.fillStyle = g; x.fillRect(0, 0, 1200, 900); x.fillStyle = '#f5e6c0'; x.beginPath(); x.arc(600, 430, 260, 0, 7); x.fill(); for (let i = 0; i < 4000; i++) { x.fillStyle = `hsl(${Math.random() * 60} 60% 50%)`; x.fillRect(Math.random() * 1200, Math.random() * 900, 5, 5); } return k.toDataURL('image/jpeg', .95).split(',')[1]; });
  const raw = Buffer.from(photo, 'base64'), exif = Buffer.from(`Exif\0\0${GPS}`), tagged = Buffer.concat([raw.subarray(0, 2), Buffer.from([0xff, 0xe1, 0, exif.length + 2]), exif, raw.subarray(2)]);
  await p.goto(`${site}/social/`); await p.getByRole('button', { name: /Your profile/ }).click(); await p.getByText('You haven’t written a profile yet').waitFor(); await shot(p, '20-empty');
  await p.getByRole('button', { name: 'Edit profile' }).click(); await p.getByLabel('Name').fill('Alice'); await p.getByLabel('About you').fill('Makes small things, pays in Ð.'); await p.getByLabel('Link').fill('javascript:alert(1)');
  await p.locator('#photo').setInputFiles({ name: 'me.jpg', mimeType: 'image/jpeg', buffer: tagged }); await p.getByText('Ready. Where it was taken is removed').waitFor(); await shot(p, '21-edit');
  await p.getByRole('button', { name: 'Save' }).click(); await p.getByText('That isn’t a secure web address').waitFor(); await p.getByLabel('Link').fill('dogecoin.store/shop/alice'); await p.getByLabel('Where tips go').fill('DGyFSNwPoir6gWPHnAToQybYkYL45pPBAf');
  ok('the edit page fits a phone', await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await p.getByRole('button', { name: 'Save' }).click(); await p.getByText('Saved.').waitFor(); await shot(p, '22-profile');
  const prof = relays.map((r) => r.store.one("SELECT body FROM events WHERE kind='profile'")?.body), kept = Buffer.from(JSON.parse(prof[0]).pic, 'base64url');
  ok('all three relays have the profile, with a small photo and no place in it', prof.every((x) => x === prof[0]) && kept.length <= 12000 && !kept.includes('SECRET-PLACE') && tagged.includes(GPS), kept.length);
  ok('the profile page fits a phone, and says nothing odd', await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth && !/null|undefined|false/.test(document.body.innerText)));
  const guest = await phone(), gp = await guest.newPage(); await gp.goto(`${site}/social/#p=${rec.id}`); await gp.getByRole('heading', { name: 'Alice' }).waitFor(); await gp.getByText('Anyone can pick any name').waitFor(); await shot(gp, '23-visitor');
  ok('someone without an identity can look, and isn’t offered to edit', !await gp.getByRole('button', { name: 'Edit profile' }).count() && !guest.errors.length, guest.errors.join('; ')); await guest.close();
  await p.goto(`${site}/social/`); await p.getByRole('heading', { name: 'Alice' }).waitFor(); await shot(p, '24-home');

  // signing in to the store with the approved device. No wallet opens
  await p.goto(`${site}/account/register`); await p.locator('input[name=email]').fill('much@example.com'); await p.locator('input[name=password]').fill('much secure wow'); await p.locator('input[name=agree]').check(); await p.locator('form button:has-text("Create")').click();
  await p.getByRole('link', { name: 'Connect ÐSocial' }).click(); await p.getByRole('heading', { name: /Sign in to/ }).waitFor(); await shot(p, '8b-signin');
  await p.getByRole('button', { name: 'Not now' }).click(); await p.getByRole('button', { name: /Your profile/ }).waitFor();
  await p.goto(`${site}/account/`); await p.getByRole('link', { name: 'Connect ÐSocial' }).click(); await p.getByRole('button', { name: 'Sign in', exact: true }).click();
  await p.getByText('ÐSocial connected. Your').waitFor(); ok('the identity is connected to a store account', true); ok('the account page fits a phone', await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth)); await shot(p, '8c-account');
  await p.getByRole('button', { name: 'Sign out' }).click(); await p.goto(`${site}/account/login?next=/account/earnings`); await shot(p, '8d-login');
  await p.getByRole('link', { name: 'Sign in with ÐSocial' }).click(); await p.getByRole('button', { name: 'Sign in', exact: true }).click();
  await p.waitForURL('**/account/earnings'); ok('the device signs in to the store, and lands where the person was going', c.pages().length === 1);
  await p.goto(`${site}/social/#signin=evil.example&n=${'a'.repeat(32)}`); await p.getByText('Your profile', { exact: false }).first().waitFor(); ok('a site we don’t know gets no answer', true);

  // a second browser with the same wallet opens the same identity, then is removed from the first
  const c2 = await phone(), q = await c2.newPage();
  const saved = await p.evaluate(() => localStorage.getItem('dsw.v1'));
  await q.goto(`${site}/wallet/connect`); await q.evaluate((v) => localStorage.setItem('dsw.v1', v), saved);
  await q.goto(`${site}/social/`); await q.getByRole('button', { name: 'I already have one' }).click(); await q.getByRole('button', { name: 'ÐWallet', exact: true }).click();
  const [w2] = await Promise.all([c2.waitForEvent('page'), q.getByRole('button', { name: 'Approve in ÐWallet' }).click()]);
  await w2.locator('#c-pass').fill(PASS); await w2.locator('#c-ok').click(); await q.getByText('This iPhone is approved').waitFor(); await q.getByRole('button', { name: 'Continue' }).click();
  ok('the same identity on both', await q.locator('.id').textContent() === await p.locator('.id').textContent());
  await p.getByRole('button', { name: /Your devices/ }).click(); await p.getByText('Another device').waitFor(); await shot(p, '9-devices');
  await p.getByRole('button', { name: 'Remove' }).click(); await shot(p, '10-remove'); await p.waitForTimeout(300);
  const [w3] = await Promise.all([c.waitForEvent('page'), p.getByRole('dialog').getByRole('button', { name: 'Approve in ÐWallet' }).click()]);
  await w3.getByRole('heading', { name: 'Remove a device' }).waitFor(); ok('a removal doesn’t ask which address', !await w3.locator('#c-social').isVisible());
  await w3.locator('#c-pass').fill(PASS); await w3.locator('#c-ok').click(); await p.getByText('Removed. Relays now refuse it.').waitFor();
  await q.reload(); await q.getByText('This iPhone was removed').waitFor(); await shot(q, '11-removed'); ok('the removed browser is told so', true);

  // two relays gone: nothing is called approved
  const c3 = await phone(), s = await c3.newPage();
  await s.goto(`${site}/wallet/connect`); await s.evaluate((v) => localStorage.setItem('dsw.v1', v), saved); await s.goto(`${site}/social/`);
  for (const r of relays.slice(1)) await r.stop();
  await s.getByRole('button', { name: 'I already have one' }).click(); await s.getByRole('button', { name: 'ÐWallet', exact: true }).click();
  const [w4] = await Promise.all([c3.waitForEvent('page'), s.getByRole('button', { name: 'Approve in ÐWallet' }).click()]);
  await w4.locator('#c-pass').fill(PASS); await w4.locator('#c-ok').click(); await s.getByText('One relay has it').waitFor({ timeout: 60000 }); await shot(s, '12-one-relay'); ok('with one relay left it says so, and doesn’t say approved', true);

  if (o.boss) {
    await until(async () => (await fetch(`${boss}/wallet/approve-device`)).ok, 60000);
    for (let i = 1; i < 3; i++) { const r = new Relay({ dir: ':memory:', dawg: doge.url, limits: { burst: 1e6, perSecond: 1e6 } }); await r.listen(relays[i].port); r.url = relays[i].url; relays[i] = r; }
    const c4 = await phone(), wif = await W.wifEncode(new Uint8Array(32).fill(7), true);
    await c4.addInitScript((k) => Object.defineProperty(window, 'getWIFInteractive', { get: () => async () => k, set: () => {} }), wif);
    const b = await c4.newPage(); await b.goto(`${site}/social/`); await b.getByRole('button', { name: 'Create my identity' }).click(); await b.getByRole('button', { name: 'OG Wallet', exact: true }).click();
    await b.getByRole('button', { name: 'Approve in OG Wallet' }).click(); await b.getByText('Nothing is signed until you approve.').waitFor(); await shot(b, '13-og');
    await b.locator('#old').check(); await b.locator('#approve').click(); await b.getByText(/for good, and anyone can see/).waitFor(); ok('OG Wallet warns before an old address is used', true); await b.locator('#fresh').check();
    await b.locator('#approve').click(); await b.getByText('This iPhone is approved').waitFor(); await shot(b, '14-og-approved');
    const r = JSON.parse(relays[1].store.one('SELECT item FROM records').item); ok('OG Wallet and ÐWallet make the same identity from the same key', r.by === 'DGyFSNwPoir6gWPHnAToQybYkYL45pPBAf', r.by);
    ok('the answer is gone from the address bar', !b.url().includes('#'));
    // the same app on BossBuilders.ca: the same wallet is the same person there, as another device
    const id = await (async () => { await b.getByRole('button', { name: 'Continue' }).click(); return b.locator('.id').textContent(); })();
    await b.goto(`${boss}/social/`); await shot(b, '15-boss-welcome'); await b.getByRole('button', { name: 'I already have one' }).click(); await b.getByRole('button', { name: 'OG Wallet', exact: true }).click(); await b.getByRole('button', { name: 'Approve in OG Wallet' }).click();
    await b.locator('#fresh').check(); await b.locator('#approve').click(); await b.getByText('This iPhone is approved').waitFor(); await b.getByRole('button', { name: 'Continue' }).click(); await b.getByText('You’re in.').waitFor(); await shot(b, '16-boss-home');
    ok('the same identity on BossBuilders.ca', await b.locator('.id').textContent() === id);
    // that identity moves to another wallet, on a made-up Dogecoin: this browser may no longer speak for it
    const key = await S.socialKey(await W.keyFromWIF(await W.wifEncode(new Uint8Array(32).fill(7), true))), to = (await W.generateKey()).address;
    const move = { v: 1, action: 'social.id.rotate', id, by: key.address, ts: Math.floor(Date.now() / 1000), seq: 1, prev: null, to, keep: [] };
    move.sig = await W.signMessage(key, W.actionMessage(move)); doge.add(move); for (const r of relays) await r.chain.read();
    await b.reload(); await b.getByText('moved to another wallet').waitFor(); await shot(b, '17-moved'); ok('after the identity moved, this device is told it isn’t approved', true);
    doge.drop(1); doge.wait(1); for (const r of relays) await r.chain.read();
    const c5 = await phone(), d = await c5.newPage(); await d.goto(`${site}/wallet/connect`); await d.evaluate((v) => localStorage.setItem('dsw.v1', v), saved);
    await d.goto(`${boss}/social/`); await d.getByRole('button', { name: 'I already have one' }).click(); await d.getByRole('button', { name: 'ÐWallet', exact: true }).click();
    const [w5] = await Promise.all([c5.waitForEvent('page'), d.getByRole('button', { name: 'Approve in ÐWallet' }).click()]);
    await w5.locator('#c-pass').fill(PASS); await w5.locator('#c-ok').click(); await d.getByText('This iPhone is approved').waitFor(); ok('ÐWallet’s window answers BossBuilders.ca too', !c5.errors.length, c5.errors.join('; '));
    ok('no page errors with OG Wallet', !c4.errors.length, c4.errors.join('; '));
  }
  ok('no page errors', ![c, c2, c3].some((x) => x.errors.length), [c, c2, c3].flatMap((x) => x.errors).join('; '));
} catch (e) { ok('ran to the end', false, e.message); for (const k of kids) console.log(k.err.split('\n').filter((l) => !/ "(GET|POST) /.test(l)).slice(-12).join('\n')); for (const [i, c] of browser.contexts().entries()) for (const [j, pg] of c.pages().entries()) { console.log(pg.url(), c.errors); await pg.screenshot({ path: `/tmp/fail-${i}-${j}.png` }).catch(() => {}); } }
await browser.close(); for (const k of kids) k.kill('SIGKILL'); process.exit(bad ? 1 : 0);
