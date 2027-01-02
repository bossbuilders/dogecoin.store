// ÐSocial's first screens: making an identity, approving this device, and looking after devices.
// The same file runs on Dogecoin.Store and BossBuilders.ca. Settings come from <main data-config>.
import * as W from '../core/core.js';
import { rules } from '../rules/rules.mjs';
import { BrowserKeep } from '../client/keep.mjs';
import { Me } from '../client/me.mjs';
import { Pool } from '../client/pool.mjs';
import { deviceCode } from '../core/social.js';
import { el, icon, seal, day } from './look.mjs';
import { askDWallet, goToOGWallet, fromOGWallet } from './wallets.mjs';
import { people, face, isId } from './person.mjs';
import { recovery } from './recovery.mjs';
import { hasSecret } from '../client/secret.mjs';

const main = document.querySelector('main'), cfg = JSON.parse(main.dataset.config);
const R = rules(W), me = new Me({ keep: new BrowserKeep(), rules: R, secret: (t) => hasSecret(t, W) }), pool = new Pool({ urls: cfg.relays, rules: R });
const phone = /iPhone|Android.*Mobile/.test(navigator.userAgent), THIS = /iPhone/.test(navigator.userAgent) ? 'iPhone' : phone ? 'phone' : 'browser';
const WALLETS = { og: 'OG Wallet', dw: 'ÐWallet' };
let wallet = localStorage.getItem('ds.wallet') === 'dw' ? 'dw' : 'og', task = null, stop = null;

// ---------- drawing ----------
function show(name, ...kids) {
  stop?.abort(); stop = new AbortController();
  const s = el('section', { class: `screen ${name}` }, ...kids);
  main.replaceChildren(s);
  const h = s.querySelector('h1'); if (h) { h.tabIndex = -1; h.focus({ preventScroll: true }); }
  scrollTo(0, 0);
}
const btn = (text, onclick, kind = '') => el('button', { type: 'button', class: `btn ${kind}`, onclick }, text);
const back = (f) => el('button', { type: 'button', class: 'round', 'aria-label': 'Back', onclick: f }, icon('left', 22));
const line = (name, tone, text) => el('li', {}, el('span', { class: tone }, icon(name)), el('span', {}, text));
const facts = (list) => el('dl', { class: 'card facts' }, list.map(([k, v]) => el('div', {}, el('dt', {}, k), el('dd', {}, v))));
function sheet(title, kids, buttons) {
  const d = el('dialog', { class: 'sheet', 'aria-label': title }, el('h1', {}, title), ...kids, el('div', { class: 'stack' }, buttons(() => d.close())));
  d.addEventListener('close', () => d.remove()); d.addEventListener('click', (e) => { if (e.target === d) d.close(); });
  document.body.append(d); d.showModal();
}
const pickWallet = (redraw) => el('div', { class: 'two', role: 'group', 'aria-label': 'Choose a wallet' }, Object.entries(WALLETS).filter(([k]) => cfg[k]).map(([k, name]) =>
  el('button', { type: 'button', class: 'pick', 'aria-pressed': String(wallet === k), onclick: () => { wallet = k; localStorage.setItem('ds.wallet', k); redraw(); } }, name)));
const other = () => (wallet === 'og' ? 'dw' : 'og');

const P = people({ me, pool, core: W, show, btn, back, line });
const V = recovery({ me, pool, rules: R, core: W, P, show, btn, back, line, facts, sheet, pickWallet, walletName: () => WALLETS[wallet], start: (q, kind, more) => ask(q, kind, more),
  approve: (id, by) => ask(me.request({ id, by }), 'add'), home: () => (me.state === 'approved' ? home() : me.state === 'expired' ? approval('expired') : welcome()), THIS });
let by = null, saved = false;                                     // the wallet this identity moved to, if it did, and whether helpers could bring it back
const who = () => (me.id ? { id: me.id, ...(by ? { by } : {}) } : {});

