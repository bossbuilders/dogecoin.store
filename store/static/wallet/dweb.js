// ÐWeb: turning a folder of files into a website written on Dogecoin. No screen code here; site.js is the screen.
//
// A site is its files, each a Doginal, and one last Doginal that lists them:
//   {"p":"dweb","v":1,"title":"…","entry":"/index.html","map":{"/index.html":"<id>",…},"sha256":{"/index.html":"<hash>",…},"prev":"<id>"}
// The list's id is the site's address. Nothing in it can change; an update is a new list, with `prev` naming the last one.
// The gateway (deploy/gateway/gateway.py) applies the same rules; tests/vectors/dweb.json checks both.
import * as W from './core.js';

export const LIMITS = { files: 100, bytes: 1_000_000 };
const ID = /^[0-9a-f]{64}i0$/, enc = new TextEncoder();
const TYPES = {
  html: 'text/html;charset=utf-8', htm: 'text/html;charset=utf-8', css: 'text/css;charset=utf-8', js: 'text/javascript;charset=utf-8', mjs: 'text/javascript;charset=utf-8',
  txt: 'text/plain;charset=utf-8', md: 'text/markdown;charset=utf-8', csv: 'text/csv;charset=utf-8', xml: 'application/xml', json: 'application/json', webmanifest: 'application/manifest+json',
  png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', gif: 'image/gif', webp: 'image/webp', avif: 'image/avif', svg: 'image/svg+xml', ico: 'image/x-icon',
  woff: 'font/woff', woff2: 'font/woff2', ttf: 'font/ttf', otf: 'font/otf', mp3: 'audio/mpeg', m4a: 'audio/mp4', ogg: 'audio/ogg', wav: 'audio/wav',
  mp4: 'video/mp4', webm: 'video/webm', pdf: 'application/pdf', wasm: 'application/wasm', glb: 'model/gltf-binary',
};
export const typeOf = (path) => TYPES[path.split('/').pop().split('.').pop().toLowerCase()] || null;

export function pathOk(p) {
  // eslint-disable-next-line no-control-regex
  return typeof p === 'string' && p.startsWith('/') && !/[\ud800-\udfff]/u.test(p) && enc.encode(p).length <= 256 && !/[\s?#%\\\x00-\x20\x7f-\x9f]/.test(p)
    && !p.split('/').some((x) => x === '.' || x === '..') && !p.includes('//');
}

export function readSite(bytes) {
  if (bytes.length > 200_000) throw new Error('the file list is too big');
  let m; try { m = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes)); } catch { throw new Error('not a site'); }
  const obj = (o) => o && typeof o === 'object' && !Array.isArray(o);
  if (!obj(m) || m.p !== 'dweb') throw new Error('not a site');
  if (m.v !== 1) throw new Error('a newer kind of site than this wallet knows');
  const paths = obj(m.map) && obj(m.sha256) ? Object.keys(m.map) : [];
  if (!paths.length || paths.length > 500 || Object.keys(m.sha256).length !== paths.length) throw new Error('bad file list');
  for (const p of paths) if (!pathOk(p) || typeof m.map[p] !== 'string' || !ID.test(m.map[p]) || !Object.hasOwn(m.sha256, p) || !/^[0-9a-f]{64}$/.test(m.sha256[p])) throw new Error('bad file list');
  if (!pathOk(m.entry) || !Object.hasOwn(m.map, m.entry)) throw new Error('no first page');
  if ('title' in m && !(typeof m.title === 'string' && [...m.title].length <= 100)) throw new Error('bad title');
  if ('prev' in m && !(typeof m.prev === 'string' && ID.test(m.prev))) throw new Error('bad earlier version');
  return m;
}

const B32 = 'abcdefghijklmnopqrstuvwxyz234567';
export function toCode(id) {
  let bits = 0, n = 0, out = '';
  for (const b of W.unhex(id.slice(0, 64))) { bits = (bits << 8 | b) & 0xffff; n += 8; while (n >= 5) { n -= 5; out += B32[bits >> n & 31]; } }
  return out + (n ? B32[bits << (5 - n) & 31] : '');
}
export const addressOf = (gateway, id) => { const u = new URL(gateway); return `${u.protocol}//${toCode(id)}.${u.host}/`; };

