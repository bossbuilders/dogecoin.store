// Tokens in ÐWallet: the status line, DRC-20 and Dunes balances, sending them, and "Your Ðnode".
// Balances are only shown when the store's indexer is sure. Nothing here is guessed.
import * as W from './core.js';
import * as V from './vault.js';

const $ = (s) => document.querySelector(s);
const el = (tag, text, cls) => { const e = document.createElement(tag); if (text != null) e.textContent = text; if (cls) e.className = cls; return e; };
const num = (n) => Number(n).toLocaleString();
export const units = (n, dec) => { const [a, b] = W.fromUnits(n, dec).split('.'); return a.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (b ? `.${b}` : ''); };
const short = (a) => `${a.slice(0, 6)}…${a.slice(-4)}`;

let app = null, state = null, held = [], open = null, ready = null;
// app: { keys(), show(view), home(), msg(text, isError), doge(koinu), busy(button, fn), insPrice(size), sendChain(job), checkAddress(to), sent(txid) }
export function setup(a) {
  app = a;
  $('#tk-back').addEventListener('click', () => { open = ready = null; app.show('home'); app.home(); });
  $('#tk-review').addEventListener('click', (e) => app.busy(e.target, review));
  $('#tk-edit').addEventListener('click', () => { ready = null; $('#tk-form').classList.remove('hidden'); $('#tk-check').classList.add('hidden'); });
  $('#tk-go').addEventListener('click', (e) => app.busy(e.target, () => ready && ready()));
  $('#tk-all').addEventListener('click', () => { $('#tk-amt').value = W.fromUnits(open.free, open.decimals); });
}
const places = () => { const k = app.keys(); return [['Spending', k.spend], ['Vault', k.vault]].filter(([, x]) => x); };
const plans = () => V.notes().tokenSends || {};
const plan = (id, p) => V.note((n) => { n.tokenSends = { ...(n.tokenSends || {}) }; if (p) n.tokenSends[id] = p; else delete n.tokenSends[id]; });

// ---------- status line and node panel ----------
export function statusText(s) {
  if (s.state === 'ready') return [s.both ? '✓ Up to date · checked by two indexers' : '✓ Up to date', 'ok'];
  if (s.state === 'behind') return [`Catching up: ${num(s.behind)} blocks to go. New Doginals and tokens show once it’s done.`, 'wait'];
  if (s.state === 'disagree') return ['Two indexers gave different answers, so balances are hidden and the coins in question are kept aside.', 'off'];
  if (s.indexers) return ['Waiting for a second indexer to confirm. Coins under Ð 1 are kept aside so nothing is spent by mistake.', 'off'];
  return ['Doginal check is offline. Coins under Ð 1 are kept aside so nothing is spent by mistake.', 'off'];
}
export async function refresh() {
  const line = $('#h-status'), mine = app.keys();
  try { state = await V.indexer(); } catch { state = { state: 'off', tokens: false, network: false }; }
  if (app.keys() !== mine) return;                                             // locked or switched while waiting
  const [text, cls] = statusText(state);
  line.textContent = text; line.className = `dsw-state ${cls}`;
  await Promise.all([list(), nodes().catch(() => {})]);
}
async function nodes() {
  const mine = app.keys(), all = [];
  if (state.network) for (const [, k] of places()) all.push(...(await V.myNodes({ address: k.address, ...await W.signAction(k, { action: 'wallet.nodes' }) })).nodes);
  if (app.keys() !== mine) return;
  $('#h-node').classList.toggle('hidden', !all.length);
  const ul = $('#h-node-list'); ul.textContent = '';
  for (const n of all) {
    const li = el('li'), box = el('div'), sync = n.height == null ? 'no Dogecoin height yet' : !n.tip ? `block ${num(n.height)}`
      : n.tip - n.height <= 2 ? 'fully synced' : `syncing: ${num(n.height)} of ${num(n.tip)} (${Math.floor(100 * n.height / n.tip)}%)`;
    box.append(el('b', n.name), el('div', sync, 'small muted'));
    if (n.media) box.append(el('div', { on: 'Carries ÐMedia calls', coordinator: 'Carries ÐMedia calls · coordinator', waiting: 'ÐMedia on · waiting to be trusted' }[n.media] || '', 'small muted'));
    if (n.indexer && n.index_behind != null) box.append(el('div', n.index_behind <= 2 ? 'Indexer up to date' : `Indexer ${num(n.index_behind)} blocks behind`, 'small muted'));
    li.append(box, el('span', n.online ? 'Online' : 'Offline', `small ${n.online ? 'dsw-on' : 'muted'}`)); ul.append(li);
  }
}

