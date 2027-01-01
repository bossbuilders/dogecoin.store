// A shop inside a ÐWeb site, with no shop server.
//
// The products are a file in the site (shop.json). The customer's browser locks the order with the shop's public key, hands it to
// the gateway it's on (which can't read it, and passes a copy to others), and only then shows where to pay: straight to the
// owner's address, an amount nobody else is paying. The owner's ÐWallet collects the orders, unlocks them and looks the payment up.
//
// front() is the whole shop page. It's copied into the site as text, so it may use nothing from outside itself.
import * as W from './core.js';

const enc = new TextEncoder();
const b64 = (u) => btoa(String.fromCharCode(...u)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const unb64 = (s) => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0));
export const LIMITS = { items: 40, order: 6000 };

// ---------- the shop's keys, made from the spending key: the key file brings them back on any phone ----------
// Browsers can lock and unlock with the curve P-256 by themselves but can't work out a public key from a chosen private one.
const P = 2n ** 256n - 2n ** 224n + 2n ** 192n + 2n ** 96n - 1n, N = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551n;
const G = [0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296n, 0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5n];
const mod = (a, m = P) => ((a % m) + m) % m;
function inv(a) { let [r, s, x, y] = [mod(a), P, 1n, 0n]; while (s) { const q = r / s; [r, s] = [s, r - q * s]; [x, y] = [y, x - q * y]; } return mod(x); }
function add(a, b) {
  if (!a) return b; if (!b) return a;
  if (a[0] === b[0] && mod(a[1] + b[1]) === 0n) return null;
  const l = a[0] === b[0] ? mod((3n * a[0] * a[0] - 3n) * inv(2n * a[1])) : mod((b[1] - a[1]) * inv(b[0] - a[0])), x = mod(l * l - a[0] - b[0]);
  return [x, mod(l * (a[0] - x) - a[1])];
}
const b32 = (n) => W.unhex(n.toString(16).padStart(64, '0'));
export function publicOf(d) { let r = null, q = G; for (; d; d >>= 1n) { if (d & 1n) r = add(r, q); q = add(q, q); } return W.concat([4], b32(r[0]), b32(r[1])); }

export async function shopKeys(spend) {
  const d = mod(BigInt(`0x${W.hex(await W.sha256(W.concat(enc.encode('dweb-shop-key:v1'), spend.priv)))}`), N - 1n) + 1n, pub = publicOf(d);
  const secret = W.hex(await W.sha256(W.concat(enc.encode('dweb-shop-box:v1'), spend.priv)));
  const key = await crypto.subtle.importKey('jwk', { kty: 'EC', crv: 'P-256', d: b64(b32(d)), x: b64(pub.slice(1, 33)), y: b64(pub.slice(33)) }, { name: 'ECDH', namedCurve: 'P-256' }, false, ['deriveBits']);
  return { key, pub: b64(pub), secret, box: await W.sha256hex(secret) };
}

export async function openOrder(keys, o) {
  const e = unb64(o.e), pub = await crypto.subtle.importKey('raw', e, { name: 'ECDH', namedCurve: 'P-256' }, false, []);
  const shared = await crypto.subtle.deriveBits({ name: 'ECDH', public: pub }, keys.key, 256), hk = await crypto.subtle.importKey('raw', shared, 'HKDF', false, ['deriveKey']);
  const aes = await crypto.subtle.deriveKey({ name: 'HKDF', hash: 'SHA-256', salt: e, info: enc.encode(`dweb-order:v1 ${keys.box}`) }, hk, { name: 'AES-GCM', length: 256 }, false, ['decrypt']);
  const t = JSON.parse(new TextDecoder().decode(await crypto.subtle.decrypt({ name: 'AES-GCM', iv: unb64(o.iv) }, aes, unb64(o.c))));
  const text = (v, n) => (typeof v === 'string' ? v.slice(0, n) : ''), amount = typeof t.amount === 'string' && /^\d{1,17}$/.test(t.amount) ? BigInt(t.amount) : 0n;
  const items = Array.isArray(t.items) ? t.items.slice(0, LIMITS.items).filter((x) => Array.isArray(x) && typeof x[0] === 'string' && Number.isInteger(x[1]) && x[1] > 0 && x[1] < 1000) : [];
  if (!items.length || amount <= 0n || !/^[A-Z2-9]{6}$/.test(t.code)) throw new Error('not an order');
  return { code: t.code, site: text(t.site, 70), items, amount, name: text(t.name, 80), contact: text(t.contact, 120), address: text(t.address, 400), note: text(t.note, 500), at: Number.isInteger(t.at) ? t.at : 0 };
}

