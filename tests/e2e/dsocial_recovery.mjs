// Choosing recovery helpers, moving an identity and bringing it back, in real phone-size browsers with both wallets.
//   node tests/e2e/dsocial_recovery.mjs --boss PATH_TO_bossbuilders-source [--shots FOLDER]     (PYTHON, BOSS_PYTHON: which python to use)
// Real: the app, both wallets' signing and transactions, the store's checks on them, three relays. Made up: the coins, the blocks, and
// OG Wallet's unlock prompt.
import { createRequire } from 'node:module';
import { spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { parseArgs } from 'node:util';
import net from 'node:net';
import * as W from '../../store/static/wallet/core.js';
import { Relay } from '../../dsocial/relay/relay.mjs';
import { Dogecoin } from '../../dsocial/relay/testing/people.mjs';
import { FIRST_RECORD } from '../../dsocial/client/chain.mjs';

const { chromium } = createRequire(import.meta.url)('playwright');
const { values: o } = parseArgs({ options: { boss: { type: 'string' }, shots: { type: 'string' } } });
if (!o.boss) { console.error('--boss is needed'); process.exit(2); }
if (o.shots) mkdirSync(o.shots, { recursive: true });
let bad = 0; const ok = (name, good, more = '') => { console.log(`${good ? 'PASS' : 'FAIL'} ${name}${good ? '' : `  [${more}]`}`); if (!good) bad++; };
const free = () => new Promise((done) => { const s = net.createServer().listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => done(port)); }); });
const kids = [], until = async (f, ms = 60000) => { const end = Date.now() + ms; for (;;) { try { if (await f()) return; } catch { /* not yet */ } if (Date.now() > end) throw new Error('waited too long'); await new Promise((r) => setTimeout(r, 100)); } };
const python = (py, code, cwd, env = {}) => { const p = spawn(py, ['-c', code], { cwd, env: { ...process.env, ...env }, stdio: ['ignore', 'ignore', 'pipe'] }); p.err = ''; p.stderr.on('data', (d) => { p.err += d; }); kids.push(p); };

const relays = [], doge = await Dogecoin.start(null, FIRST_RECORD - 2);            // two blocks too early
for (let i = 0; i < 3; i++) { const r = new Relay({ dir: ':memory:', dawg: doge.url, limits: { burst: 1e6, perSecond: 1e6 } }); r.port = await r.listen(0); r.url = `ws://127.0.0.1:${r.port}/dsocial`; relays.push(r); }
const read = async () => { for (const r of relays) await r.chain.read(); };
const port = await free(), bossPort = await free(), site = `http://127.0.0.1:${port}`, boss = `http://127.0.0.1:${bossPort}`;
python(process.env.PYTHON || 'python3', `
from store.app import create_app
app = create_app("testing", {"DATA_DIR": ${JSON.stringify(mkdtempSync(join(tmpdir(), 'store-')))}, "DATABASE": None, "UPLOAD_DIR": None, "SOCIAL_RELAYS": ${JSON.stringify(relays.map((r) => r.url).join())}, "BOSSOS_URL": ${JSON.stringify(boss)}, "WALLET_ORIGINS": ${JSON.stringify(boss)}})
with app.app_context():
    from store import settings
    from store.db import migrate
    migrate(app.config["DATABASE"])
    for k, v in {"social_enabled": "1", "wallet_enabled": "1", "fee_address": "DGyFSNwPoir6gWPHnAToQybYkYL45pPBAf", "inscribe_30_doge": "1.5"}.items(): settings.set_value(k, v)
app.run("127.0.0.1", ${port}, threaded=True)`, '.');
python(process.env.BOSS_PYTHON || 'python3', `from app import app\napp.run("127.0.0.1", ${bossPort}, threaded=True)`, o.boss, { BOSSOS_ENV: 'test', SITE_APPROVAL_ORIGINS: `${site},${boss}`, BOSSOS_SOCIAL_RELAYS: relays.map((r) => r.url).join(), DWALLET_URL: site });