// ---------- asking the wallet ----------
/** request: what to sign. done(record) checks and uses it. Remembered in this tab, because OG Wallet is a page away. */
async function ask(request, kind, more = {}) {
  task = { ...more, kind, request };
  sessionStorage.setItem('ds.task', JSON.stringify(task));
  if (wallet === 'og') return goToOGWallet(cfg.og, request);
  approval('waiting', { request });
  const mine = stop;
  try { await finish(await askDWallet(cfg.dw, request, mine.signal)); } catch (e) { if (!mine.signal.aborted) approval(e.message === 'refused' ? 'refused' : 'failed', { request, why: e.message }); }
}
async function finish({ record, txid }) {
  const t = task || JSON.parse(sessionStorage.getItem('ds.task') || 'null');
  if (!t) throw new Error('That answer doesn’t belong to a question from this page. Start again.');
  if (t.kind in V.kinds) { await V.answered(t, record, txid); sessionStorage.removeItem('ds.task'); task = null; return; }
  approval('checking', t);
  const id = typeof record?.id === 'string' ? record.id : '';
  await pool.records([id], true);
  const c = await pool.control(id), controller = c.moved ? c.controller : null;
  if (t.kind === 'add') await me.accept(record, controller);
  else {
    const { type } = await R.checkValue(record, me.now());
    if (type !== 'record' || record.action !== 'social.device.revoke' || record.dev !== t.request.dev || record.id !== me.id || (controller ? record.by !== controller : await R.identity(record.by) !== me.id)) throw new Error('That isn’t the removal this page asked for.');
  }
  sessionStorage.removeItem('ds.task');
  await spread(record, t);
}
// "Approved" is only said once two relays have it.
async function spread(record, t) {
  const r = await pool.put(record);
  if (r.sent) { task = null; await me.keep.del('spread'); return t.kind === 'add' ? approval('approved', t) : devices('Removed. Relays now refuse it.'); }
  await me.keep.set('spread', { record, t });
  approval('unsent', { ...t, have: r.have });
}

