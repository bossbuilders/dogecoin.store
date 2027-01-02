// DogeWorld in ÐWallet (beta): who you are in the world, and signing and paying for world actions.
// Every action is signed with your own key and inscribed by your wallet; its fee goes to the world's fee address inside
// that same inscription. The world itself is run by Ðnodes from Dogecoin's blocks; this page only asks them.
import * as W from './core.js';
import * as V from './vault.js';

const $ = (s) => document.querySelector(s);
const el = (tag, text, cls) => { const e = document.createElement(tag); if (text != null) e.textContent = text; if (cls) e.className = cls; return e; };
const short = (a) => (a ? `${a.slice(0, 6)}…${a.slice(-4)}` : '');
const MAX_SENT = 20;

let app = null, g = null, mine = [], status = null;
// app: { keys(), show(view), home(), msg(text, isError), doge(koinu), busy(button, fn), sendChain(job), insTo(), own() }
export function setup(a) {
  app = a;
  $('#h-world-open').addEventListener('click', () => { app.show('world'); draw(); refresh().catch((e) => app.msg(e.message, true)); });
  $('#wo-back').addEventListener('click', () => { app.show('home'); app.home(); });
  $('#wo-refresh').addEventListener('click', (e) => app.busy(e.target, refresh));
  $('#wo-cit-go').addEventListener('click', (e) => app.busy(e.target, () => act([{ action: 'citizen.register', fields: nameField() }])));
  $('#wo-ent-go').addEventListener('click', (e) => app.busy(e.target, () => act([{ action: 'ent.register', fields: { charter: pick('#wo-ent-pick') } }])));
  $('#wo-ew-go').addEventListener('click', (e) => app.busy(e.target, () => act([{ action: 'exec.wallet', fields: { n: Number(pick('#wo-ew-pick')), wallet: wallet('#wo-ew-to') } }])));
  $('#wo-nw-go').addEventListener('click', (e) => app.busy(e.target, () => act([{ action: 'ent.wallet', fields: { charter: pick('#wo-nw-pick'), wallet: wallet('#wo-nw-to') } }])));
  $('#wo-is-col').addEventListener('click', (e) => app.busy(e.target, () => issue(colRecord())));
  $('#wo-is-ent').addEventListener('click', (e) => app.busy(e.target, () => issue(entRecord())));
  $('#wo-is-geo').addEventListener('click', (e) => app.busy(e.target, () => issue(geoRecord())));
}

// ---------- what the world knows about this wallet ----------
export async function refresh() {
  const keys = app.keys();
  try { g = (await V.worldGenesis()).genesis; } catch { g = null; }
  $('#h-world').classList.toggle('hidden', !g);
  if (!g || app.keys() !== keys) return;
  const addrs = app.own();
  try {
    status = await V.world('status');
    mine = await Promise.all(addrs.map((a) => V.world(`address/${a}`)));
  } catch (e) {
    status = null; mine = [];
    $('#h-world-line').textContent = e.message;
    return;
  }
  if (app.keys() !== keys) return;
  forgetCounted();
  const me = mine.find((m) => m.citizen), ex = mine.flatMap((m) => m.executives), en = mine.flatMap((m) => m.enterprises.filter((x) => x.registered != null));
  $('#h-world-line').textContent = [me ? `Citizen ${me.citizen.name || short(me.address)}` : 'Not a citizen yet',
    ex.length ? `${ex.length} executive${ex.length > 1 ? 's' : ''}` : '', en.length ? `${en.length} enterprise${en.length > 1 ? 's' : ''}` : ''].filter(Boolean).join(' · ');
  draw();
  await sentList();
}