// a made-up Dogecoin: every wallet has one coin, and what was sent waits for the test to put it in a block
let sent = []; const block = async () => { const { data } = W.readInscription(sent); sent = []; doge.add(new TextDecoder().decode(data).slice('{"p":"dsocial","rec":'.length, -1)); await read(); };
const coin = (more) => ({ txid: [...crypto.getRandomValues(new Uint8Array(32))].map((b) => b.toString(16).padStart(2, '0')).join(''), vout: 0, confirmations: 20, inscriptions: false, dunes: false, ...more });
const browser = await chromium.launch(), all = [];
async function phone() {
  const c = await browser.newContext({ viewport: { width: 390, height: 780 }, deviceScaleFactor: 2, hasTouch: true, isMobile: true, permissions: ['clipboard-read', 'clipboard-write'], userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Mobile/15E148 Safari/604.1' });
  c.setDefaultTimeout(12000); c.errors = []; c.on('page', (p) => p.on('pageerror', (e) => c.errors.push(e.message))); c.on('weberror', (e) => c.errors.push(e.error().message)); all.push(c);
  const json = (r, body) => r.fulfill({ contentType: 'application/json', body: JSON.stringify(body) });
  await c.route('**/wallet/api/coins*', (r) => json(r, { ok: true, coins: [coin({ koinu: '900000000' })], limits: {}, sent_today: '0' }));
  await c.route('**/wallet/api/inscribe', async (r) => { const a = await r.fetch(); if (a.ok()) sent = r.request().postDataJSON().hexes; await r.fulfill({ response: a }); });      // the store checks it for real
  await c.route('**/api/tx/utxos*', (r) => json(r, { ok: true, utxos: [coin({ value_sats: '900000000' })] }));
  await c.route('**/api/tx/broadcast', (r) => { sent.push(r.request().postDataJSON().hex); return json(r, { ok: true, txid: 'x' }); });
  return c;
}
let shots = 0;
const shot = async (p, n) => { ok(`${n}: fits a phone, and says nothing odd`, await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth && !/null|undefined|NaN|\[object|false/.test(document.body.innerText)), (await p.locator('body').innerText()).slice(0, 300)); if (o.shots) await p.screenshot({ path: join(o.shots, `${String(++shots).padStart(2, '0')}-${n}.png`), fullPage: true }); };
const PASS = 'much secure wow 42', tap = (p, name) => p.getByRole('button', { name }).click(), head = (p, name) => p.getByRole('heading', { name }).waitFor();
/** In ÐWallet: one more wallet on this phone, in use from now on. */
const newWallet = async (c, name) => { const p = await c.newPage(); await p.goto(`${site}/wallet/connect`); const a = await p.evaluate(async ([pass, n]) => { const V = await import(document.querySelector('script[src*="connect.js"]').src.replace('connect.js', 'vault.js')); await V.create(pass, null, { asNew: true, name: n }); return { id: V.account().id, address: V.account().v.spend.address }; }, [PASS, name]); await p.close(); return a; };
const useWallet = async (c, id) => { const p = await c.newPage(); await p.goto(`${site}/wallet/connect`); await p.evaluate(async (x) => (await import(document.querySelector('script[src*="connect.js"]').src.replace('connect.js', 'vault.js'))).useAccount(x), id); await p.close(); };
/** Taps a button that opens ÐWallet, and approves there. */
async function dw(c, p, button, title, name = '') {
  await until(() => c.pages().every((x) => !x.url().includes('/wallet/connect')));      // the last one closes by itself
  const [w] = await Promise.all([c.waitForEvent('page'), button.click()]);
  await head(w, title); if (name) await shot(w, name);
  await w.locator('#c-pass').fill(PASS); await w.locator('#c-ok').click(); return w;
}
const button = (p, name) => p.getByRole('button', { name, exact: typeof name === 'string' });
async function join_(c, p) { await p.goto(`${site}/social/`); await tap(p, 'Create my identity'); await button(p, 'ÐWallet').click(); await dw(c, p, button(p, 'Approve in ÐWallet'), 'Approve this device'); await p.getByText('This iPhone is approved').waitFor(); await tap(p, 'Continue'); await p.getByText('3 of 3 relays').waitFor(); return p.locator('.id').textContent(); }

try {
  await until(async () => (await fetch(`${site}/healthz`)).ok); await until(async () => (await fetch(`${boss}/wallet/approve-device`)).ok);
  const a = await phone(), p = await a.newPage(), old = await newWallet(a, 'Old wallet'), id = await join_(a, p);
  await tap(p, /Your profile/); await tap(p, 'Edit profile'); await p.getByLabel('Name').fill('Alice'); await tap(p, 'Save'); await p.getByText('Saved.').waitFor(); await button(p, 'Back').click();

  // helpers: a friend with ÐWallet, a friend with OG Wallet, and a spare
  await tap(p, /Recovery helpers/); await p.getByText('Nobody can bring you back yet').waitFor(); await p.getByText('This starts at Dogecoin block').waitFor(); ok('before the first block that counts, nobody can pay for nothing', await button(p, /People I trust/).isDisabled()); await shot(p, 'too-early');
  doge.wait(2); await read(); await button(p, 'Back').click(); await tap(p, /Recovery helpers/); await until(() => button(p, /People I trust/).isEnabled()); await shot(p, 'helpers-none'); await tap(p, /People I trust/);
  const friend = await phone(), fw = await newWallet(friend, 'Friend'), wif = await W.wifEncode(new Uint8Array(32).fill(7), true), og = (await W.keyFromWIF(wif)).address, spare = (await W.generateKey()).address;
  const add = async (x, n) => { await p.getByLabel('Their Dogecoin address').fill(x); await p.getByLabel('A name, just for you').fill(n); await tap(p, 'Add'); };
  await add(fw.address.slice(0, -1) + 'x', 'Typo'); await p.getByText('That isn’t a Dogecoin address').waitFor(); await add(JSON.parse(relays[0].store.one('SELECT item FROM records').item).by, 'Me'); await p.getByText('this identity’s own wallet').waitFor();
  await add(fw.address, 'Jonas'); await add(fw.address, 'Jonas again'); await p.getByText('already in your list').waitFor(); await add(og, 'Mira'); await add(spare, 'Noor'); await p.getByText('One of them can lose a wallet').waitFor(); await shot(p, 'helpers-pick');
  await tap(p, 'Continue'); await p.getByRole('dialog').getByText('Any 2 of them together').waitFor(); await p.waitForTimeout(300); await shot(p, 'helpers-ask');
  await dw(a, p, button(p, 'Sign in ÐWallet'), 'Choose who can bring you back', 'dwallet-helpers'); await p.getByText('Waiting for Dogecoin').waitFor(); await shot(p, 'helpers-chain');
  await tap(p, 'Close'); await tap(p, /Waiting for Dogecoin/); await p.getByText('It is sent, not done').waitFor(); ok('sent isn’t called done', true); await block();
  await p.reload(); await tap(p, /Waiting for Dogecoin/); await p.getByText('Your helpers are set').waitFor(); await shot(p, 'helpers-landed'); await tap(p, 'Done'); await p.getByText('2 of 3 can bring you back').waitFor(); await p.getByText('Mira').waitFor(); await shot(p, 'helpers-set');

  // moving to a second wallet on the same phone
  await button(p, 'Back').click(); await tap(p, /Move to another wallet/); await until(() => button(p, 'Ask the new wallet').isEnabled()); await shot(p, 'move');
  await dw(a, p, button(p, 'Ask the new wallet'), 'Use this wallet for your identity'); await p.getByText('That is the wallet that controls this identity already').waitFor(); ok('moving to the same wallet is refused', true); await button(p, 'Back').click();
  const second = await newWallet(a, 'New wallet'); await until(() => button(p, 'Ask the new wallet').isEnabled()); await dw(a, p, button(p, 'Ask the new wallet'), 'Use this wallet for your identity', 'dwallet-claim');
  await head(p, 'Whose posts stay yours?'); await p.locator('.tick').waitFor(); ok('this phone’s posts are ticked', await p.locator('.tick input').isChecked()); await shot(p, 'move-keep'); await tap(p, 'Continue'); await p.waitForTimeout(300); await shot(p, 'move-ask');
  const wrong = await dw(a, p, button(p, 'Sign in ÐWallet'), 'Move your identity to another wallet', 'dwallet-move'); await wrong.getByText('doesn’t control that identity').waitFor(); ok('the new wallet can’t sign the move', true); await wrong.locator('#c-no').click();
  await p.getByText('Nothing was signed').waitFor(); await shot(p, 'move-refused'); await useWallet(a, old.id); await dw(a, p, button(p, 'Try again'), 'Move your identity to another wallet'); await p.getByText('Waiting for Dogecoin').waitFor(); await block();
  await p.reload(); await until(async () => (await p.getByText('Your identity moved to another wallet').count()) || (await p.getByText('Waiting for Dogecoin').count())); if (!await p.getByText('Your identity moved to another wallet').count()) await p.getByText('Your identity moved to another wallet').waitFor(); await shot(p, 'moved-device');
  await useWallet(a, second.id); await dw(a, p, button(p, 'Approve with the new wallet'), 'Approve this device'); await p.getByText('This iPhone is approved').waitFor(); await tap(p, 'Continue'); await head(p, 'Alice'); ok('the same identity and profile, with the new wallet', await p.locator('.id').textContent() === id);

  // both wallets are lost: a new phone, a new wallet, and two helpers
  const r = await phone(), n = await r.newPage(); await newWallet(r, 'Brand new'); await n.goto(`${site}/social/`); await shot(n, 'welcome'); await tap(n, 'I lost my wallet'); await n.getByLabel('Your old identity').fill(id); await tap(n, 'Look it up'); await n.getByText('2 of 3 helpers must sign').waitFor(); await shot(n, 'recover');
  await button(n, 'ÐWallet').click(); await dw(r, n, button(n, 'Ask the new wallet'), 'Use this wallet for your identity'); await head(n, 'Which devices were yours?'); await n.locator('.tick').waitFor(); ok('nothing is ticked at first', !await n.locator('.tick input').isChecked()); await n.locator('.tick input').check(); await shot(n, 'recover-keep'); await tap(n, 'Continue');
  await head(n, 'Ask 2 helpers'); await until(async () => /\d{3} \d{3} \d{3} \d{3}/.test(await n.locator('.saycode').textContent())); await shot(n, 'recover-asking'); const code = await n.locator('.saycode').textContent(); await tap(n, 'Send the request'); const link = await n.evaluate(() => navigator.clipboard.readText());
  ok('the code isn’t in the request', !decodeURIComponent(link).includes(code.replaceAll(' ', '')) && !Buffer.from(link.split('#help=')[1], 'base64url').toString().includes(code.replaceAll(' ', '')));
  await n.reload(); await head(n, 'Ask 2 helpers'); await until(async () => (await n.locator('.saycode').textContent()) === code); ok('closing the page loses nothing, and the code stays', true);

  const h = await friend.newPage(); await h.goto(link); await head(h, 'Is this really Alice?'); await button(h, 'ÐWallet').click(); await h.getByLabel('The code they read to you').fill('123 456 789 012'); await h.getByText('That isn’t the code').waitFor(); ok('a wrong code can’t be signed', await button(h, 'Sign in ÐWallet').isDisabled()); await shot(h, 'assist-wrong');
  await h.getByLabel('The code they read to you').fill(code); await until(() => button(h, 'Sign in ÐWallet').isEnabled()); await shot(h, 'assist'); await dw(friend, h, button(h, 'Sign in ÐWallet'), 'Help bring an identity back', 'dwallet-help'); await head(h, 'You signed'); await shot(h, 'assist-done');
  await tap(h, 'Send my answer back'); const one = await h.evaluate(() => navigator.clipboard.readText());
  const paste = async (text) => { await tap(n, 'Add a helper’s answer'); await n.getByLabel('Paste what they sent you').fill(text); await tap(n, 'Add it'); };
  await paste('hello'); await n.getByText('That isn’t a helper’s answer').waitFor(); await tap(n, 'Cancel'); await paste(`Here you go! ${one}`); await head(n, '1 signed, 1 to go'); await shot(n, 'recover-one');

  const g = await phone(); await g.addInitScript((k) => Object.defineProperty(window, 'getWIFInteractive', { get: () => async () => k, set: () => {} }), wif);
  const q = await g.newPage(); await q.goto(link.replace(site, boss)); await head(q, 'Is this really Alice?'); await button(q, 'OG Wallet').click(); await q.getByLabel('The code they read to you').fill(code.replaceAll(' ', '')); await until(() => button(q, 'Sign in OG Wallet').isEnabled()); await shot(q, 'boss-assist');
  await button(q, 'Sign in OG Wallet').click(); await q.getByText('Nothing is signed until you approve.').waitFor(); await shot(q, 'og-help'); await q.locator('#approve').click(); await head(q, 'You signed'); await tap(q, 'Send my answer back'); const two = await q.evaluate(() => navigator.clipboard.readText());
  await paste(two); await head(n, 'Enough helpers signed'); await until(() => button(n, 'Write it to Dogecoin').isEnabled()); await shot(n, 'recover-ready');
  await dw(r, n, button(n, 'Write it to Dogecoin'), 'Write the recovery to Dogecoin', 'dwallet-write'); await n.getByText('Waiting for Dogecoin').waitFor(); await block(); await n.reload(); await n.getByText('Your identity is back').waitFor(); await shot(n, 'recover-done');
  await dw(r, n, button(n, 'Approve this iPhone'), 'Approve this device'); await n.getByText('This iPhone is approved').waitFor(); await tap(n, 'Continue'); await head(n, 'Alice'); ok('the identity and its profile are back on a new phone', await n.locator('.id').textContent() === id); await shot(n, 'home');
  await p.reload(); await p.getByText('Your identity moved to another wallet').waitFor(); ok('the old phone may no longer speak for it', true);

  // OG Wallet writes to Dogecoin as well, and its own list of helpers can be cleared
  await q.goto(`${boss}/social/`); await tap(q, 'Create my identity'); await button(q, 'OG Wallet').click(); await tap(q, 'Approve in OG Wallet'); await q.locator('#fresh').check(); await q.locator('#approve').click(); await q.getByText('This iPhone is approved').waitFor(); await tap(q, 'Continue');
  await tap(q, /Recovery helpers/); await until(() => button(q, /My second wallet/).isEnabled()); await tap(q, /My second wallet/); await q.getByLabel('An address in your second wallet').fill(spare); await tap(q, 'Add'); await shot(q, 'boss-second'); await tap(q, 'Continue'); await tap(q, 'Sign in OG Wallet');
  await q.getByText('Nothing is signed until you approve.').waitFor(); await shot(q, 'og-helpers'); await q.locator('#approve').click(); await q.getByText('Waiting for Dogecoin').waitFor(); await block(); await q.reload(); await tap(q, /Waiting for Dogecoin/); await q.getByText('Your helpers are set').waitFor(); await tap(q, 'Done');
  await tap(q, 'Go back to having none'); await q.getByText('It counts in about a week').waitFor(); await q.waitForTimeout(300); await shot(q, 'boss-clear'); await tap(q, 'Remove them in OG Wallet'); await q.getByText('Nothing is signed until you approve.').waitFor(); await q.locator('#approve').click(); await q.getByText('Waiting for Dogecoin').waitFor(); await block(); doge.wait(2900); await read(); await q.reload(); await tap(q, /Waiting for Dogecoin/); await q.getByText('It counts in about a week, and until then').waitFor(); await tap(q, 'Done');
  await q.getByText('Wasn’t you?').waitFor(); await shot(q, 'boss-waiting');
  ok('no page errors', !all.some((c) => c.errors.length), all.flatMap((c) => c.errors).join('; '));
} catch (e) { ok('ran to the end', false, e.message.slice(0, 600)); for (const k of kids) console.log(k.err.split('\n').filter((l) => !/ "(GET|POST) /.test(l)).slice(-12).join('\n')); for (const [i, c] of all.entries()) for (const [j, pg] of c.pages().entries()) { console.log(i, j, pg.url().slice(0, 80), c.errors); await pg.screenshot({ path: `/tmp/fail-${i}-${j}.png` }).catch(() => {}); } }
await browser.close(); for (const k of kids) k.kill('SIGKILL'); process.exit(bad ? 1 : 0);
