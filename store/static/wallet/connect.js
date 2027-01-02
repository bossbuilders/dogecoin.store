// Approval popup: a Dogecoin.Store page asks the wallet to sign a message or make a payment.
// Answers go back with postMessage ONLY to the store's own origins (listed by the server).
//
// Who is asking is never taken from the request. The request itself has to arrive by postMessage from the window that opened this
// one, and the browser says which site that window is on. A link, or another website, can open this page but can't ask for anything.
import * as W from './core.js';
import * as V from './vault.js';
import * as S from './social.js';

if (location.protocol === 'http:' && !/^(localhost|127\.0\.0\.1)$/.test(location.hostname)) {
  location.replace('https://' + location.host + location.pathname + location.hash);   // never approve on an unencrypted page
  throw new Error('insecure');
}
const $ = (s) => document.querySelector(s);
const main = $('#main');
const origins = JSON.parse(main.dataset.origins || '[]');
const asker = window.opener;
let req = null, social = null;
history.replaceState(null, '', location.pathname);           // anything in the address is ignored

// Resolves with the first request from the opener, and only while it's on one of the store's own sites.
function request() {
  return new Promise((resolve) => {
    if (!asker || !origins.length) { resolve(null); return; }
    const ready = () => { for (const o of origins) asker.postMessage({ dsw: 1, ready: 1 }, o); };
    const end = (v) => { clearInterval(again); clearTimeout(late); removeEventListener('message', got); resolve(v); };
    const got = (e) => {
      const a = e.data?.dsw === 1 ? e.data.ask : null;
      if (e.source !== asker || !origins.includes(e.origin) || !a || typeof a !== 'object') return;
      end({ ...a, origin: e.origin });
    };
    const again = setInterval(ready, 400), late = setTimeout(() => end(null), 10_000);
    addEventListener('message', got); ready();
  });
}

const LINK_RE = /^Link this address to my Dogecoin\.Store account \(DogeWorld collectibles\)\.\nCode: [\w-]{8,40}$/;
function msg(t, err = false) { const m = $('#msg'); m.textContent = t; m.classList.toggle('err', err); }
function reply(data) {
  if (asker && req) asker.postMessage({ dsw: 1, id: req.id, ...data }, req.origin);
  setTimeout(() => window.close(), data.ok ? 1200 : 300);
}
function row(k, v) { const dt = document.createElement('dt'); dt.textContent = k; const dd = document.createElement('dd'); dd.textContent = v; $('#c-sum').append(dt, dd); }
const doge = (k) => `Ð ${Number(W.fromKoinu(k)).toLocaleString(undefined, { maximumFractionDigits: 8 })}`;