// ---------- balances ----------
async function load() {
  const rows = [], transfers = []; let more = false;
  for (const [where, key] of places()) {
    const t = await V.tokens(key.address);
    more ||= t.more;
    for (const b of t.drc20) if (b.total !== '0') rows.push({ kind: 'drc20', name: b.ticker, decimals: b.decimals, total: BigInt(b.total), waiting: BigInt(b.waiting), free: BigInt(b.available), where, key });
    for (const x of t.transfers) transfers.push({ ...x, where, key, decimals: t.drc20.find((b) => b.ticker === x.ticker)?.decimals });
    const dunes = new Map();
    for (const c of t.dune_coins) for (const d of c.dunes) {
      const r = dunes.get(d.id) || { kind: 'dune', id: d.id, name: d.dune, decimals: d.decimals, total: 0n, waiting: 0n, free: 0n, where, key };
      r.total += BigInt(d.amount); r.free = r.total; dunes.set(d.id, r);
    }
    rows.push(...dunes.values());
  }
  return { rows, transfers, more };
}
async function list() {
  const card = $('#h-tokens'), ul = $('#tk-list'), note = $('#tk-status'), go = $('#tk-pending'), mine = app.keys();
  card.classList.toggle('hidden', !state.tokens); ul.textContent = go.textContent = ''; held = [];
  if (!state.tokens) return;
  if (state.state !== 'ready') { note.textContent = state.state === 'behind' ? 'Hidden until the indexer has caught up. Your tokens are safe.' : 'Hidden until they can be confirmed. Your tokens are safe.'; return; }
  note.textContent = 'Looking…';
  let got;
  try { got = await load(); } catch (e) { if (app.keys() === mine) note.textContent = e.message; return; }
  if (app.keys() !== mine) return;
  ul.textContent = go.textContent = ''; held = got.rows;
  note.textContent = got.more ? 'Showing the first ones only.' : held.length ? '' : 'None yet. DRC-20 and Dunes sent to your addresses show here.';
  for (const r of held) {
    const li = el('li'), b = el('button', null, 'dsw-tok'), left = el('span'), right = el('span', units(r.total, r.decimals), 'amt');
    b.type = 'button';
    left.append(el('b', r.name), el('span', `${r.kind === 'dune' ? 'Dune' : 'DRC-20'} · ${r.where}${r.waiting ? ` · ${units(r.waiting, r.decimals)} set aside to send` : ''}`, 'small muted'));
    b.append(left, right); b.addEventListener('click', () => view(r)); li.append(b); ul.append(li);
  }
  await pending(got.transfers, mine);
}

// DRC-20 set aside with a recipient in mind, waiting for its second step.
async function pending(transfers, mine) {
  const go = $('#tk-pending'), todo = plans();
  for (const [id, p] of Object.entries(todo)) {
    const at = places().find(([, k]) => k.address === p.from); if (!at) continue;     // belongs to another account on this device
    const t = transfers.find((x) => x.id === id), li = el('li'), box = el('div');
    box.append(el('b', `${p.shown} ${p.ticker}`), el('div', `to ${short(p.to)}`, 'small muted')); li.append(box);
    if (t) {
      const b = el('button', 'Send now (step 2)', 'btn sm'); b.type = 'button';
      b.addEventListener('click', (e) => app.busy(e.target, () => finish(id))); li.append(b);
    } else {
      box.append(el('div', 'Waiting for the next block. This takes a minute or two.', 'small muted'));
      // The Doginal arrived but the indexer doesn't count it: the balance wasn't there, so nothing was set aside.
      const seen = await V.doginals(p.from).catch(() => null);
      if (app.keys() !== mine) return;
      const d = seen?.doginals.find((x) => x.id === id);
      if (d ? !d.transfer : seen && !seen.unknown && Date.now() - p.at > 3 * 3600 * 1000) {
        box.lastChild.textContent = d ? 'This one didn’t count: the balance wasn’t available. No tokens moved.' : 'This has already been sent, or never arrived.';
        const x = el('button', 'Clear', 'btn sm ghost'); x.type = 'button'; x.addEventListener('click', () => { plan(id, null); list(); }); li.append(x);
      }
    }
    go.append(li);
  }
}