const code = (q) => { const s = el('span', { class: 'code' }, '…'); deviceCode(q.dev).then((c) => { s.textContent = c; }); return s; };
function approval(state, { request = me.request(who()), why = '', have = 0, kind = task?.kind || 'add' } = {}) {
  const name = WALLETS[wallet], add = kind === 'add', other_ = V.kinds[kind], more = task, until = day(me.now() + (request.days || 0) * 86400), again = () => ask(request, kind, more || {});
  const swap = cfg[other()] ? [`Use ${WALLETS[other()]} instead`, () => { wallet = other(); localStorage.setItem('ds.wallet', wallet); again(); }] : null;
  const S = {
    waiting: other_ ? { h: `Waiting for ${name}`, p: 'Read what it says, then approve it there.', i: 'wallet', seal: 'wait', facts: [['Asks for', other_], ['Comes from', cfg.site]], go: [`Open ${name}`, again], alt: swap } : { h: `Waiting for ${name}`, p: 'Check that the code matches, then approve it there.', i: 'wallet', seal: 'wait', facts: [['Asks for', add ? `This ${THIS} to post, message and sign in as you` : 'Removing a device for good'], ['Comes from', cfg.site], ['Code', code(request)], ...(add ? [['Lasts until', until]] : [])], go: [`Open ${name}`, again], alt: swap },
    checking: { h: 'Checking the approval', p: 'Making sure it’s genuine, then giving it to the relays.', i: 'clock', seal: 'wait' },
    approved: { h: `This ${THIS} is approved`, p: 'It can speak for you now. It still can’t move any Dogecoin.', i: 'check', facts: [['Lasts until', me.approval ? day(me.approval.exp) : ''], ['On', cfg.site]], go: ['Continue', home] },
    refused: { h: other_ ? 'Nothing was signed' : 'Nothing was approved', p: `${name} said no, or was closed. Nothing has changed.`, i: 'x', tone: 'err', facts: [['Meant to?', 'Try again, and read the request first'], ['Didn’t ask?', 'Saying no was right. You can close this']], go: ['Try again', again], alt: swap },
    failed: { h: 'That didn’t work', p: why, i: 'alert', tone: 'warn', go: ['Try again', again], alt: swap },
    unsent: { h: have ? 'One relay has it' : 'No relay answered', p: `Your approval is safe on this ${THIS}. It counts once two relays have it.`, i: 'clock', tone: 'warn', go: ['Try again', retrySpread], alt: ['Not now', home] },
    expired: { h: `Approve this ${THIS} again`, p: 'Its approval ended. Approvals run out so that a lost phone can’t speak for you forever.', i: 'clock', tone: 'warn', facts: [['Still here', 'Your identity and your public posts'], ['Paused', 'Posting and messages from here']], go: [`Approve in ${name}`, () => ask(me.request(who()), 'add')], alt: swap && [`Use ${WALLETS[other()]}`, () => { wallet = other(); ask(me.request(who()), 'add'); }] },
    moved: { h: 'Your identity moved to another wallet', p: `The old wallet approved this ${THIS}, so it can’t post or message until the new one does.`, i: 'wallet', tone: 'warn', facts: [['In charge', by ? `${by.slice(0, 5)}…${by.slice(-4)}` : 'Another wallet'], ['Wasn’t you?', saved ? 'Ask your helpers to bring your identity back' : 'Someone has your old wallet, and no helpers were chosen']],
      go: ['Approve with the new wallet', () => ask(me.request(who()), 'add')], alt: saved ? ['This wasn’t me', () => V.recover(me.id)] : [`Erase ÐSocial from this ${THIS}`, signOut] },
    removed: { h: `This ${THIS} was removed`, p: 'Your wallet ended its approval for good. It can’t post or message as you.', i: 'device', tone: 'err', facts: [['You did it', 'You can add it again as a new device'], ['You didn’t', 'Someone may have your wallet. Check it now']], go: ['Add it as a new device', startOver], alt: [`Erase ÐSocial from this ${THIS}`, signOut] },
  }[state];
  show('approval', ['waiting', 'refused', 'failed'].includes(state) ? back(me.id ? home : welcome) : el('span'),
    el('div', { class: `mark ${S.tone || ''}` }, seal(me.id || `ds1${'5c'.repeat(20)}`, 204, S.seal || (S.tone ? 'dim' : '')), el('span', { class: 'mid' }, icon(S.i, 58, 1.4))),
    el('div', { role: 'status', class: 'say' }, el('h1', {}, S.h), el('p', { class: 'lead' }, S.p)),
    S.facts && facts(S.facts), el('div', { class: 'stack' }, S.go && btn(...S.go), S.alt && btn(...S.alt, 'ghost')));
}
async function retrySpread() {
  const s = await me.keep.get('spread'); if (!s) return home();
  approval('checking', s.t); task = s.t;
  await spread(s.record, s.t);
}

// ---------- screens ----------
function welcome() {
  show('welcome', el('div', { class: 'hero' }, seal(`ds1${'5c'.repeat(20)}`, 300), el('span', { class: 'mid big' }, 'Ð')),
    el('h1', {}, 'Your wallet is your account.'), el('p', { class: 'lead' }, 'One identity you own. It works the same on Dogecoin.Store and BossBuilders.ca.'),
    el('div', { class: 'stack' }, btn('Create my identity', () => explain(false)), btn('I already have one', () => explain(true), 'ghost')), el('button', { type: 'button', class: 'link', onclick: () => V.recover() }, 'I lost my wallet'));
}
function explain(have) {
  show('explain', back(welcome), el('h1', {}, `Approve this ${THIS} once.`),
    el('p', { class: 'lead' }, have ? `Use the same wallet as on your other device, and the same choice of address. It then opens the same identity here.` : `Your wallet signs one approval. After that, this ${THIS} speaks for you without opening the wallet.`),
    pickWallet(() => explain(have)),
    el('div', { class: 'card pad' }, el('p', { class: 'asks' }, el('span', { class: 'gold' }, icon('wallet', 26)), el('strong', {}, `${WALLETS[wallet]} asks`)),
      el('ul', { class: 'lines' }, line('check', 'ok', `This ${THIS} can post, message and sign in as you`), line('check', 'ok', 'You can end it any time with your wallet'), line('x', 'err', 'It can never move your Dogecoin'))),
    el('p', { class: 'note' }, el('span', { class: 'warn' }, icon('alert')), el('span', {}, 'If you lose your wallet and its backup, nobody can restore your identity. Not us, not any relay.')),
    el('div', { class: 'stack end' }, btn(`Approve in ${WALLETS[wallet]}`, begin)));
}