async function init() {
  req ||= await request();
  if (!req || typeof req.id !== 'string' || req.id.length > 60) { req = null; $('#c-title').textContent = 'Not a valid request'; msg('Nothing was asked, and nothing was paid or signed. If a link or another website brought you here, close this window. If you came from the shop, reload the shop page and try again.'); return; }
  $('#c-from').textContent = `Request from ${req.origin.replace(/^https?:\/\//, '')}`;
  if (main.dataset.open !== '1') { $('#c-title').textContent = 'The wallet isn’t open yet'; return reply({ ok: false, error: 'closed' }); }
  const saved = V.saved();
  if (!saved) { $('#c-title').textContent = 'No wallet here yet'; $('#c-none').classList.remove('hidden'); return; }
  if (V.siteRevoked(req.origin)) {
    $('#c-title').textContent = 'You disconnected this site';
    msg(`You revoked ${req.origin.replace(/^https?:\/\//, '')} in ÐWallet. Allow it again only if you trust it.`);
    $('#c-again').classList.remove('hidden');
    return;
  }
  const acct = V.account();
  if (V.accounts().length > 1) row('Account', acct.name);
  if (req.kind === 'address') {
    $('#c-title').textContent = 'Share your address';
    row('Address', saved.spend.address);
    row('What it does', 'Lets the shop see your public address. It can’t move funds.');
  } else if (req.kind === 'sign') {
    if (typeof req.message !== 'string' || req.message.length > 2000) { $('#c-title').textContent = 'Not a valid request'; return; }
    if (S.isSocial(req.message)) { $('#c-title').textContent = 'Not a valid request'; msg('ÐSocial approvals aren’t signed this way.', true); return; }
    if (req.address && ![saved.spend.address, saved.vault?.address].includes(req.address)) {
      $('#c-title').textContent = 'Different address'; msg(`This wallet doesn’t hold ${req.address}.`, true); return reply({ ok: false, error: 'address' });
    }
    $('#c-title').textContent = 'Sign a message';
    row('Address', req.address || saved.spend.address);
    row('Message', req.message);
    row('What it does', 'Proves this address is yours. It can’t move funds.');
  } else if (req.kind === 'social') {
    social = S.readRequest(req.request);
    if (!social) { $('#c-title').textContent = 'Not a valid request'; return; }
    const site = req.origin.replace(/^https?:\/\//, ''), add = social.ask === 'social.device.add', w = S.words(social);
    row('Comes from', site);
    if (w) {
      $('#c-title').textContent = w.title; $('#c-ok').textContent = w.go;
      for (const [k, v] of w.rows) row(k, v);
      if (w.warn) { $('#c-warn').textContent = w.warn; $('#c-warn').classList.remove('hidden'); }
      if (social.ask === 'social.wallet.claim') { $('#c-social-t').textContent = 'Which address will control your identity?'; $('#c-social').classList.remove('hidden'); await whichAddress(); }
    } else {
      $('#c-title').textContent = add ? 'Approve this device' : 'Remove a device';
      row('Device code', await S.deviceCode(social.dev));
      if (add) {
        row('Asks for', 'Posting, messaging and signing in as you, from this browser on ' + site);
        row('Lasts until', new Date(Date.now() + social.days * 86400000).toLocaleDateString(undefined, { dateStyle: 'long' }));
        row('What it can’t do', 'Move your Dogecoin, change your recovery wallets or approve other devices.');
        if (!social.id) { $('#c-social').classList.remove('hidden'); await whichAddress(); }
      } else row('What it does', 'Shuts that device out for good. Anything it posted after its last genuine post stops counting. It doesn’t erase what is already on it.');
    }
  } else if (req.kind === 'link') {
    if (!LINK_RE.test(String(req.message || ''))) { $('#c-title').textContent = 'Not a valid request'; return; }
    $('#c-title').textContent = 'Use your Doginals in DogeWorld';
    row('Addresses', [saved.spend.address, saved.vault?.address].filter(Boolean).join('\n'));
    row('What it does', 'Shows the shop which Doginals you hold, so you can wear approved collections. It can’t move anything.');
  } else if (req.kind === 'pay') {
    if (!(await W.isAddress(String(req.to || ''))) || !/^\d{1,19}$/.test(String(req.koinu || ''))) { $('#c-title').textContent = 'Not a valid payment'; return; }
    const hasFee = req.fee_to !== undefined || req.fee_koinu !== undefined;
    if (hasFee && (!(await W.isAddress(String(req.fee_to || ''))) || !/^\d{1,19}$/.test(String(req.fee_koinu || '')))) { $('#c-title').textContent = 'Not a valid payment'; return; }
    $('#c-title').textContent = 'Approve payment';
    row('Pay', doge(BigInt(req.koinu)));
    row('To', req.to);
    if (hasFee) {
      row('Store fee', doge(BigInt(req.fee_koinu)));
      row('Fee goes to', req.fee_to);
      row('Total', doge(BigInt(req.koinu) + BigInt(req.fee_koinu)));
    }
    if (req.memo) row('For', String(req.memo).slice(0, 120));
    row('From', saved.spend.address);
  } else { $('#c-title').textContent = 'Not a valid request'; return; }
  $('#c-auth').classList.remove('hidden');
  if (acct.passkey) $('#c-pk').classList.remove('hidden');
  $('#c-pass').focus();
}
// An identity's address is public for good, so the person sees what an address they already use would give away.
async function whichAddress() {
  const { address } = V.saved().spend, out = $('#c-old-note');
  $('#c-old-addr').textContent = address;
  const show = () => { out.classList.toggle('hidden', !$('#c-old').checked); };
  for (const r of ['#c-fresh', '#c-old']) $(r).addEventListener('change', show);
  show();
  out.textContent = 'Anyone will be able to link your profile to this address, and see its balance and payments. This can’t be undone.';
  try {
    const c = V.summarize((await V.coins(address)).coins);
    out.textContent = `Anyone will be able to link your profile to this address and see that it holds ${doge(c.total)}, and every payment it made or gets. This can’t be undone.`;
  } catch { out.textContent += ' (Its balance couldn’t be read just now.)'; }
}
$('#c-again-btn').addEventListener('click', () => { V.allowSite(req.origin); $('#c-again').classList.add('hidden'); msg(''); $('#c-sum').textContent = ''; init(); });
$('#c-no2').addEventListener('click', () => reply({ ok: false, error: 'revoked' }));
$('#c-pk').addEventListener('click', () => approve(() => V.unlockWithPasskey(), $('#c-pk')));

$('#c-no').addEventListener('click', () => reply({ ok: false, error: 'declined' }));
$('#c-pass').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('#c-ok').click(); });
$('#c-ok').addEventListener('click', (e) => approve(() => V.unlock($('#c-pass').value), e.target));
async function approve(open, btn) {
  btn.disabled = true; msg('Working…');
  try {
    const keys = await open();
    $('#c-pass').value = '';
    V.siteUsed(req.origin, req.kind, keys.spend.address);
    if (req.kind === 'address') return done({ ok: true, address: keys.spend.address }, 'Shared.');
    if (req.kind === 'sign') {
      const key = req.address && keys.vault?.address === req.address ? keys.vault : keys.spend;
      return done({ ok: true, address: key.address, signature: await W.signMessage(key, req.message) }, 'Signed.');
    }
    if (req.kind === 'social') {
      const r = await S.answer([await S.socialKey(keys.spend), keys.spend, keys.vault].filter(Boolean), social, { old: $('#c-old').checked });
      if (r.writes) return done({ ok: true, ...await write(keys, r.record) }, S.words(social).done);
      return done({ ok: true, record: r.record }, S.words(social)?.done || (social.ask === 'social.device.add' ? 'Approved.' : 'Removed.'));
    }
    if (req.kind === 'link') {
      const items = [];
      for (const k of [keys.spend, keys.vault].filter(Boolean)) items.push({ address: k.address, signature: await W.signMessage(k, req.message) });
      return done({ ok: true, items }, 'Linked.');
    }
    const fee = req.fee_to !== undefined ? { address: req.fee_to, koinu: BigInt(req.fee_koinu) } : null;
    const p = await V.pay(keys, { to: req.to, koinu: BigInt(req.koinu), fee, opReturn: req.op_return || null });
    row('Network fee', doge(p.built.fee));
    const r = await V.send(p.built.hex, p.own);
    return done({ ok: true, txid: r.txid }, 'Paid. You can close this window.');
  } catch (err) { msg(err.message || String(err), true); btn.disabled = false; }
}
// Writes a ÐSocial record on Dogecoin. A part the network didn't take is tried again before anything new is signed.
let job = null;
async function write(keys, record) {
  const own = [keys.spend.address, keys.vault?.address].filter(Boolean);
  job ||= { hexes: (await S.inscribe(keys.spend, (await V.coins(keys.spend.address)).coins, own.at(-1), record)).hexes, name: 'ÐSocial record', token: true, sent: 0, record };
  msg('Sending it to Dogecoin…');
  try {
    const r = await V.inscribe(job.hexes, own, job.sent);
    r.txids.forEach((t) => V.labelTx(t, 'ÐSocial identity')); V.note((n) => { delete n.inscribing; });
    return { record: job.record, txid: r.txids.at(-1) };
  } catch (e) {
    if (e.refused && !job.sent) job = null; else { job.sent = e.sent ?? job.sent; if (job.sent) { const { record: _, ...rest } = job; V.note((n) => { n.inscribing = rest; }); } }
    throw e;
  }
}
function done(data, text) { msg(text); $('#c-auth').classList.add('hidden'); reply(data); }

init();
