// Who can bring an identity back, moving it to another wallet, and bringing it back with the helpers' signatures.
// Nothing here is called done on a wallet's word: only once two relays have read it on Dogecoin.
import { el, icon, ring, day } from './look.mjs';
import { face, isId, shortId } from './person.mjs';
import { pack, unpack } from './wallets.mjs';
import { deviceCode, readRequest, readClaim, claimHolds } from '../core/social.js';
import { startOf, spoken, FIRST_RECORD } from '../client/chain.mjs';

const MOST = 15, KEEP = 16, WEEK = 10080;
const short = (a) => `${a.slice(0, 5)}…${a.slice(-4)}`, n = (x) => x.toLocaleString(), few = (x, one, many) => `${x} ${x === 1 ? one : many}`;
const days = (blocks) => { if (blocks < 120) return 'about an hour or two'; const d = Math.ceil(blocks / 1440); return d < 2 ? 'about a day' : `about ${d} days`; };      // a block comes about once a minute
const groups = (code) => code.replace(/(.{3})(?=.)/g, '$1 ');

/** start: begins a question to the wallet, straight from a tap. */
export function recovery({ me, pool, rules, core, P, show, btn, back, line, facts, sheet, pickWallet, walletName, start, approve, home, THIS }) {
  const warn = (...text) => el('p', { class: 'note' }, el('span', { class: 'warn' }, icon('alert')), el('span', {}, ...text));
  const status = async (id) => { await pool.records([id], true); return pool.control(id); };
  const names = async () => await me.keep.get('helpers') || {};
  const here = (node) => node.isConnected;
  const clue = (c) => !c.sure ? 'Fewer than two of your relays can read Dogecoin right now, so this can’t be checked. Try again in a few minutes.'
    : c.at < FIRST_RECORD ? `This starts at Dogecoin block ${n(FIRST_RECORD)}. Now it is at ${n(c.at)}, so in ${days(FIRST_RECORD - c.at)}.` : '';
  async function send(text, b, title) {
    const was = b.textContent;
    try { if (navigator.share && /iPhone|iPad|Android/.test(navigator.userAgent)) return await navigator.share({ title, text }); await navigator.clipboard.writeText(text); b.textContent = 'Copied. Now send it'; } catch (e) { if (e.name === 'AbortError') return; b.textContent = 'Couldn’t copy'; }
    setTimeout(() => { b.textContent = was; }, 2500);
  }
  const input = (id, label, more = {}) => { const f = el('input', { id, autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', ...more }); return { f, box: el('div', { class: 'field' }, el('label', { for: id }, label), f) }; };

  // ---------- helpers ----------
  async function helpers(said = '') {
    const w = await me.keep.get('writing'); if (w) return writing(w);
    const holder = el('div', {}, el('p', { class: 'lead' }, 'Asking the relays…'));
    show('list', el('header', {}, back(home), el('h1', {}, 'Recovery helpers')), said && el('p', { class: 'said', role: 'status' }, said), holder);
    const c = await status(me.id), known = await names(), why = clue(c); if (!here(holder)) return;
    const r = c.recovery, choice = (i, title, text, go) => el('button', { type: 'button', class: 'card choice', disabled: !!why, onclick: go }, el('span', { class: 'gold' }, icon(i, 26)), el('span', { class: 'grow' }, el('strong', {}, title), el('small', {}, text)), icon('right', 20));
    if (!c.sure) return holder.replaceChildren(warn(why));
    if (!r) return holder.replaceChildren(el('div', { class: 'ring' }, ring(me.id, 0)), el('h2', { class: 'center' }, 'Nobody can bring you back yet'), el('p', { class: 'lead center' }, 'Lose this wallet and the identity is gone. Helpers can move it to a new wallet for you.'),
      why && warn(why), choice('people', 'People I trust', 'For example three, and any two must agree', () => pick(c, false)), choice('wallet', 'My second wallet', 'Its backup must live somewhere else', () => pick(c, true)));
    const p = c.pending, left = p && p.from - c.at;
    holder.replaceChildren(...[el('div', { class: 'ring' }, ring(me.id, r.addresses.length)), el('h2', { class: 'center' }, `${r.need} of ${r.addresses.length} can bring you back`),
      p && el('div', { class: 'card pad warnline' }, el('strong', {}, p.addresses.length ? 'A new list is waiting' : 'Going back to no helpers is waiting'),
        el('p', { class: 'lead' }, `${p.addresses.length ? `${p.need} of ${few(p.addresses.length, 'helper', 'helpers')}, from` : 'From'} block ${n(p.from)}. That is ${days(left)} from now. Until then the helpers below still count.`),
        el('div', { class: 'bar-of', role: 'progressbar', 'aria-label': 'Blocks passed', 'aria-valuemin': 0, 'aria-valuemax': WEEK, 'aria-valuenow': WEEK - left }, (() => { const i = el('i'); i.style.width = `${Math.max(1, (WEEK - left) / WEEK * 100)}%`; return i; })()), el('small', {}, `${n(WEEK - left)} of ${n(WEEK)} blocks`)),
      p && el('div', { class: 'card pad warnbox' }, el('span', { class: 'danger' }, icon('alert', 23)), el('div', {}, el('strong', {}, 'Wasn’t you?'), el('p', {}, 'Then someone has your wallet. Ask these helpers to move your identity before the new list counts.'), btn('Move it with my helpers', () => recover(me.id), 'small'))),
      el('div', { class: 'who-helps' }, r.addresses.map((a) => el('div', { class: 'helper' }, el('span', { class: 'gold' }, icon('person', 23)), el('span', { class: 'grow' }, el('strong', {}, known[a] || 'Helper'), el('small', {}, short(a)))))),
      el('p', { class: 'note' }, `Dogecoin holds the addresses. The names are saved only on this ${THIS}. Ask each helper now and then if they still have that wallet.`),
      why && warn(why),
      !p && !why && el('div', { class: 'stack' }, btn('Change helpers', () => pick(c, false)), el('button', { type: 'button', class: 'link danger', onclick: () => clear(c) }, 'Go back to having none'))].filter(Boolean));
  }
  async function pick(c, own) {
    const known = await names(), list = own ? [] : (c.recovery?.addresses || []).map((a) => ({ a, name: known[a] || '' }));
    let need = c.recovery && !own ? c.recovery.need : own ? 1 : 2;
    const rows = el('div', { class: 'who-helps' }), err = el('p', { class: 'err', role: 'alert' }), num = el('b', { 'aria-live': 'polite' }), of = el('small'), advice = el('p', { class: 'advice' });
    const addr = input('h-a', own ? 'An address in your second wallet' : 'Their Dogecoin address', { placeholder: 'Starts with D' }), nick = input('h-n', 'A name, just for you', { maxlength: 40 });
    const less = el('button', { type: 'button', class: 'round', 'aria-label': 'Fewer', onclick: () => { need--; draw(); } }, icon('minus', 20)), more = el('button', { type: 'button', class: 'round', 'aria-label': 'More', onclick: () => { need++; draw(); } }, icon('plus', 20));
    const go = btn('Continue', () => confirm(c, list, need));
    const draw = () => {
      const k = list.length; need = Math.max(1, Math.min(need, Math.max(k, k ? 1 : need)));
      rows.replaceChildren(...list.map((h, i) => el('div', { class: 'helper' }, el('span', { class: 'gold' }, icon('person', 23)), el('span', { class: 'grow' }, el('strong', {}, h.name || 'Helper'), el('small', {}, h.a)),
        el('button', { type: 'button', class: 'x', 'aria-label': `Take out ${h.name || short(h.a)}`, onclick: () => { list.splice(i, 1); draw(); } }, icon('x', 20)))));
      rows.hidden = !k; num.textContent = need; of.textContent = k ? `Out of ${k}` : 'Add a helper first'; less.disabled = need <= 1; more.disabled = need >= k; go.disabled = !k;
      const [tone, i, say] = !k ? ['', 'people', own ? 'Use a wallet whose backup doesn’t live with this one.' : 'Three helpers, two of them agreeing, suits most people.'] : k === 1 ? ['warn', 'alert', 'Whoever holds this one wallet can take your identity. Fine if it is your own.']
        : need === 1 ? ['warn', 'alert', 'Any one of them, alone, could take your identity.'] : need === k ? ['warn', 'alert', 'If even one loses their wallet, nobody can bring you back.'] : ['ok', 'check', `${k - need === 1 ? 'One of them' : `${k - need} of them`} can lose a wallet and it still works.`];
      advice.replaceChildren(el('span', { class: tone }, icon(i)), el('span', {}, say));
    };
    const add = async (e) => {
      e.preventDefault(); const a = addr.f.value.trim(), t = await rules.identity(a).then(() => core.decodeAddress(a)).catch(() => null);
      const why = !t ? 'That isn’t a Dogecoin address. Check it, or copy it again.' : t.type !== 'p2pkh' ? 'That is a shared wallet’s address. A helper needs an ordinary one, starting with D.' : a === c.controller || await rules.identity(a) === me.id ? 'That is this identity’s own wallet. It can’t help if you lose it.'
        : list.some((h) => h.a === a) ? 'That address is already in your list.' : list.length >= MOST ? `${MOST} helpers is the most.` : '';
      err.textContent = why; addr.f.toggleAttribute('aria-invalid', !!why); if (why) return addr.f.focus();
      if (own && !nick.f.value.trim()) nick.f.value = 'My second wallet';
      const grew = !list.length && !own; list.push({ a, name: nick.f.value.trim() }); if (!grew && need === 1 && list.length === 2) need = 2; addr.f.value = nick.f.value = ''; draw(); addr.f.focus();
    };
    show('list', el('header', {}, back(() => helpers()), el('h1', {}, 'Choose helpers')), el('p', { class: 'lead' }, own ? 'Use an address you don’t save in. Everyone will be able to see it.' : 'Ask each one for a Dogecoin address they control and don’t save in. Everyone will be able to see it.'), rows,
      el('form', { novalidate: true, onsubmit: add }, addr.box, err, el('div', { class: 'side' }, nick.box, el('button', { class: 'btn small' }, 'Add'))),
      el('div', { class: 'card pad' }, el('div', { class: 'steps' }, el('span', { class: 'grow' }, el('strong', {}, 'How many must agree'), of), less, num, more), advice), el('div', { class: 'stack' }, go));
    draw();
  }
  const askList = (c, addresses, need) => ({ v: 1, ask: 'social.id.recovery', id: me.id, by: c.controller, seq: c.seq + 1, prev: c.tip, addresses: [...addresses].sort(), need });
  function confirm(c, list, need) {
    const k = list.length, go = async (close) => { close(); start(askList(c, list.map((h) => h.a), need), 'recovery'); };
    me.keep.get('helpers').then((was) => me.keep.set('helpers', { ...was, ...Object.fromEntries(list.filter((h) => h.name).map((h) => [h.a, h.name])) }));
    sheet('Make them your helpers?', [el('ul', { class: 'lines ruled' }, line('alert', 'warn', need === 1 ? `${k === 1 ? 'That wallet' : 'Any one of them'} alone can move your identity, even without asking you` : `Any ${need} of them together can move your identity, even without asking you`),
      line('eye', 'warn', 'Everyone can see these addresses, and that they help you'), line('clock', 'gold', c.recovery ? 'It counts about a week after Dogecoin has it. Until then your old helpers do' : 'It counts as soon as Dogecoin has it'), line('wallet', 'gold', `You pay a network fee. ${walletName()} shows it`))], (close) => [btn(`Sign in ${walletName()}`, () => go(close)), btn('Not yet', close, 'ghost')]);
  }
  function clear(c) {
    sheet('Go back to having no helpers?', [el('ul', { class: 'lines ruled' }, line('x', 'err', 'Lose your wallet after that, and nobody can bring you back'), line('alert', 'warn', 'It counts in about a week. Until then these helpers still do'), line('check', 'ok', `You pay a network fee. ${walletName()} shows it`))],
      (close) => [btn('Keep my helpers', close), btn(`Remove them in ${walletName()}`, () => { close(); start(askList(c, [], 0), 'recovery'); }, 'ghost')]);
  }

  // ---------- waiting for Dogecoin ----------
  const WROTE = {
    recovery: { h: 'Your helpers are set', p: 'Dogecoin has the list, and your relays have read it.', go: ['Done', () => helpers()] },
    rotate: { h: 'Your identity moved', p: 'The new wallet is in control. Every device needs its approval now.' }, recover: { h: 'Your identity is back', p: 'Your new wallet is in control. The old one can’t do anything with it any more.' },
  };
  /** w: {kind, id, rec, txid, at}, saved on this device so that closing the page is safe. */
  async function writing(w, state = 'chain') {
    if (state === 'chain' && (await me.keep.get('writing'))?.txid !== w.txid) await me.keep.set('writing', w);
    if (state !== 'chain') { await me.keep.del('writing'); await me.keep.del('plan'); }
    const T = WROTE[w.kind], lost = state === 'lost', landed = state === 'counts', leave = () => home();
    const go = lost ? ['Close', leave] : landed ? T.go || [`Approve this ${THIS}`, () => approve(w.id, w.rec.to)] : ['Close', leave];
    const waited = me.now() - w.at, late = !landed && !lost && waited > 3 * 3600;
    show('approval', el('span'), el('div', { class: `mark ${lost ? 'warn' : ''}` }, ring(w.id, 0, [], 204), el('span', { class: 'mid' }, icon(landed ? 'check' : lost ? 'alert' : 'clock', 58, 1.4))),
      el('div', { class: 'say', role: 'status' }, el('h1', {}, landed ? w.rec.addresses?.length === 0 ? 'Written to Dogecoin' : T.h : lost ? 'Nothing changed' : 'Waiting for Dogecoin'),
        el('p', { class: 'lead' }, landed ? w.kind === 'recovery' && (await pool.control(w.id)).pending ? 'Your relays have read it. It counts in about a week, and until then the old list does.' : T.p : lost ? 'Something else was written first, so Dogecoin passes this one over. Look at how things stand, then start again if you still want it.' : 'It is sent, not done. It counts once it is in a block that two of your relays have read, usually within a few minutes.')),
      !landed && facts([['Sent', new Date(w.at * 1000).toLocaleTimeString(undefined, { timeStyle: 'short' }) + (waited > 86400 ? `, ${day(w.at)}` : '')], ['Transaction', el('span', { class: 'address' }, w.txid || 'Unknown')]]),
      late && warn('This is taking much longer than usual. Your wallet may show whether it went through.'),
      el('div', { class: 'stack' }, btn(...go), late && btn('Stop waiting for it', async () => { await me.keep.del('writing'); home(); }, 'ghost'), !landed && !lost && el('p', { class: 'net-fee' }, 'You can close this. It carries on by itself.')));
    if (landed || lost) return;
    const at = document.querySelector('.approval');
    while (here(at)) {
      const f = await pool.fate(w.id, w.rec).catch(() => 'wait');
      if (here(at) && f !== 'wait') return writing(w, f);
      await new Promise((ok) => setTimeout(ok, 20000));
    }
  }

  // ---------- moving, and which posts stay ----------
  async function move() {
    const w = await me.keep.get('writing'); if (w) return writing(w);
    const go = btn('Ask the new wallet', () => start({ v: 1, ask: 'social.wallet.claim', id: me.id }, 'claim', { then: 'rotate' })), at = el('div'); go.disabled = true;
    const draw = () => show('explain', back(home), el('h1', {}, 'Move to another wallet'), el('p', { class: 'lead' }, 'Your identity, posts and followers go with you. Your Dogecoin doesn’t. It stays in this wallet.'),
      el('h2', {}, 'Where is the new wallet?'), pickWallet(draw), el('p', { class: 'note' }, el('span', { class: 'gold' }, icon('wallet')), el('span', {}, `Open ${walletName()} and switch to the new wallet first. It signs once, so that we know you can open it. That’s free and moves nothing.`)),
      el('p', { class: 'note' }, el('span', { class: 'warn' }, icon('eye')), el('span', {}, 'Everyone can see the new address too. A fresh one, only for this, is best.')), at, el('div', { class: 'stack end' }, go));
    draw();
    const why = clue(await status(me.id)); if (!here(go)) return;
    go.disabled = !!why; if (why) at.append(warn(why));
  }
  /** mode: 'rotate' (everything ticked) or 'recover' (nothing, because a thief's device may be listed). */
  async function keep(mode, id, claim) {
    const holder = el('div', {}, el('p', { class: 'lead', role: 'status' }, 'Asking the relays…')), moving = mode === 'rotate';
    show('explain', back(moving ? move : () => recover(id)), el('h1', {}, moving ? 'Whose posts stay yours?' : 'Which devices were yours?'), holder);
    if (moving) await pool.flush(me).catch(() => {});
    const c = await status(id), why = clue(c) || (c.controller === claim.to ? 'That is the wallet that controls this identity already.' : !moving && !c.recovery ? 'This identity has no helpers any more.' : '');
    if (why) return here(holder) && holder.replaceChildren(warn(why));
    const from = moving ? { prev: c.tip, seq: c.seq + 1, wallets: [c.controller] } : await startOf(rules, c.counted, c.first);
    const { list, answered } = await pool.devices(id, from.wallets), unsent = moving && (await me.outbox()).length; if (!here(holder)) return;
    if (answered < 2 || unsent) return holder.replaceChildren(warn(unsent ? 'Something you wrote hasn’t reached two relays yet. Wait for it, or it would be left behind.' : 'Fewer than two relays answered. Going on now could lose posts for good. Try again in a few minutes.'));
    const spoke = list.filter((d) => d.last), on = new Set(moving ? spoke.slice(0, KEEP).map((d) => d.dev) : []), count = el('p', { class: 'note' });
    const rows = await Promise.all(spoke.map(async (d) => { const box = el('input', { type: 'checkbox', onchange: () => { if (box.checked && on.size >= KEEP) { box.checked = false; count.textContent = `${KEEP} devices is the most.`; } else if (box.checked) on.add(d.dev); else on.delete(d.dev); } }); box.checked = on.has(d.dev);
      return el('label', { class: 'tick' }, box, el('span', { class: 'grow' }, el('strong', {}, d.dev === me.dev ? `This ${THIS}` : `Code ${await deviceCode(d.dev)}`), el('small', {}, `Approved ${day(d.ts)}${d.seen ? ` · last posted ${day(d.seen)}` : ''}${d.removed ? ' · removed' : ''}`))); }));
    const done = async () => {
      const kept = spoke.filter((d) => on.has(d.dev)).map(({ dev, last }) => ({ dev, last })).sort((a, b) => (a.dev < b.dev ? -1 : 1));
      if (moving) return confirmMove({ v: 1, ask: 'social.id.rotate', id, by: c.controller, seq: from.seq, prev: from.prev, claim, keep: kept }, c);
      const plan = { id, prev: from.prev, seq: from.seq, to: claim.to, keep: kept, ts: me.now(), need: c.recovery.need, helpers: c.recovery.addresses, sigs: [] };
      await me.keep.set('plan', plan); asking(plan);
    };
    holder.replaceChildren(...[el('p', { class: 'lead' }, !spoke.length ? 'No device has posted anything, so there is nothing to choose.' : moving ? 'Posts from a device you untick stop counting, for good.' : 'Tick only devices you know were yours. Posts from the others stop counting, for good.'),
      el('div', { class: 'who-helps' }, rows), count, spoke.length > KEEP && warn(`Only ${KEEP} devices can be kept, and you have ${spoke.length}.`),
      !moving && spoke.length > 0 && warn('A thief’s device may be in this list. Look at the dates: when did you last have your wallet to yourself?'),
      el('p', { class: 'note' }, el('span', { class: 'gold' }, icon('device')), el('span', {}, 'Ticked or not, every device needs a new approval afterwards.')), el('div', { class: 'stack' }, btn('Continue', done))].filter(Boolean));
  }
  function confirmMove(request, c) {
    sheet('Move your identity?', [el('p', { class: 'lead' }, 'To this wallet, which just signed:'), el('p', { class: 'address' }, request.claim.to), el('ul', { class: 'lines ruled' }, line('alert', 'warn', 'The old wallet loses control. It can’t take your identity back'),
      line('people', 'gold', c.recovery ? 'Your recovery helpers stay the same' : 'You have no recovery helpers, and moving doesn’t change that'), line('wallet', 'gold', 'The old wallet pays a network fee')), el('p', { class: 'lead' }, 'Which wallet controls it now?'), pickWallet(() => { document.querySelector('dialog')?.close(); confirmMove(request, c); })],
      (close) => [btn(`Sign in ${walletName()}`, () => { close(); start(request, 'rotate'); }), btn('Not yet', close, 'ghost')]);
  }

  // ---------- bringing an identity back: the owner ----------
  async function recover(id = '') {
    const w = await me.keep.get('writing'); if (w) return writing(w);
    const plan = await me.keep.get('plan'); if (plan && !id) return asking(plan);
    const q = input('r-id', 'Your old identity', { placeholder: 'ds1…' }), found = el('div', { role: 'status' }), err = el('p', { class: 'err', role: 'alert' }), next = el('div'); q.f.value = id;
    const look = async (e) => {
      e?.preventDefault(); err.textContent = ''; found.replaceChildren(); next.replaceChildren();
      const want = q.f.value.trim().match(/ds1[0-9a-f]{40}(?![0-9a-f])/)?.[0]; if (!want) { err.textContent = 'Type or paste the whole identity. It starts with ds1. Friends can copy it from your profile.'; return; }
      found.replaceChildren(el('p', { class: 'lead' }, 'Asking the relays…'));
      const [c, p] = [await status(want), await P.load(want)]; if (!here(found)) return;
      const why = clue(c), r = c.recovery, tell = why ? ['warn', 'alert', why] : r ? ['ok', 'check', `${r.need} of ${few(r.addresses.length, 'helper', 'helpers')} must sign.`] : ['err', 'x', 'No helpers were ever chosen. Without the old wallet or its backup, nobody can bring this identity back. Not us, not any relay.'];
      found.replaceChildren(el('div', { class: 'card pad' }, el('div', { class: 'helper' }, face(want, p.view?.pic, 64), el('span', { class: 'grow' }, el('strong', {}, p.view?.name || 'No name'), el('small', {}, shortId(want)))), el('p', { class: 'note' }, el('span', { class: tell[0] }, icon(tell[1])), el('span', {}, tell[2]))));
      if (why) return;
      if (!r) return next.replaceChildren(el('div', { class: 'stack' }, btn('Close', home, 'ghost')));
      const ask = () => next.replaceChildren(el('h2', {}, 'Where is your new wallet?'), pickWallet(ask), el('p', { class: 'note' }, el('span', { class: 'gold' }, icon('wallet')), el('span', {}, `Make it first, and back it up. Then open it in ${walletName()}. It signs once to show that you can open it.`)), el('div', { class: 'stack' }, btn('Ask the new wallet', () => start({ v: 1, ask: 'social.wallet.claim', id: want }, 'claim', { then: 'recover' }))));
      ask();
    };
    show('explain', back(home), el('h1', {}, 'Bring your identity back'), el('p', { class: 'lead' }, 'You need a new wallet, and the helpers you chose earlier.'), el('form', { novalidate: true, onsubmit: look }, q.box, err, el('div', { class: 'stack' }, el('button', { class: 'btn ghost' }, 'Look it up'))), found, next);
    if (id) look();
  }
  const recordOf = ({ id, prev, seq, to, keep: k, ts }) => ({ v: 1, action: 'social.id.recover', id, prev, seq, to, keep: k, ts });
  async function asking(plan, said = '') {
    const signed = plan.helpers.map((a) => plan.sigs.some((s) => s.by === a)), done = plan.sigs.length, ready = done >= plan.need, known = await names(), code = el('strong', { class: 'saycode' }, '…');
    const link = `${location.origin}${location.pathname}#help=${pack(recordOf(plan))}`, write = btn('Write it to Dogecoin', () => start({ v: 1, ask: 'social.id.write', id: plan.id, rec }, 'write')), at = el('div');
    const rec = { ...recordOf(plan), sigs: [...plan.sigs].sort((a, b) => (a.by < b.by ? -1 : 1)) };
    const over = async () => { await me.keep.del('plan'); recover(plan.id); };
    show('explain', back(home), el('div', { class: 'ring' }, ring(plan.id, plan.helpers.length, signed, 176)), el('div', { class: 'center', role: 'status' }, el('h1', {}, ready ? 'Enough helpers signed' : done ? `${done} signed, ${plan.need - done} to go` : `Ask ${few(plan.need, 'helper', 'helpers')}`), el('p', { class: 'lead' }, ready ? 'Now your new wallet writes it down.' : 'Send each one the request. Then call them, or meet, and read them the code.')),
      said && el('p', { class: 'said' }, said),
      !ready && el('div', { class: 'card pad' }, 'Read this to each helper', el('small', {}, 'By voice or in person, never in a message'), code),
      el('div', { class: 'who-helps' }, plan.helpers.map((a, i) => el('div', { class: 'helper' }, el('span', { class: signed[i] ? 'ok' : '' }, icon(signed[i] ? 'check' : 'clock')), el('span', { class: 'grow' }, el('strong', {}, known[a] || short(a))), el('small', { class: signed[i] ? 'ok' : '' }, signed[i] ? 'Signed' : 'Not yet')))),
      at, ready ? el('div', { class: 'stack' }, pickWallet(() => asking(plan)), write, el('p', { class: 'net-fee' }, 'Your new wallet pays the network fee, so it needs a little Dogecoin.')) : el('div', { class: 'stack' }, btn('Send the request', (e) => send(link, e.target, 'Help me get my ÐSocial identity back')), btn('Add a helper’s answer', () => paste(plan), 'ghost')),
      el('button', { type: 'button', class: 'link', onclick: () => sheet('Start over?', [el('p', { class: 'lead' }, 'The code changes, and signatures you already have no longer fit.')], (close) => [btn('Start over', () => { close(); over(); }, 'red'), btn('Keep going', close, 'ghost')]) }, 'Start over'));
    write.disabled = true;
    if (!ready) spoken(rules, rec).then((x) => { code.textContent = groups(x); code.setAttribute('aria-label', [...x].join(' ')); });
    const c = await status(plan.id); if (!here(at)) return;
    const from = c.sure && await startOf(rules, c.counted, c.first), same = from && from.prev === plan.prev && c.recovery?.need === plan.need && c.recovery.addresses.join() === plan.helpers.join();
    if (c.sure && !same) return at.append(warn('The helpers or the identity changed on Dogecoin since you started, so this can’t count any more. Start over.'));
    if (!c.sure) return at.append(warn(clue(c)));
    write.disabled = false;
  }
  function paste(plan) {
    const f = el('textarea', { id: 'r-a', rows: 4, spellcheck: 'false' }), err = el('p', { class: 'err', role: 'alert' });
    sheet('Add a helper’s answer', [el('div', { class: 'field' }, el('label', { for: 'r-a' }, 'Paste what they sent you'), f), err], (close) => [btn('Add it', async () => {
      let a; try { a = unpack(/DSA1\.([\w-]+)/.exec(f.value)[1]); } catch { err.textContent = 'That isn’t a helper’s answer. It starts with DSA1.'; return; }
      const fits = plan.helpers.includes(a?.by) && typeof a.sig === 'string' && await core.verifyMessage(a.by, rules.recordText(recordOf(plan)), a.sig).catch(() => false);
      if (!fits) { err.textContent = plan.helpers.includes(a?.by) ? 'That signature is for another request. Ask them to open your newest one.' : 'That isn’t from one of your helpers’ wallets.'; return; }
      close(); plan = { ...plan, sigs: [...plan.sigs.filter((s) => s.by !== a.by), { by: a.by, sig: a.sig }] };
      await me.keep.set('plan', plan); asking(plan, 'That signature fits.');
    }), btn('Cancel', close, 'ghost')]);
  }

  // ---------- bringing an identity back: a helper ----------
  /** The request in the address, if there is one. Kept for this tab, because OG Wallet is a page away. */
  function helpAsked() {
    const h = new URLSearchParams(location.hash.slice(1)).get('help'); if (!h) return null;
    history.replaceState(null, '', location.pathname);
    try { return unpack(h); } catch { return {}; }
  }
  async function assist(q) {
    const holder = el('div', {}, el('p', { class: 'lead', role: 'status' }, 'Asking the relays…')), not = (t) => holder.replaceChildren(el('h1', {}, 'This request can’t be signed'), el('p', { class: 'lead' }, t), el('div', { class: 'stack' }, btn('Close', home, 'ghost')));
    show('explain', holder);
    if (!isId(q?.id)) return not('It is damaged. Ask for it again.');
    const [c, p] = [await status(q.id), await P.load(q.id)]; if (!here(holder)) return;
    if (!c.sure) return not(clue(c));
    if (!c.recovery) return not('That identity has no helpers.');
    const request = { ...q, v: 1, ask: 'social.id.recover', helpers: c.recovery.addresses }, clean = readRequest(request), from = await startOf(rules, c.counted, c.first);
    if (!clean || !await core.isAddress(clean.to)) return not('It is damaged. Ask for it again.');
    if (clean.prev !== from.prev || clean.seq !== from.seq) return not('Something changed on Dogecoin since it was made. Ask for a new one.');
    const { ask, helpers: _, ...fields } = clean, right = spoken(rules, { v: 1, action: ask, ...fields }), name = p.view?.name;
    const err = el('p', { class: 'err', role: 'alert' }), code = input('a-c', 'The code they read to you', { inputmode: 'numeric', maxlength: 20, placeholder: 'Twelve digits', class: 'digits', oninput: async () => {
      const d = code.f.value.replace(/\D/g, ''); sign.disabled = true; err.textContent = '';
      if (d.length < 12) return;
      const good = d === await right; if (code.f.value.replace(/\D/g, '') !== d) return;
      sign.disabled = !good; if (!good) err.textContent = 'That isn’t the code for this request. Don’t sign. Ask them to check.';
    } }), sign = btn(`Sign in ${walletName()}`, () => start(request, 'help')); sign.disabled = true;
    holder.replaceChildren(el('div', { class: 'helper' }, face(q.id, p.view?.pic, 84), el('div', { class: 'grow' }, el('small', {}, 'You are a helper'), el('h1', {}, name ? `Is this really ${name}?` : 'Is this really them?'))),
      el('div', { class: 'card pad warnbox warnline' }, el('span', { class: 'warn' }, icon('phone', 23)), el('div', {}, el('strong', {}, 'Call or meet them before you sign'), el('p', {}, 'A message proves nothing. A thief may be writing from their accounts. Use a number you already had.'))),
      facts([['Identity', el('span', { class: 'address' }, q.id)], ['Moves to', el('span', { class: 'address' }, clean.to)], ['Keeps', clean.keep.length ? `Posts from ${few(clean.keep.length, 'device', 'devices')}` : 'No earlier posts'], ['Takes', `${c.recovery.need} of ${few(c.recovery.addresses.length, 'helper', 'helpers')}`]]),
      code.box, err, pickWallet(() => { sign.textContent = `Sign in ${walletName()}`; for (const b of holder.querySelectorAll('.pick')) b.setAttribute('aria-pressed', String(b.textContent === walletName())); }), el('div', { class: 'stack' }, sign, btn('I’m not sure, don’t sign', home, 'ghost')));
  }
  function assisted({ by, sig }, request) {
    show('explain', el('div', { class: 'ring' }, ring(request.id, request.helpers.length, request.helpers.map((a) => a === by))), el('div', { class: 'center', role: 'status' }, el('h1', {}, 'You signed'), el('p', { class: 'lead' }, 'Send your answer back to them. Nothing changes until enough helpers have signed.')),
      el('ul', { class: 'lines ruled' }, line('check', 'ok', 'Nothing of yours moved, and it cost nothing'), line('alert', 'warn', 'Once sent, your signature can’t be taken back. If you have doubts now, don’t send it')),
      el('div', { class: 'stack end' }, btn('Send my answer back', (e) => send(`DSA1.${pack({ by, sig })}`, e.target, 'My answer')), btn('Close', home, 'ghost')));
  }

  /** What a wallet answered. Everything in it is checked here, whoever brought it. */
  async function answered(t, record, txid) {
    const q = t.request, no = () => { throw new Error('That isn’t what this page asked for. Start again.'); };
    if (t.kind === 'claim') {
      const c = readClaim(record);
      if (!c || c.id !== q.id || !await core.isAddress(c.to) || !await claimHolds(c, me.now())) no();
      return keep(t.then, q.id, c);
    }
    if (t.kind === 'help') {
      const { ask, helpers: _, v, ...rest } = q;
      if (!q.helpers.includes(record?.by) || typeof record.sig !== 'string' || !await core.verifyMessage(record.by, rules.recordText({ v: 1, action: ask, ...rest }), record.sig).catch(() => false)) no();
      return assisted(record, q);
    }
    const { type } = await rules.checkValue(record, me.now());
    const same = (...f) => f.every((k) => JSON.stringify(record[k]) === JSON.stringify(q[k]));
    if (type !== 'record' || record.id !== q.id || typeof txid !== 'string' || !/^[0-9a-f]{64}$/.test(txid)) no();
    if (t.kind === 'recovery' && !(record.action === q.ask && same('by', 'seq', 'prev', 'addresses', 'need'))) no();
    if (t.kind === 'rotate' && !(record.action === q.ask && same('by', 'seq', 'prev', 'keep') && record.to === q.claim.to)) no();
    if (t.kind === 'write' && rules.recordText(record) !== rules.recordText(q.rec)) no();
    return writing({ kind: t.kind === 'write' ? 'recover' : t.kind, id: q.id, rec: record, txid, at: me.now() });
  }
  return { helpers, move, recover, assist, helpAsked, answered, writing, kinds: { recovery: 'A new list of recovery helpers', claim: 'Showing that you can open this wallet', rotate: 'Moving your identity to another wallet', help: 'Your signature as a helper', write: 'Writing your recovery to Dogecoin' } };
}
