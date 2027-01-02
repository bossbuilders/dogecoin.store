// Asking ÐWallet or OG Wallet. Both write and sign the record themselves. Me.accept() checks what comes back.
const b64 = (s) => btoa(s).replaceAll('+', '-').replaceAll('/', '_').replaceAll('=', '');
const unb64 = (s) => atob(s.replaceAll('-', '+').replaceAll('_', '/'));
export const pack = (v) => b64(JSON.stringify(v));             // plain letters only, which is all a request holds
export const unpack = (s) => JSON.parse(unb64(s));
const WHY = { declined: 'refused', revoked: 'refused', closed: 'ÐWallet isn’t open yet.' };

/** ÐWallet, in its own window. Call it straight from a tap, or the browser blocks the window. */
export function askDWallet(origin, request, signal) {
  const win = window.open(`${origin}/wallet/connect`, 'dwallet', 'popup,width=440,height=720');
  if (!win) return Promise.reject(new Error('Your browser blocked the ÐWallet window. Allow pop-ups for this site, then try again.'));
  const id = crypto.randomUUID();
  return new Promise((ok, bad) => {
    const end = (f, v) => { clearInterval(gone); removeEventListener('message', got); f(v); };
    const got = (e) => {
      if (e.source !== win || e.origin !== origin || e.data?.dsw !== 1) return;
      if (e.data.ready) win.postMessage({ dsw: 1, ask: { id, kind: 'social', request } }, origin);
      else if (e.data.id === id) { if (e.data.ok) end(ok, { record: e.data.record, txid: e.data.txid }); else end(bad, new Error(WHY[e.data.error] || 'ÐWallet couldn’t do that.')); }
    };
    const gone = setInterval(() => { if (win.closed) setTimeout(() => end(bad, new Error('refused')), 500); }, 500);
    signal?.addEventListener('abort', () => end(bad, new Error('stopped')));
    addEventListener('message', got);
  });
}

/** OG Wallet is a page to go to and come back from. */
export function goToOGWallet(origin, request) {
  const return_url = location.origin + location.pathname;
  location.assign(`${origin}/wallet/approve-device#d=${b64(JSON.stringify({ request, return_url }))}`);
}
/** What OG Wallet sent back in the address, or null. Read once, then taken out of the address bar. */
export function fromOGWallet() {
  const q = new URLSearchParams(location.hash.slice(1)), rec = q.get('ogw_record'), no = q.get('ogw_declined'), txid = q.get('ogw_txid');
  if (!rec && !no) return null;
  history.replaceState(null, '', location.pathname);
  if (no) return { refused: true };
  try { return { record: unpack(rec), ...(txid ? { txid } : {}) }; } catch { return { error: 'OG Wallet’s answer couldn’t be read. Try again.' }; }
}