// ---------- signing in to a website ----------
// The website's page named a site and a number. Only the sites in our own settings are answered, and only at their own page.
function signinAsked() {
  const q = new URLSearchParams(location.hash.slice(1)), site = q.get('signin'), nonce = q.get('n');
  if (site !== null) {
    history.replaceState(null, '', location.pathname);
    if (Object.hasOwn(cfg.signin || {}, site) && /^[0-9a-f]{32}$/.test(nonce)) sessionStorage.setItem('ds.signin', JSON.stringify({ site, nonce, at: me.now() }));
  }
  const s = JSON.parse(sessionStorage.getItem('ds.signin') || 'null');
  if (s && s.at > me.now() - 600 && Object.hasOwn(cfg.signin || {}, s.site)) return s;
  sessionStorage.removeItem('ds.signin'); return null;
}
function signin(s) {
  const no = () => { sessionStorage.removeItem('ds.signin'); home(); };
  show('approval', el('span'), el('div', { class: 'mark' }, seal(me.id, 204), el('span', { class: 'mid' }, icon('device', 58, 1.4))),
    el('div', { class: 'say' }, el('h1', {}, `Sign in to ${s.site}?`), el('p', { class: 'lead' }, `This ${THIS} signs for you. Your wallet stays closed.`)),
    facts([['Sees', 'Your ÐSocial identity, and that this device is yours'], ['Can’t', 'Move your Dogecoin, or read your messages']]),
    el('div', { class: 'stack' }, btn('Sign in', async (e) => {
      e.target.disabled = true;
      const a = await me.siteAuth(s.site, s.nonce);
      sessionStorage.removeItem('ds.signin');
      location.assign(`${cfg.signin[s.site]}#${new URLSearchParams({ ds_answer: JSON.stringify(a) })}`);
    }), btn('Not now', no, 'ghost')));
}
let ready = null;                                 // made before the tap, so the wallet's window opens straight from it
function begin() { if (ready) ask(ready, 'add'); }

