// Ðnode Lite: rebuild an asset on this device from raw transactions. Whoever sends them can't change anything unnoticed:
// each transaction must hash to its id, each part to the manifest's hash, and the whole file to its own.
import { parseTx, readInscription, txid } from '../wallet/core.js';
import { assemble, decrypt, root } from '../wallet/asset.js';

const bytes = (h) => Uint8Array.from(h.match(/../g) || [], (x) => parseInt(x, 16));
export async function inscription(iid, getTxs) {
  if (!/^[0-9a-f]{64}i0$/.test(iid)) throw new Error('That isn’t an asset id.');
  const have = new Map();
  for (const h of await getTxs(iid.slice(0, 64))) have.set(await txid(bytes(h)), h);
  const chain = [];
  for (let id = iid.slice(0, 64); have.has(id) && chain.length < 430; id = parseTx(have.get(id)).vin[0].txid) chain.unshift(have.get(id));
  if (!chain.length) throw new Error('A transaction is missing or was changed.');
  for (let s = 0; s < Math.min(chain.length, 3); s++) {              // the first one or two only fund it
    try {
      const r = readInscription([null, ...chain.slice(s)].map((x) => x ?? chain[0]));
      return r;
    } catch { /* starts one later */ }
  }
  throw new Error('This isn’t a complete inscription.');
}
export async function rebuild(id, getTxs, step = () => {}) {
  const m = JSON.parse(new TextDecoder().decode((await inscription(id, getTxs)).data));
  if (m.p !== 'dnode' || m.op !== 'asset' || m.v !== 1 || !Array.isArray(m.chunks) || !m.chunks.length || m.chunks.length > 200) throw new Error('This isn’t an asset manifest.');
  if (await root(m.chunks.map((c) => c.sha256)) !== m.root) throw new Error('The manifest doesn’t add up.');
  const parts = [];
  for (const [i, c] of m.chunks.entries()) { step(i + 1, m.chunks.length); parts.push((await inscription(c.id, getTxs)).data); }
  return { manifest: m, data: await assemble(m, parts) };
}

const $ = (s) => document.querySelector(s);
if (typeof document !== 'undefined' && $('#lite')) {
  const msg = (t, err = false) => { $('#lite-msg').textContent = t; $('#lite-msg').className = err ? 'err' : ''; };
  let got = null;
  const getTxs = async (t) => {
    const r = await fetch(`/network/api/v1/txchain/${t}`), j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || 'Not available right now.');
    return j.txs;
  };
  $('#lite-go').addEventListener('click', async (e) => {
    e.target.disabled = true; got = null; $('#lite-out').innerHTML = ''; $('#lite-save').classList.add('hidden'); $('#lite-code-box').classList.add('hidden'); msg('Getting the manifest…');
    try {
      got = await rebuild($('#lite-id').value.trim().replace(/^.*\//, ''), getTxs, (i, n) => msg(`Checking part ${i} of ${n}…`));
      const m = got.manifest;
      for (const [k, v] of [['File', m.enc ? 'Private (encrypted)' : m.name || 'Unnamed'], ['Size', `${m.size.toLocaleString()} bytes`], ['SHA-256', m.sha256]]) {
        const dt = document.createElement('dt'), dd = document.createElement('dd'); dt.textContent = k; dd.textContent = v; $('#lite-out').append(dt, dd);
      }
      $('#lite-save').classList.remove('hidden'); $('#lite-code-box').classList.toggle('hidden', !m.enc);
      msg('Checked on this device: every part matches what was written.');
    } catch (err) { msg(err.message, true); }
    e.target.disabled = false;
  });
  $('#lite-save').addEventListener('click', async () => {
    try {
      const f = got.manifest.enc ? await decrypt(got.data, { code: $('#lite-code').value }) : { data: got.data, name: got.manifest.name };
      const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([f.data], { type: 'application/octet-stream' })); a.download = f.name || 'file'; a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    } catch (err) { msg(err.message, true); }
  });
}