// What an order should have cost, by the prices in the site it says it came from. Customers fill in the order, so this is checked.
export function judge(order, shop) {
  if (!shop) return 'It didn’t come from a website this wallet published. Check what it should cost yourself.';
  let sum = shop.ship ? W.toKoinu(shop.ship) : 0n;
  for (const [id, n] of order.items) { const it = shop.items.find((x) => x.id === id); if (!it) return 'It asks for something your shop doesn’t have.'; sum += W.toKoinu(it.price) * BigInt(n); }
  return order.amount < sum ? `Its total is too low: it should be ${W.fromKoinu(sum)} DOGE.` : '';
}
// The transaction that paid each order: exactly its amount, after it was placed. One payment never counts twice.
export function payments(orders, history) {
  const used = new Set(orders.map((o) => o.paid).filter(Boolean)), out = {};
  for (const o of [...orders].sort((a, b) => a.at - b.at)) {
    if (o.paid) continue;
    const t = history.find((x) => !used.has(x.txid) && BigInt(x.delta_koinu) === o.amount && (!x.time || x.time * 1000 > o.at - 7200_000));
    if (t) { used.add(t.txid); out[o.id] = t; }
  }
  return out;
}

// ---------- making the shop's files ----------
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
// products: [{ name, price, about, photo: { path, data } | null }]
export function shopFiles({ name, line = '', about = '', photo = null, links = [], products, ship = '', deliver = false, pay, keys, wallet = '' }) {
  const t = (s, n) => String(s || '').trim().slice(0, n), files = [], use = (p) => { if (!p) return undefined; if (!files.some((f) => f.path === p.path)) files.push(p); return `/${p.path}`; };
  if (!t(name, 80)) throw new Error('Give the shop a name.');
  if (!products.length) throw new Error('Add a product first.');
  if (products.length > LIMITS.items) throw new Error(`A shop can have up to ${LIMITS.items} products for now.`);
  const price = (p, what) => { let k; try { k = W.toKoinu(p); } catch { throw new Error(`${what}: put in a price in DOGE, such as 12.5.`); } if (k < W.KOINU / 10n) throw new Error(`${what}: the price is at least 0.1 DOGE.`); if (k > 10_000_000n * W.KOINU) throw new Error(`${what}: that price is too high.`); return W.fromKoinu(k); };
  const items = products.map((p, i) => { const n = t(p.name, 80); if (!n) throw new Error(`Product ${i + 1} needs a name.`); return { id: String(i + 1), name: n, ...(t(p.about, 300) ? { about: t(p.about, 300) } : {}), price: price(p.price, n), ...(p.photo ? { photo: use(p.photo) } : {}) }; });
  const shop = { p: 'dweb-shop', v: 1, name: t(name, 80), ...(t(line, 140) ? { line: t(line, 140) } : {}), ...(t(about, 4000) ? { about: t(about, 4000) } : {}), ...(photo ? { photo: use(photo) } : {}), ...(links.length ? { links } : {}),
    items, ...(String(ship).trim() && !/^0*\.?0*$/.test(String(ship).trim()) ? { ship: price(ship, 'Delivery') } : {}), ...(deliver ? { deliver: true } : {}), pay, key: keys.pub, box: keys.box, ...(wallet ? { wallet } : {}) };
  const html = `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${esc(shop.name)}</title>${shop.line ? `<meta name="description" content="${esc(shop.line)}">` : ''}
<style>${CSS}</style></head>
<body><main id="m"><h1>${esc(shop.name)}</h1><noscript><p>Turn on JavaScript to see this shop.</p></noscript></main>
<script>(${front})()</script></body></html>
`;
  return { shop, files: [{ path: 'index.html', data: enc.encode(html) }, { path: 'shop.json', data: enc.encode(JSON.stringify(shop)) }, ...files] };
}
export function readShop(bytes) {
  const s = JSON.parse(new TextDecoder().decode(bytes));
  if (s?.p !== 'dweb-shop' || s.v !== 1 || !Array.isArray(s.items)) throw new Error('not a shop');
  return s;
}