const sha = async (b) => W.hex(new Uint8Array(await crypto.subtle.digest('SHA-256', b)));

// ---------- reading a .zip ----------
export async function unzip(buf) {
  const d = new DataView(buf.buffer, buf.byteOffset, buf.byteLength), bad = () => new Error('That .zip can’t be read. Make it again, without a password.');
  let e = buf.length - 22; while (e >= 0 && e > buf.length - 66_000 && d.getUint32(e, true) !== 0x06054b50) e--;
  if (e < 0 || d.getUint32(e, true) !== 0x06054b50) throw bad();
  const n = d.getUint16(e + 10, true), out = []; let at = d.getUint32(e + 16, true), total = 0;
  if (n > 2000) throw new Error('That .zip has too many files.');
  for (let i = 0; i < n; i++) {
    if (at + 46 > buf.length || d.getUint32(at, true) !== 0x02014b50) throw bad();
    const flags = d.getUint16(at + 8, true), how = d.getUint16(at + 10, true), packed = d.getUint32(at + 20, true), size = d.getUint32(at + 24, true);
    const nl = d.getUint16(at + 28, true), loc = d.getUint32(at + 42, true), name = new TextDecoder().decode(buf.subarray(at + 46, at + 46 + nl));
    at += 46 + nl + d.getUint16(at + 30, true) + d.getUint16(at + 32, true);
    if (name.endsWith('/') || skip(name)) continue;
    if (flags & 1 || (how !== 0 && how !== 8) || loc + 30 > buf.length) throw bad();
    total += size; if (size > 20_000_000 || total > 40_000_000) throw new Error('That .zip is far too big for a site.');
    const from = loc + 30 + d.getUint16(loc + 26, true) + d.getUint16(loc + 28, true), part = buf.subarray(from, from + packed);
    let data = part;
    if (how === 8) {
      const chunks = []; let got = 0;
      try {
        const r = new Blob([part]).stream().pipeThrough(new DecompressionStream('deflate-raw')).getReader();
        for (;;) { const { done, value } = await r.read(); if (done) break; got += value.length; if (got > size) { await r.cancel().catch(() => {}); throw bad(); } chunks.push(value); }
      } catch { throw bad(); }
      data = new Uint8Array(got); let o = 0; for (const c of chunks) { data.set(c, o); o += c.length; }
    }
    if (data.length !== size) throw bad();
    out.push({ path: name.replaceAll('\\', '/'), data: data.slice() });
  }
  return out;
}
const skip = (p) => /(^|\/)(__MACOSX|\.DS_Store|Thumbs\.db|desktop\.ini|\.git|node_modules)(\/|$)/i.test(p);

// Private keys (Dogecoin, and the usual Bitcoin and PEM forms). The checksum is checked, so ordinary text never sets this off.
async function holdsKey(t) {
  if (/-----BEGIN [A-Z ]*PRIVATE KEY-----/.test(t)) return true;
  for (const m of t.matchAll(/(?<![1-9A-HJ-NP-Za-km-z])(?:[QKL][1-9A-HJ-NP-Za-km-z]{51}|[56][1-9A-HJ-NP-Za-km-z]{50}|(?:dgpv|xprv)[1-9A-HJ-NP-Za-km-z]{107})(?![1-9A-HJ-NP-Za-km-z])/g)) {
    try { await W.b58checkDecode(m[0]); return true; } catch { /* only looks like one */ }
  }
  return false;
}