// ---------- one token ----------
function rowsInto(dl, rows) { dl.textContent = ''; for (const [k, v] of rows) dl.append(el('dt', k), el('dd', v)); }
function view(r) {
  open = r; ready = null; app.show('token');
  $('#tk-name').textContent = r.name;
  const about = [['Kind', r.kind === 'dune' ? 'Dune' : 'DRC-20'], ['Where', r.where], ['You have', units(r.total, r.decimals)]];
  if (r.kind === 'drc20') about.push(['Ready to use', units(r.free, r.decimals)], ['Set aside to send', units(r.waiting, r.decimals)]);
  rowsInto($('#tk-about'), about);
  $('#tk-to').value = $('#tk-amt').value = '';
  $('#tk-how').textContent = r.kind === 'dune' ? 'Sent in one payment. ÐWallet checks that none go missing before it sends.'
    : 'DRC-20 takes two steps. First ÐWallet sets the amount aside with a small inscription. Once that’s in a block, you press Send.';
  $('#tk-form').classList.remove('hidden'); $('#tk-check').classList.add('hidden');
}
async function review() {
  const to = $('#tk-to').value.trim(), warn = await app.checkAddress(to);
  if (to === open.key.address) throw new Error('These tokens are already on that address.');
  const n = W.toUnits($('#tk-amt').value, open.decimals);
  if (n <= 0n) throw new Error('Type an amount above zero.');
  if (n > open.free) throw new Error(`You have ${units(open.free, open.decimals)} ready to use.`);
  const rows = await (open.kind === 'dune' ? reviewDune(to, n) : reviewDrc20(to, n));
  rowsInto($('#tk-sum'), rows);
  $('#tk-warn').textContent = warn.text; $('#tk-warn').classList.toggle('hidden', !warn.text); $('#tk-warn').classList.toggle('bad', warn.bad);
  $('#tk-form').classList.add('hidden'); $('#tk-check').classList.remove('hidden');
}

async function reviewDune(to, n) {
  const r = open, spend = app.keys().spend;
  const [t, there, pay] = [await V.tokens(r.key.address), await V.coins(r.key.address), await V.coins(spend.address)];
  // Both lists have to know the coin: the indexer for what's on it, the explorer for its value and that it's unspent.
  const coins = t.dune_coins.map((c) => ({ ...there.coins.find((u) => u.txid === c.txid && u.vout === c.vout), dunes: c.dunes })).filter((c) => c.txid);
  const p = await W.buildDuneSend({ holdKey: r.key, coins, id: r.id, amount: n, to, payKey: spend, payUtxos: pay.coins });
  $('#tk-go').textContent = 'Send now';
  ready = async () => {
    const s = await V.send(p.hex, app.own(), `Sent ${units(n, r.decimals)} ${r.name}`, { dunes: true });
    ready = null; V.markSent(to); app.sent(s.txid);
  };
  return [['You send', `${units(n, r.decimals)} ${r.name}`], ['To', to], ['You keep', `${units(r.total - n, r.decimals)} ${r.name}`], ['Network fee', app.doge(p.fee)], ['Travels with it', app.doge(W.INS_MIN)]];
}