const CSS = 'body{margin:0;font:17px/1.55 system-ui,sans-serif;background:#fffaf0;color:#231f17}main{max-width:44rem;margin:auto;padding:2.2rem 1.1rem 5rem}h1{font-size:clamp(1.9rem,8vw,3rem);line-height:1.1;margin:.2em 0}h2{font-size:1.25rem;margin:1.6rem 0 .5rem}p{white-space:pre-line;overflow-wrap:anywhere}.l{font-size:1.15rem;color:#6b5b33;margin-top:0}img{width:100%;border-radius:14px}ul{list-style:none;padding:0;display:grid;gap:1rem;grid-template-columns:repeat(auto-fill,minmax(15rem,1fr))}li{background:#fff;border:1px solid #eadfc2;border-radius:16px;padding:1rem}li img{aspect-ratio:4/3;object-fit:cover}.p{font-weight:700}.r{display:flex;gap:.6rem;align-items:center;flex-wrap:wrap}button,.b{font:inherit;font-weight:600;border:0;border-radius:12px;padding:.75rem 1.1rem;background:#231f17;color:#ffd257;text-decoration:none;cursor:pointer;display:inline-block;text-align:center}button.s{background:transparent;color:inherit;border:1px solid #b9a773;min-width:2.8rem;padding:.55rem .8rem}button:disabled{opacity:.5}label{display:block;margin:.8rem 0 .2rem;font-weight:600}input,textarea{font:inherit;width:100%;box-sizing:border-box;padding:.7rem;border-radius:10px;border:1px solid #b9a773;background:#fff;color:#231f17}.w{display:block;width:100%;box-sizing:border-box;margin:.8rem 0}.e{color:#a4161a;font-weight:600}.q{width:240px;display:block;margin:1rem auto;background:#fff}.f{font-size:.85rem;opacity:.75}@media(prefers-color-scheme:dark){body{background:#15130e;color:#f5ecd7}li{background:#211d15;border-color:#4a412b}.l{color:#d6bd7a}button,.b{background:#ffd257;color:#231f17}button.s{background:transparent;color:inherit}.e{color:#ff8a80}}';

