// The page where a ÐSocial signer makes a release key in ÐWallet, and signs with it.
import * as V from './vault.js';
import * as R from './releasekey.js';

if (location.protocol === 'http:' && !/^(localhost|127\.0\.0\.1)$/.test(location.hostname)) { location.replace('https://' + location.host + location.pathname); throw new Error('insecure'); }
const $ = (s) => document.querySelector(s), main = $('#main');
let ask = null;
const msg = (t, err = false) => { $('#msg').textContent = t; $('#msg').classList.toggle('err', err); };
const row = (k, v) => { const dt = document.createElement('dt'), dd = document.createElement('dd'); dt.textContent = k; dd.textContent = v; $('#r-sum').append(dt, dd); };
function give(title, text) { $('#r-out-title').textContent = title; $('#r-out').value = text; $('#r-done').classList.remove('hidden'); $('#r-done').scrollIntoView({ block: 'nearest' }); }

if (main.dataset.open !== '1') msg('The wallet isn’t open yet.');
else if (!V.saved()) $('#r-none').classList.remove('hidden');
else { $('#r-main').classList.remove('hidden'); if (V.account().passkey) $('#r-pk').classList.remove('hidden'); ready(); }

function ready() { const t = ask ? 'Sign' : 'Show my release key'; $('#r-ok').textContent = t; $('#r-pk').textContent = `${t} with your passkey`; }
$('#r-file').addEventListener('change', async (e) => {
  ask = null; $('#r-sum').textContent = ''; $('#r-done').classList.add('hidden'); $('#r-check').classList.add('hidden'); $('#r-print').value = ''; msg('');
  const f = e.target.files[0];
  if (f) try {
    if (f.size > R.MAX) throw new Error('That file is too big to be a release.');
    ask = await R.readAsk(await f.text());
    if (ask.kind === 'release') { row('You sign', `ÐSocial ${ask.version}, ${ask.count} files`); row('Commit', ask.source); row('What it does', 'Everyone who runs the signed app gets exactly this code.'); $('#r-check').classList.remove('hidden'); } else { row('You sign', 'Who may release ÐSocial'); row('Needed', `${ask.who.need} of these ${ask.who.keys.length} keys`); row('Keys', ask.who.keys.join('\n')); row('What it does', 'These keys decide which code people’s ÐNodes open. Sign only if you know every one of them.'); }
  } catch (err) { e.target.value = ''; msg(err.message, true); }
  ready();
});
async function go(open) {
  msg(''); $('#r-done').classList.add('hidden');
  const now = ask;
  if (now?.kind === 'release' && $('#r-print').value.replace(/\s/g, '').toLowerCase() !== now.print.slice(0, 16)) return msg('That isn’t this file’s fingerprint. Nothing was signed. Don’t sign until you know why.', true);
  $('#r-ok').disabled = $('#r-pk').disabled = true; msg('Working…');
  try {
    const key = await R.releaseKey((await open()).spend);
    $('#r-pass').value = '';
    if (now) give('Signed. Send this line back', await R.answer(key, now)); else give('Your public release key. It’s safe to share', R.pubOf(key));
    msg('');
  } catch (e) { msg(e.message || String(e), true); }
  $('#r-ok').disabled = $('#r-pk').disabled = false;
}
$('#r-ok').addEventListener('click', () => go(() => V.unlock($('#r-pass').value)));
$('#r-pass').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('#r-ok').click(); });
$('#r-pk').addEventListener('click', () => go(() => V.unlockWithPasskey()));
$('#r-copy').addEventListener('click', async () => { try { await navigator.clipboard.writeText($('#r-out').value); msg('Copied.'); } catch { $('#r-out').select(); msg('Copy the selected text.'); } });