async function reviewDrc20(to, n) {
  const r = open, spend = app.keys().spend, shown = units(n, r.decimals), amt = W.fromUnits(n, r.decimals);
  if (V.notes().inscribing) throw new Error('Finish the last inscription first (on the home screen).');
  // What's already on its way but not counted yet would make this one fail, and cost a fee for nothing.
  const same = Object.values(plans()).filter((p) => p.from === r.key.address && p.ticker === r.name);
  if (same.length) {
    const now = await V.tokens(r.key.address), busy = Object.entries(plans()).filter(([id, p]) => p.from === r.key.address && p.ticker === r.name && !now.transfers.some((x) => x.id === id));
    if (busy.length) throw new Error(`Another ${r.name} send is still waiting for its block. Try again after that.`);
  }
  const c = await V.coins(spend.address), data = W.drc20Transfer(r.name, amt);
  const b = await W.buildInscription({ key: spend, utxos: c.coins, to: r.key.address, contentType: 'text/plain;charset=utf-8', data, storeFee: app.insPrice(data.length) });
  if (W.hex(W.readInscription(b.hexes).data) !== W.hex(data)) throw new Error('Self-check failed. Nothing was sent.');
  const step2 = W.relayFee(W.estimateSize(2, [new Uint8Array(25), new Uint8Array(25)]), 1), left = V.summarize(c.coins).free - b.total;
  if (left < step2) throw new Error(`You need about ${app.doge(b.total + step2)} for both steps.`);
  $('#tk-go').textContent = 'Set aside (step 1 of 2)';
  ready = async () => {
    const id = b.id;
    ready = null;
    plan(id, { ticker: r.name, amount: n.toString(), shown, to, from: r.key.address, at: Date.now() });
    V.note((x) => { x.inscribing = { hexes: b.hexes, sent: 0, id, name: `${shown} ${r.name} to send`, token: true }; });
    try { await app.sendChain(V.notes().inscribing); } catch (e) { app.msg(`${e.message} Use “Finish the last inscription” on the home screen.`, true); return; }
    app.show('home'); await app.home();
    app.msg('Step 1 is done. Once it’s in a block (a minute or two), press “Send now” under Tokens. Nothing has left your wallet yet.');
  };
  const rows = [['You send', `${shown} ${r.name}`], ['To', to], ['Step 1: set aside', app.doge(b.total)]];
  if (b.platformFee) rows.push(['Included for Dogecoin.Store', app.doge(b.platformFee)]);
  return [...rows, ['Step 2: send', app.doge(step2)], ['Total cost (about)', app.doge(b.total + step2)]];
}

// Step 2: send the Doginal that carries the amount. Everything is read again first.
async function finish(id) {
  const p = plans()[id], place = places().find(([, k]) => k.address === p?.from); if (!place) throw new Error('That send isn’t for this wallet.');
  const key = place[1], spend = app.keys().spend, warn = await app.checkAddress(p.to);
  const t = (await V.tokens(key.address)).transfers.find((x) => x.id === id);
  if (!t) throw new Error('That amount isn’t set aside any more. Refresh and look again.');
  if (t.ticker !== p.ticker || t.amount !== p.amount) throw new Error('The indexer reports a different amount than you set aside. Nothing was sent.');
  const there = await V.coins(key.address), pay = key === spend ? there : await V.coins(spend.address);
  const coin = there.coins.find((c) => c.txid === t.txid && c.vout === t.vout);
  if (!coin) throw new Error('That coin isn’t confirmed yet. Try again in a minute.');
  if (coin.dunes === true) throw new Error('That coin also holds Dunes, which would go along. Send the Dunes away first.');
  const on = (await V.doginals(key.address)).doginals.filter((d) => d.txid === t.txid && d.vout === t.vout);
  if (on.length !== 1 || on[0].id !== id) throw new Error('That coin holds more than this one Doginal. Send it from the Doginals list instead.');
  const s = await W.buildDoginalSend({ insKey: key, ins: coin, payKey: spend, payUtxos: pay.coins, to: p.to });
  if (!confirm(`${warn.text ? `${warn.text}\n\n` : ''}Send ${p.shown} ${p.ticker} to ${p.to}? Network fee ${app.doge(s.fee)}. This can’t be undone.`)) return;
  const r = await V.send(s.hex, app.own(), `Sent ${p.shown} ${p.ticker}`);
  plan(id, null); V.markSent(p.to); app.sent(r.txid);
}

// "Move everything to a new key" moves coins. DRC-20 balances belong to the address, not to a coin, so they stay behind.
export async function staysBehind() {
  if (!state?.tokens) return null;
  try { return (await load()).rows.filter((r) => r.kind === 'drc20' && r.free > 0n).map((r) => `${units(r.free, r.decimals)} ${r.name}`); } catch { return null; }
}