/* c8 ignore start */
export function front() {
  const main = document.getElementById('m'), te = new TextEncoder(), cart = new Map(); let S = null, site = '', view = 'shop', err = '';
  const el = (t, a, ...kids) => { const e = document.createElement(t); for (const k in a || {}) { if (k.startsWith('on')) e.addEventListener(k.slice(2), a[k]); else if (a[k] != null && a[k] !== false) e.setAttribute(k, a[k] === true ? '' : a[k]); } e.append(...kids.flat().filter((x) => x != null && x !== false)); return e; };
  const K = 100000000n, koinu = (s) => { const m = /^(\d{1,9})(?:\.(\d{1,8}))?$/.exec(s); if (!m) throw new Error('bad price'); return BigInt(m[1]) * K + BigInt((m[2] || '').padEnd(8, '0')); };
  const doge = (k) => { const f = (k % K).toString().padStart(8, '0').replace(/0+$/, ''); return `${k / K}${f ? `.${f}` : ''}`; };
  const b64 = (u) => btoa(String.fromCharCode(...new Uint8Array(u))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''), un = (s) => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0));
  const rand = (n) => crypto.getRandomValues(new Uint32Array(1))[0] % n, rel = (p) => `.${p}`;
  const goods = () => S.items.reduce((a, i) => a + koinu(i.price) * BigInt(cart.get(i.id) || 0), 0n), total = () => goods() + (S.ship ? koinu(S.ship) : 0n);
  const kept = {}; let asked = null;

  function draw() {
    main.textContent = '';
    if (view === 'shop') {
      main.append(...[S.photo && el('img', { src: rel(S.photo), alt: '' }), el('h1', {}, S.name), S.line && el('p', { class: 'l' }, S.line), S.about && el('p', {}, S.about),
        el('ul', {}, S.items.map((i) => { const n = cart.get(i.id) || 0, set = (x) => () => { cart.set(i.id, Math.max(0, Math.min(99, x))); draw(); };
          return el('li', {}, i.photo && el('img', { src: rel(i.photo), alt: '', loading: 'lazy' }), el('b', {}, i.name), i.about && el('p', {}, i.about), el('p', { class: 'p' }, `${i.price} DOGE`),
            n ? el('div', { class: 'r' }, el('button', { class: 's', 'aria-label': `One less ${i.name}`, onclick: set(n - 1) }, '−'), el('span', { 'aria-live': 'polite' }, String(n)), el('button', { class: 's', 'aria-label': `One more ${i.name}`, onclick: set(n + 1) }, '+')) : el('button', { onclick: set(1), 'aria-label': `Add ${i.name}` }, 'Add')); })),
        goods() > 0n && el('button', { class: 'w', id: 'co', onclick: () => { view = 'form'; err = ''; draw(); scrollTo(0, 0); } }, `Order for ${doge(total())} DOGE`),
        ...(S.links || []).map((l) => el('a', { class: 'b w', href: l.url, rel: 'noopener' }, l.label)),
        el('p', { class: 'f' }, 'You pay in Dogecoin, straight to the shop. Payments can’t be taken back.')].filter(Boolean));
    } else if (view === 'form') {
      const field = (id, label, more = {}) => { const i = el(more.rows ? 'textarea' : 'input', { id, maxlength: more.max || 80, rows: more.rows, autocomplete: more.auto || 'off', oninput: (e) => { kept[id] = e.target.value; } }); i.value = kept[id] || ''; return [el('label', { for: id }, label), i]; };
      main.append(...[el('h1', {}, 'Your order'), ...S.items.filter((i) => cart.get(i.id)).map((i) => el('p', {}, `${cart.get(i.id)} × ${i.name}: ${doge(koinu(i.price) * BigInt(cart.get(i.id)))} DOGE`)), S.ship && el('p', {}, `Delivery: ${S.ship} DOGE`), el('p', { class: 'p' }, `Total: ${doge(total())} DOGE`),
        ...field('name', 'Your name', { auto: 'name' }), ...field('contact', 'Email or phone, so the shop can reach you', { max: 120, auto: 'email' }), ...(S.deliver ? field('address', 'Delivery address', { rows: 3, max: 400, auto: 'street-address' }) : []), ...field('note', 'Anything else? (optional)', { rows: 2, max: 500 }),
        el('p', { class: 'f' }, 'Your browser locks this before it leaves. Only the shop can read it.'), el('p', { class: 'e', role: 'alert', id: 'er' }, err),
        el('button', { class: 'w', id: 'go', onclick: send }, 'Place the order'), el('button', { class: 's w', onclick: () => { view = 'shop'; draw(); } }, 'Back')].filter(Boolean));
    } else {
      const uri = `dogecoin:${S.pay}?amount=${asked.amount}`, pick = (e) => e.target.select();
      main.append(...[el('h1', {}, 'Now pay'), el('p', {}, `The shop has order ${asked.code}. It starts when the payment is in.`), qr(uri),
        el('label', { for: 'am' }, 'Exactly this many DOGE'), el('input', { id: 'am', readonly: true, value: asked.amount, onclick: pick }), el('p', { class: 'f' }, 'The last digits tell the shop it’s yours, so don’t round it.'),
        el('label', { for: 'ad' }, 'To this address'), el('input', { id: 'ad', readonly: true, value: S.pay, onclick: pick }),
        S.wallet && el('a', { class: 'b w', id: 'pw', href: `${S.wallet}#pay=${encodeURIComponent(uri)}` }, 'Pay with ÐWallet'), el('a', { class: 'b w', href: uri }, 'Pay with another wallet'),
        el('p', {}, `Your order code is ${asked.code}. Take a screenshot: this page forgets it when you close it.`)].filter(Boolean));
    }
  }

  async function send() {
    const go = document.getElementById('go'), t = (k) => (kept[k] || '').trim();
    const bad = !t('name') ? 'Put in your name.' : !t('contact') ? 'Put in an email or phone number.' : S.deliver && !t('address') ? 'Put in the delivery address.' : '';
    if (bad) { document.getElementById('er').textContent = bad; return; }
    go.disabled = true; go.textContent = 'Sending…';
    try {
      const amount = total() + BigInt(1 + rand(99999)), code = Array.from({ length: 6 }, () => 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'[rand(32)]).join('');
      let text = JSON.stringify({ v: 1, site, code, items: S.items.filter((i) => cart.get(i.id)).map((i) => [i.id, cart.get(i.id)]), amount: String(amount), name: t('name'), contact: t('contact'), address: S.deliver ? t('address') : '', note: t('note'), at: Date.now() });
      let plain = te.encode(text); plain = te.encode(text + ' '.repeat((512 - (plain.length % 512)) % 512));          // so its length says little
      const mine = await crypto.subtle.generateKey({ name: 'ECDH', namedCurve: 'P-256' }, true, ['deriveBits']), e = new Uint8Array(await crypto.subtle.exportKey('raw', mine.publicKey));
      const shared = await crypto.subtle.deriveBits({ name: 'ECDH', public: await crypto.subtle.importKey('raw', un(S.key), { name: 'ECDH', namedCurve: 'P-256' }, false, []) }, mine.privateKey, 256);
      const aes = await crypto.subtle.deriveKey({ name: 'HKDF', hash: 'SHA-256', salt: e, info: te.encode(`dweb-order:v1 ${S.box}`) }, await crypto.subtle.importKey('raw', shared, 'HKDF', false, ['deriveKey']), { name: 'AES-GCM', length: 256 }, false, ['encrypt']);
      const iv = crypto.getRandomValues(new Uint8Array(12)), c = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, aes, plain);
      const r = await fetch('./.dweb/order', { method: 'POST', body: JSON.stringify({ v: 1, box: S.box, e: b64(e), iv: b64(iv), c: b64(c) }) });
      if (!r.ok || !(await r.json()).ok) throw new Error('refused');
      asked = { code, amount: doge(amount) }; view = 'pay'; draw(); scrollTo(0, 0);
    } catch { err = 'The order couldn’t be delivered, so please don’t pay. Try again in a minute.'; draw(); }
  }

  // A QR code of a fixed size (37 squares, for up to 106 letters), drawn here so nothing has to be loaded.
  function qr(text) {
    const d = te.encode(text), n = 37, bits = []; if (d.length > 106) return null;
    const put = (v, l) => { for (let i = l - 1; i >= 0; i--) bits.push(v >> i & 1); };
    put(4, 4); put(d.length, 8); d.forEach((b) => put(b, 8)); put(0, 4);
    const w = []; for (let i = 0; i < bits.length; i += 8) w.push(parseInt(bits.slice(i, i + 8).join('').padEnd(8, '0'), 2));
    for (let i = 0; w.length < 108; i++) w.push(i % 2 ? 17 : 236);
    const ex = [], lg = []; for (let i = 0, x = 1; i < 255; i++) { ex[i] = x; lg[x] = i; x <<= 1; if (x > 255) x ^= 285; }
    const mul = (a, b) => (a && b ? ex[(lg[a] + lg[b]) % 255] : 0); let g = [1];
    for (let i = 0; i < 26; i++) { const h = [...g, 0]; g.forEach((c, j) => { h[j + 1] ^= mul(c, ex[i]); }); g = h; }
    const rem = [...w, ...Array(26).fill(0)]; for (let i = 0; i < 108; i++) { const c = rem[i]; if (c) g.forEach((y, j) => { rem[i + j] ^= mul(y, c); }); }
    const all = [...w, ...rem.slice(108)].flatMap((b) => [7, 6, 5, 4, 3, 2, 1, 0].map((i) => b >> i & 1)), m = Array.from({ length: n }, () => Array(n).fill(null));
    const box = (r, c, s, f) => { for (let i = 0; i < s; i++) for (let j = 0; j < s; j++) if (m[r + i]?.[c + j] !== undefined) m[r + i][c + j] = f(i, j); };
    for (const [r, c] of [[0, 0], [0, n - 7], [n - 7, 0]]) { box(r - 1, c - 1, 9, () => 0); box(r, c, 7, (i, j) => +(i % 6 === 0 || j % 6 === 0 || (i > 1 && i < 5 && j > 1 && j < 5))); }
    box(28, 28, 5, (i, j) => +(i % 4 === 0 || j % 4 === 0 || (i === 2 && j === 2)));
    for (let i = 8; i < n - 8; i++) m[6][i] = m[i][6] = +(i % 2 === 0);
    const fmt = 0b111011111000100;                                                 // level L, pattern 0
    for (let i = 0; i < 15; i++) { const b = fmt >> i & 1; if (i < 6) m[i][8] = b; else if (i < 8) m[i + 1][8] = b; else m[n - 15 + i][8] = b; if (i < 8) m[8][n - 1 - i] = b; else if (i < 9) m[8][7] = b; else m[8][14 - i] = b; }
    m[n - 8][8] = 1;
    let k = 0, up = true; for (let c = n - 1; c > 0; c -= 2) { if (c === 6) c--; for (let i = 0; i < n; i++) { const r = up ? n - 1 - i : i; for (const x of [c, c - 1]) if (m[r][x] === null) m[r][x] = (all[k++] || 0) ^ +((r + x) % 2 === 0); } up = !up; }
    const cv = el('canvas', { class: 'q', width: 45 * 8, height: 45 * 8, role: 'img', 'aria-label': 'Payment code' }), x = cv.getContext('2d'); x.fillStyle = '#fff'; x.fillRect(0, 0, 360, 360); x.fillStyle = '#000';
    m.forEach((row, r) => row.forEach((v, c) => { if (v) x.fillRect((c + 4) * 8, (r + 4) * 8, 8, 8); })); return cv;
  }

  (async () => {
    try {
      S = await (await fetch('./shop.json')).json(); if (S.p !== 'dweb-shop' || S.v !== 1) throw new Error('x');
      site = (await (await fetch('./.dweb/site.json')).json()).id || ''; draw();
    } catch { main.append(el('p', { class: 'e' }, 'This shop can’t be opened right now. Try again in a minute.')); }
  })();
}
/* c8 ignore stop */