const fee = (action) => BigInt(g.fees[action] ?? g.fees.default);
const holdsAt = (list) => list.flatMap((m) => m.address ? [[m.address, m]] : []);
function draw() {
  if (!g) return;
  const n = (k, one, many) => `${status[k]} ${status[k] === 1 ? one : many}`;
  $('#wo-state').textContent = status ? `Block ${Number(status.height).toLocaleString()} · ${n('citizens', 'citizen', 'citizens')} · ${n('executives', 'executive', 'executives')} · ${n('enterprises', 'enterprise', 'enterprises')} · beta, checked by one node so far`
    : 'No node that runs DogeWorld answered yet.';
  const you = $('#wo-you'); you.textContent = '';
  for (const [addr, m] of holdsAt(mine)) {
    if (!m.citizen && !m.executives.length && !m.enterprises.length) continue;
    const box = el('div', null, 'dsw-card');
    box.append(el('b', addr === app.keys().spend.address ? 'Spending address' : 'Vault address'), el('div', addr, 'small muted'));
    if (m.citizen) box.append(el('div', `Citizen: ${m.citizen.name || '(no name)'} · since block ${m.citizen.since.toLocaleString()}`));
    for (const e of m.executives) box.append(el('div', `DOGExecutive #${String(e.n).padStart(4, '0')}${e.holder === addr ? '' : ' (its wallet)'}${e.wallet ? ` · wallet ${short(e.wallet)}` : ''}`));
    for (const e of m.enterprises) box.append(el('div', `${e.name} (${(g.industries.find((i) => i.code === e.industry) || {}).name || e.industry}) · ${e.registered == null ? 'charter, not registered yet' : `#${e.n}, registered`}${e.wallet ? ` · wallet ${short(e.wallet)}` : ''}`));
    you.append(box);
  }
  if (!you.children.length) you.append(el('p', 'Nothing in the world yet for this wallet.', 'small muted'));
  const isCit = mine.some((m) => m.citizen && m.address === app.keys().spend.address);
  $('#wo-cit').classList.toggle('hidden', isCit);
  $('#wo-cit-fee').textContent = app.doge(fee('citizen.register'));
  const charters = holdsAt(mine).flatMap(([a, m]) => m.enterprises.filter((e) => e.holder === a && e.registered == null).map((e) => [e.charter, `${e.name} (#${e.n})`]));
  fill('#wo-ent-pick', charters, '#wo-ent', 'ent.register', '#wo-ent-fee');
  fill('#wo-ew-pick', holdsAt(mine).flatMap(([a, m]) => m.executives.filter((e) => e.holder === a).map((e) => [String(e.n), `#${String(e.n).padStart(4, '0')}`])), '#wo-ew', 'exec.wallet', '#wo-ew-fee');
  fill('#wo-nw-pick', holdsAt(mine).flatMap(([a, m]) => m.enterprises.filter((e) => e.holder === a && e.registered != null).map((e) => [e.charter, e.name])), '#wo-nw', 'ent.wallet', '#wo-nw-fee');
  const issuer = issuerKey();
  $('#wo-issuer').classList.toggle('hidden', !issuer);
  if (issuer) {
    const sel = $('#wo-is-ind'); if (!sel.options.length) for (const i of g.industries) sel.append(new Option(i.name, i.code));
  }
}
function fill(sel, rows, card, action, feeEl) {
  const s = $(sel); s.textContent = '';
  for (const [v, t] of rows) s.append(new Option(t, v));
  $(card).classList.toggle('hidden', !rows.length);
  $(feeEl).textContent = app.doge(fee(action));
}
const pick = (sel) => { const v = $(sel).value; if (!v) throw new Error('Choose one first.'); return v; };
async function wallet(sel) {
  const a = $(sel).value.trim();
  if (!(await W.isAddress(a))) throw new Error('That isn’t a Dogecoin address.');
  return a;
}
function nameField() {
  const n = $('#wo-cit-name').value.trim();
  if ([...n].length > 40) throw new Error('A name of up to 40 characters.');
  return n ? { name: n } : {};
}

// ---------- signing, paying and inscribing ----------
// Which of this wallet's keys holds what an action is about (a card or a charter must be held by the signer).
function signerFor(action, fields) {
  const k = app.keys(), byAddr = (a) => [k.spend, k.vault].find((x) => x && x.address === a);
  if (action === 'exec.wallet') return byAddr(mine.flatMap((m) => m.executives).find((e) => e.n === fields.n)?.holder);
  if (action === 'ent.register' || action === 'ent.wallet') return byAddr(mine.flatMap((m) => m.enterprises).find((e) => e.charter === fields.charter)?.holder);
  return k.spend;
}
const lastNonce = (addr) => Math.max(mine.find((m) => m.address === addr)?.nonce || 0, (V.notes().worldNonce || {})[addr] || 0);

async function act(list) {
  if (!g || !status) throw new Error('No node that runs DogeWorld answered yet. Try again in a minute.');
  const ts = Math.floor(Date.now() / 1000), used = {}, acts = [];
  for (const { action, fields: f } of list) {
    const fields = await f;
    for (const [k, v] of Object.entries(fields)) if (v instanceof Promise) fields[k] = await v;
    const key = signerFor(action, fields);
    if (!key) throw new Error('This wallet doesn’t hold what that action is about.');
    const n = (used[key.address] ?? lastNonce(key.address)) + 1;
    used[key.address] = n;
    acts.push(await W.signWorldAction(key, action, fields, n, ts));
  }
  const total = W.actionFees(g.fees, acts);
  const data = new TextEncoder().encode(W.actionBatch(acts));
  const c = await V.coins(app.keys().spend.address);
  const built = await W.buildInscription({ key: app.keys().spend, utxos: c.coins, to: app.insTo(), contentType: 'application/json', data,
    storeFee: total > 0n ? { address: g.fee_address, koinu: total } : null });
  const what = acts.map((a) => ({ 'citizen.register': 'become a citizen', 'ent.register': 'register an enterprise', 'exec.wallet': 'name an executive’s wallet', 'ent.wallet': 'name an enterprise’s wallet' }[a.action] || a.action)).join(', ');
  if (!confirm(`DogeWorld (beta): ${what}.\n\nWorld fee ${app.doge(total)} to the world's fee address, plus about ${app.doge(built.fee)} for the Dogecoin network. `
    + 'This is a permanent, public inscription. Fees aren’t refunded if an action doesn’t count (for example if something changed first).')) return;
  const id = await app.sendChain({ hexes: built.hexes, name: 'DogeWorld action', world: true });
  V.note((n) => {
    n.worldNonce = { ...(n.worldNonce || {}), ...used };
    n.worldSent = [{ id, what, at: Date.now() }, ...(n.worldSent || [])].slice(0, MAX_SENT);
  });
  app.msg('Sent. The world counts it once a node has read its block, usually within a few minutes.');
  await sentList();
}

// Nonces are kept on this device only until the world has counted them.
function forgetCounted() {
  V.note((n) => {
    for (const [a, k] of Object.entries(n.worldNonce || {})) if ((mine.find((m) => m.address === a)?.nonce || 0) >= k) delete n.worldNonce[a];
  });
}

async function sentList() {
  const ul = $('#wo-sent'), list = V.notes().worldSent || [];
  ul.textContent = '';
  $('#wo-sent-card').classList.toggle('hidden', !list.length);
  for (const s of list.slice(0, 8)) {
    const li = el('li'), state = el('span', '…', 'small muted');
    li.append(el('span', `${s.what} · ${new Date(s.at).toLocaleString()}`), state);
    ul.append(li);
    V.world(`rejected/${s.id}`).then((r) => {
      if (!r.seen) { state.textContent = 'Waiting for a block'; return; }
      if (!r.rejected.length) { state.textContent = '✓ Counted'; state.className = 'small dsw-on'; return; }
      state.textContent = `Didn’t count: ${r.rejected.map((x) => x.reason).join('; ')}`; state.className = 'small';
    }).catch(() => { state.textContent = 'Can’t check right now'; });
  }
}

// ---------- the issuer's records (only shown to the issuer's own wallet) ----------
function issuerKey() {
  const k = app.keys();
  return g && [k.spend, k.vault].find((x) => x && x.address === g.issuer);
}
function colRecord() {
  const ids = $('#wo-is-cards').value.split(/\s+/).filter(Boolean), first = Number($('#wo-is-first').value || 1);
  if (!ids.length || ids.some((i) => !/^[0-9a-f]{64}i\d{1,6}$/.test(i))) throw new Error('List the cards’ inscription ids, one per line.');
  if (!Number.isSafeInteger(first) || first < 1 || first + ids.length - 1 > 99_999) throw new Error('Numbers go from 1 to 99,999.');
  return { op: 'col', kind: 'exec', name: $('#wo-is-colname').value.trim() || 'DOGExecutive Genesis', items: ids.map((id, i) => ({ n: first + i, id })) };
}
function entRecord() {
  const n = Number($('#wo-is-n').value), name = $('#wo-is-name').value.trim();
  if (!Number.isSafeInteger(n) || n < 1) throw new Error('The enterprise number is a whole number from 1.');
  if (!name || [...name].length > 60) throw new Error('A name of 1 to 60 characters.');
  return { op: 'ent', n, industry: $('#wo-is-ind').value, name };
}
function geoRecord() {
  const rec = { op: 'geo', level: $('#wo-is-level').value, id: $('#wo-is-gid').value.trim(), name: $('#wo-is-gname').value.trim(), parent: $('#wo-is-parent').value.trim() };
  if (!/^[a-z0-9-]{1,40}$/.test(rec.id) || !rec.name || !rec.parent) throw new Error('A place needs an id (lower-case letters, digits, -), a name and the place it belongs to.');
  return rec;
}
async function issue(rec) {
  const key = issuerKey();
  if (!key) throw new Error('Only the world’s issuer can sign these.');
  const signed = await W.signIssuerRecord(key, { p: 'dawg', v: 1, world: g.world, ...rec });
  const data = new TextEncoder().encode(JSON.stringify(signed));
  if (data.length > 30_000) throw new Error('That record is over 30 KB: split the list in two.');
  const c = await V.coins(app.keys().spend.address);
  const built = await W.buildInscription({ key: app.keys().spend, utxos: c.coins, to: app.insTo(), contentType: 'application/json', data });
  const what = { col: `collection list (${rec.items?.length} executives)`, ent: `charter #${rec.n}, ${rec.name}`, geo: `place ${rec.id}` }[rec.op];
  if (!confirm(`Sign and inscribe the ${what} as the world's issuer? About ${app.doge(built.fee)} for the Dogecoin network. It's permanent and public.`
    + (rec.op === 'ent' ? '\n\nThe charter arrives in this wallet; send it to the enterprise’s founder like any Doginal.' : ''))) return;
  const id = await app.sendChain({ hexes: built.hexes, name: `DogeWorld ${rec.op}`, world: true });
  V.note((n) => { n.worldSent = [{ id, what, at: Date.now() }, ...(n.worldSent || [])].slice(0, MAX_SENT); });
  app.msg('Sent. It counts once a node has read its block.');
  await sentList();
}
