// Asset page: download the verified file, check its hash again on this device, and open private files with their code.
import { decrypt, sha256 } from '../wallet/asset.js';
const box = document.querySelector('#asset'), out = document.querySelector('#asset-msg');
const save = (data, name) => { const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([data], { type: 'application/octet-stream' })); a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 60000); };
document.querySelector('#asset-get')?.addEventListener('click', async (e) => {
  e.target.disabled = true; out.textContent = 'Getting the file from Dogecoin data and checking it…';
  try {
    const r = await fetch(box.dataset.url);
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || 'Not available right now.');
    const data = new Uint8Array(await r.arrayBuffer());
    if (await sha256(data) !== box.dataset.sha) throw new Error('The file doesn’t match its hash. Don’t use it.');
    if (box.dataset.enc === '1') {
      const f = await decrypt(data, { code: document.querySelector('#asset-code').value });
      save(f.data, f.name || 'file'); out.textContent = 'Opened on this device and checked.';
    } else { save(data, box.dataset.name || 'file'); out.textContent = 'Checked: it matches the hash written on Dogecoin.'; }
  } catch (err) { out.textContent = err.message; }
  e.target.disabled = false;
});