function home() {
  const s = signinAsked(); if (s && me.state === 'approved') return signin(s);
  const net = el('p', { class: 'net', role: 'status' });
  const count = () => { net.textContent = pool.online ? `${pool.online} of ${cfg.relays.length} relays connected` : 'No relay is answering. Trying again…'; };
  pool.onchange = count; count();
  const who = el('div', { class: 'mark small' }), hello = el('h1', {}, 'You’re in.');
  const draw = () => { const v = P.mine()?.view; who.replaceChildren(face(me.id, v?.pic, 132)); if (v?.name) hello.textContent = v.name; };
  show('home', el('div', { class: 'who' }, who, hello, el('p', { class: 'id' }, me.id), net),
    el('p', { class: 'lead' }, 'Posts, messages and calls come next. Your identity is ready for them.'),
    el('button', { type: 'button', class: 'row', onclick: () => P.person(me.id, home) }, el('span', { class: 'gold' }, icon('person', 26)), el('span', { class: 'grow' }, 'Your profile', el('small', {}, 'What people see, on both sites')), icon('right', 20)),
    el('button', { type: 'button', class: 'row', onclick: () => devices() }, el('span', { class: 'gold' }, icon('device', 26)), el('span', { class: 'grow' }, 'Your devices', el('small', {}, `This one is approved until ${day(me.approval.exp)}`)), icon('right', 20)),
    el('button', { type: 'button', class: 'row', onclick: () => V.helpers() }, el('span', { class: 'gold' }, icon('people', 26)), el('span', { class: 'grow' }, 'Recovery helpers', el('small', {}, 'Who can bring you back if you lose your wallet')), icon('right', 20)),
    el('button', { type: 'button', class: 'row', onclick: () => V.move() }, el('span', { class: 'gold' }, icon('wallet', 26)), el('span', { class: 'grow' }, 'Move to another wallet', el('small', {}, 'Keep your identity, change what controls it')), icon('right', 20)));
  me.keep.get('writing').then((w) => w && hello.isConnected && net.after(el('button', { type: 'button', class: 'row', onclick: () => V.writing(w) }, el('span', { class: 'warn' }, icon('clock', 26)), el('span', { class: 'grow' }, 'Waiting for Dogecoin', el('small', {}, V.kinds[w.kind === 'recover' ? 'write' : w.kind])), icon('right', 20))));
  draw(); check();
  pool.flush(me).catch(() => {}).then(() => P.load(me.id)).then(() => { if (who.isConnected) draw(); });
}
/** Asks the relays how this device stands. A removal made elsewhere shows up here. */
async function check() {
  if (!me.id) return;
  const s = await pool.standing(me.id, me.dev), c = await pool.control(me.id);
  by = c.moved ? c.controller : null; saved = !!c.recovery;
  const w = s === 'moved' && await me.keep.get('writing');        // that is what we were waiting for
  if (w && await pool.fate(w.id, w.rec) === 'counts') await me.keep.del('writing');
  if (s === 'removed' || s === 'moved') approval(s); else if (me.state === 'expired') approval('expired');
  else if (s === 'unknown' && pool.online) pool.put(me.approval);
}