// ---------- checking the files before anyone pays ----------
// files: [{ path, data }]. Returns { files: [{ path, data, type, sha }], problems, warnings }. With problems, nothing can be published.
export async function check(files) {
  const problems = [], warnings = [], out = [], seen = new Set();
  let list = files.filter((f) => !skip(f.path)).map((f) => ({ ...f, path: f.path.replace(/^\/+/, '') }));
  const root = list[0]?.path.split('/')[0];                                     // everything inside one folder: that folder is the site
  if (list.length && list.every((f) => f.path.startsWith(`${root}/`))) list = list.map((f) => ({ ...f, path: f.path.slice(root.length + 1) }));
  for (const f of list) {
    const path = `/${f.path}`, name = path.split('/').pop(), type = typeOf(path);
    if (name.startsWith('.') || /\.(env|pem|key|p12|pfx|kdbx|sqlite3?|db)$/i.test(name) || /^(dogecoin-store-)?wallet.*\.(json|dat)$/i.test(name)) { problems.push(`${path} looks private. Take it out: everything in a site is public forever.`); continue; }
    if (!pathOk(path)) { problems.push(`${path}: rename it without spaces or special signs, also where your pages link to it.`); continue; }
    if (!type) { problems.push(/\.(php|py|rb|aspx?|jsp|cgi)$/i.test(name) ? `${path} needs a running server. A site on Dogecoin can only hold finished pages.` : `${path}: this kind of file can’t be in a site.`); continue; }
    if (!f.data.length) { problems.push(`${path} is empty.`); continue; }
    if (f.data.length > W.INSCRIBE.maxBytes) { problems.push(`${path} is ${Math.ceil(f.data.length / 1000)} KB. The most for one file is ${W.INSCRIBE.maxBytes / 1000} KB.`); continue; }
    if (seen.has(path)) { problems.push(`${path} is in there twice.`); continue; }
    seen.add(path);
    if (/^(text|application\/(json|xml|manifest)|image\/svg)/.test(type)) {
      const t = new TextDecoder().decode(f.data);
      if (await holdsKey(t)) { problems.push(`${path} seems to hold a private key. Take it out: anyone could take the coins.`); continue; }
      if (/<(script|img|iframe|video|audio|source)\b[^>]*\bsrc\s*=\s*["']?(https?:)?\/\//i.test(t) || /<link\b[^>]*\bhref\s*=\s*["']?(https?:)?\/\/[^>]*>/i.test(t) || /(@import|url\()\s*["']?(https?:)?\/\//i.test(t)) warnings.push(`${path} loads something from another website. That won’t show: put the file in your site instead.`);
      if (/<form\b/i.test(t)) warnings.push(`${path} has a form. Forms can’t send anything from a site on Dogecoin.`);
    }
    out.push({ path, data: f.data, type, sha: await sha(f.data) });
  }
  const total = out.reduce((a, f) => a + f.data.length, 0);
  if (!out.length && !problems.length) problems.push('Pick your site’s files first.');
  if (out.length && !seen.has('/index.html')) problems.push('There’s no index.html. That’s the first page people see.');
  if (total > LIMITS.bytes) problems.push(`Together the files are ${Math.ceil(total / 1000)} KB. The most is ${LIMITS.bytes / 1000} KB for now.`);
  if (out.length > LIMITS.files) problems.push(`That’s ${out.length} files. The most is ${LIMITS.files} for now.`);
  out.sort((a, b) => (a.path < b.path ? -1 : 1));
  return { files: out, problems, warnings, total };
}

export function siteList({ title, files, ids, prev }) {
  const m = { p: 'dweb', v: 1, title: [...String(title || '').trim()].slice(0, 100).join(''), entry: '/index.html', map: {}, sha256: {} };
  if (!m.title) delete m.title;
  for (const f of files) { m.map[f.path] = ids[`${f.sha} ${f.type}`]; m.sha256[f.path] = f.sha; }
  if (prev) m.prev = prev;
  const bytes = enc.encode(JSON.stringify(m)); readSite(bytes);
  return bytes;
}

// Every transaction of the whole site, built and signed before anything is sent: so the price is exact, the address is known,
// and it can carry on after a pause. Each file is paid from the last one's change. have: { "sha type": id } already on Dogecoin.
// price(bytes): what the store asks for an inscription of that size ({ address, flat }), network cost included. Each file is one.
export async function plan({ key, utxos, to, title, files, prev = null, have = {}, price = () => null, progress = () => {} }) {
  const ids = { ...have }, chains = []; let coins = utxos.filter(W.spendable);
  const add = async (name, contentType, data) => {
    const r = await W.buildInscription({ key, utxos: coins, to, contentType, data, storeFee: price(data.length) }), back = W.readInscription(r.hexes);
    if (back.contentType !== contentType || W.hex(back.data) !== W.hex(data)) throw new Error('Self-check failed. Nothing was sent.');
    const txs = r.hexes.map((h) => W.parseTx(h)), used = txs.flatMap((t) => t.vin.map((v) => `${v.txid}:${v.vout}`)), last = txs[txs.length - 1];
    coins = coins.filter((u) => !used.includes(`${u.txid}:${u.vout}`));
    if (last.vout[1]) coins.push({ txid: r.txids[r.txids.length - 1], vout: 1, koinu: String(last.vout[1].value), inscriptions: false, dunes: false });
    chains.push({ name, id: r.id, hexes: r.hexes, sent: 0, used, fee: r.fee, platformFee: r.platformFee || 0n, total: r.total });
    return r.id;
  };
  const fresh = [...new Map(files.map((f) => [`${f.sha} ${f.type}`, f])).values()].filter((f) => !ids[`${f.sha} ${f.type}`]);
  let n = 0;
  for (const f of fresh) { progress(n++, fresh.length); ids[`${f.sha} ${f.type}`] = await add(f.path, f.type, f.data); }
  const id = await add('the list of files', 'application/json', siteList({ title, files, ids, prev }));
  const sum = (k) => chains.reduce((a, c) => a + BigInt(c[k]), 0n), txs = chains.reduce((a, c) => a + c.hexes.length, 0);
  return { id, code: toCode(id), chains, ids, fresh: fresh.length, total: sum('total'), fee: sum('fee'), platformFee: sum('platformFee'), txs, minutes: Math.ceil(txs / W.INSCRIBE.perBlock) + 1 };
}

// ---------- a one-page site from a few words ----------
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
export const goodLinks = (links) => links.filter((l) => l.url).map((l) => { let u; try { u = new URL(l.url); } catch { throw new Error(`${l.url} isn’t a full web address. Start it with https://`); } if (!['https:', 'http:', 'mailto:', 'tel:', 'dogecoin:'].includes(u.protocol)) throw new Error(`${l.url} can’t be used as a link.`); return { url: u.href, label: l.label || u.host || l.url }; });
export function quickPage({ name, line, about, photo, links = [] }) {
  if (!String(name || '').trim()) throw new Error('Give the page a name.');
  const good = goodLinks(links);
  const html = `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${esc(name.trim())}</title>
<style>body{margin:0;font:18px/1.6 system-ui,sans-serif;background:#fffaf0;color:#231f17}main{max-width:38rem;margin:auto;padding:3rem 1.3rem 4rem}h1{font-size:clamp(2rem,9vw,3.2rem);line-height:1.1;margin:.2em 0}.l{font-size:1.25rem;color:#6b5b33;margin-top:0}img{width:100%;border-radius:18px}p{white-space:pre-line;overflow-wrap:anywhere}a{display:block;margin:.7rem 0;padding:.9rem 1.1rem;border-radius:12px;background:#231f17;color:#ffd257;text-decoration:none;font-weight:600;text-align:center}@media(prefers-color-scheme:dark){body{background:#15130e;color:#f5ecd7}.l{color:#d6bd7a}a{background:#ffd257;color:#231f17}}</style></head>
<body><main>${photo ? `<img src="${esc(photo.path)}" alt="">\n` : ''}<h1>${esc(name.trim())}</h1>${line ? `\n<p class="l">${esc(line.trim())}</p>` : ''}${about ? `\n<p>${esc(about.trim())}</p>` : ''}${good.map((l) => `\n<a href="${esc(l.url)}" rel="noopener">${esc(l.label)}</a>`).join('')}</main></body></html>\n`;
  return [{ path: 'index.html', data: enc.encode(html) }, ...(photo ? [photo] : [])];
}