async function devices(said = '') {
  const list = el('div', { class: 'devices' }, el('p', { class: 'lead' }, 'Asking the relays…'));
  show('list', el('header', {}, back(home), el('h1', {}, 'Your devices')), el('p', { class: 'lead' }, 'Each one was approved by your wallet, for one site. A browser on each site counts as its own device.'), said && el('p', { class: 'said', role: 'status' }, said), list,
    el('div', { class: 'card pad warnbox' }, el('span', { class: 'warn' }, icon('alert', 23)), el('div', {}, el('strong', {}, 'See one you don’t know?'), el('p', {}, 'Then someone has used your wallet. Remove it, and move your Dogecoin to a new wallet.'))),
    el('button', { type: 'button', class: 'link', onclick: askOut }, `Sign out on this ${THIS}`));
  await pool.records([me.id], true);
  const recs = []; for (const r of pool.people.get(me.id)?.list || []) if (r.by === (await pool.control(me.id)).controller && await R.checkValue(r).catch(() => null)) recs.push(r);
  const off = new Set(recs.filter((r) => r.action === 'social.device.revoke').map((r) => r.dev)), devs = new Map();
  for (const r of [me.approval, ...recs]) if (r.action === 'social.device.add' && !off.has(r.dev) && !(devs.get(r.dev)?.exp > r.exp)) devs.set(r.dev, r);
  const rows = await Promise.all([...devs.values()].sort((a, b) => (b.dev === me.dev) - (a.dev === me.dev) || b.ts - a.ts).map(async (r) => {
    const mine = r.dev === me.dev, c = await deviceCode(r.dev), left = Math.ceil((r.exp - me.now()) / 86400), name = mine ? `This ${THIS}` : 'Another device';
    return el('div', { class: 'dev' }, el('span', { class: 'gold' }, icon('device', 26)), el('div', { class: 'grow' }, el('strong', {}, name), el('small', {}, `Code ${c} · approved ${day(r.ts)}`),
      el('small', { class: left < 15 ? 'warn' : '' }, left > 0 ? left < 15 ? `Approval ends in ${left} ${left === 1 ? 'day' : 'days'}` : `Approval ends ${day(r.exp)}` : 'Approval ended')),
      mine ? el('span', { class: 'tag' }, 'This one') : el('button', { type: 'button', class: 'remove', 'aria-label': `Remove device ${c}`, onclick: () => askRemove(r, c) }, 'Remove'));
  }));
  list.replaceChildren(...rows, ...(pool.online < 2 ? [el('p', { class: 'note' }, el('span', { class: 'warn' }, icon('alert')), el('span', {}, 'Fewer than two relays answered, so this list may be missing devices.'))] : []));
}
function askRemove(r, c) {
  let last; const find = pool.lastOf(me.id, r.dev).then((x) => { last = x; });
  sheet('Remove this device?', [el('p', { class: 'lead' }, `Code ${c}`), el('ul', { class: 'lines ruled' }, line('x', 'err', 'It can’t post, message or sign in as you again'), line('alert', 'warn', 'What is already on it stays on it. You can’t erase it from here'), line('check', 'ok', 'Free. Your wallet approves it once'))],
    (close) => [btn(`Approve in ${WALLETS[wallet]}`, (e) => {
      if (last === undefined) { e.target.disabled = true; find.then(() => { e.target.disabled = false; }); return; }
      close(); ask({ v: 1, ask: 'social.device.revoke', ...who(), dev: r.dev, last }, 'revoke');
    }, 'red'), btn('Keep it', close, 'ghost')]);
}
function askOut() {
  sheet(`Sign out on this ${THIS}?`, [el('ul', { class: 'lines ruled' }, line('alert', 'warn', `This ${THIS}’s keys are erased for good. To come back, your wallet approves it as a new device`), line('check', 'ok', 'Your identity and public posts stay'))],
    (close) => [btn('Sign out', () => { close(); signOut(); }, 'red'), btn('Stay', close, 'ghost')]);
}
async function signOut() { try { await me.forget(); sessionStorage.removeItem('ds.task'); ready = await me.begin(); welcome(); } catch (e) { approval('failed', { why: e.message }); } }
async function startOver() { await signOut(); explain(true); }

// ---------- start ----------
(async () => {
  await me.load();
  const asked = new URLSearchParams(location.hash.slice(1)).get('p');
  signinAsked();
  const came = fromOGWallet(), help = V.helpAsked();
  ready = await me.begin();
  pool.start();
  if (came) { const t = JSON.parse(sessionStorage.getItem('ds.task') || 'null'); task = t;
    if (came.refused) return approval('refused', t || {});
    try { if (came.error) throw new Error(came.error); return await finish(came); } catch (e) { return approval('failed', { ...(t || {}), why: e.message }); }
  }
  if (help) return V.assist(help);
  if (await me.keep.get('spread')) return retrySpread();
  if (me.state !== 'approved' && (await me.keep.get('writing') || await me.keep.get('plan'))) return V.recover();
  const start = () => { history.replaceState(null, '', location.pathname); if (me.state === 'approved') home(); else if (me.state === 'expired') approval('expired'); else welcome(); };
  addEventListener('hashchange', () => { const q = V.helpAsked(); if (q) return V.assist(q); const id = new URLSearchParams(location.hash.slice(1)).get('p'); if (isId(id)) P.person(id, start); });
  if (isId(asked)) return P.person(asked, start);          // anyone may look, with or without an identity
  start();
})().catch((e) => show('approval', el('h1', {}, 'ÐSocial couldn’t start'), el('p', { class: 'lead' }, e.name === 'InvalidStateError' || e.name === 'SecurityError' ? 'This browser isn’t letting the site save anything. Leave private browsing, then reload.' : 'Reload the page. If it happens again, try another browser.')));
