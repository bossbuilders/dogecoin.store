// What a profile holds, and reading one someone else signed. Signed means they said it, not that it's true or safe to show.
import { unb64u, b64u } from './me.mjs';

export const MOST = { name: 40, about: 280, link: 200, pic: 12000 };
const oneLine = (s) => s.replace(/\s+/g, ' ').trim();
// Characters that hide, or that turn the text after them around, could make one name look like another.
const shown = (s) => s.normalize('NFC').replace(/[\u0000-\u0009\u000b-\u001f\u007f-\u009f\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b\u200e\u200f\u2028-\u202e\u2060-\u206f\u3164\ufeff\uffa0\ufff0-\ufffb]|[\u{e0000}-\u{e0fff}]/gu, '');
const cut = (s, n) => [...s].slice(0, n).join('');

/** A web address people may be sent to, in full, or null. */
export function webLink(s) {
  const t = String(s || '').trim();
  if (!t || t.length > MOST.link || /\s/.test(t)) return null;
  let u; try { u = new URL(/^[a-z][a-z0-9+.-]*:/i.test(t) && !/^[a-z0-9.-]+:\d/i.test(t) ? t : `https://${t}`); } catch { return null; }
  return u.protocol === 'https:' && !u.username && !u.password && /\.[a-z0-9-]{2,}$/i.test(u.hostname) ? u.href : null;
}
/** A small JPEG, and nothing else that a browser might treat as a picture. */
export function picture(s) {
  if (typeof s !== 'string' || s.length > MOST.pic * 4 / 3 + 4 || !/^[A-Za-z0-9_-]+$/.test(s)) return null;
  let b; try { b = unb64u(s); } catch { return null; }
  return b.length > 100 && b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff && b64u(b) === s ? `data:image/jpeg;base64,${btoa(String.fromCharCode(...b))}` : null;
}

/** The parts of a profile's body that can be shown. Anything odd is left out. */
export async function read(body, core) {
  const text = (v, n, tidy) => (typeof v === 'string' ? cut(tidy(shown(v.slice(0, 4000))), n) : '');
  return { name: text(body?.name, MOST.name, oneLine), about: text(body?.about, MOST.about, (s) => s.replace(/\n{3,}/g, '\n\n').trim()),
    link: typeof body?.link === 'string' ? webLink(body.link) : null, pic: picture(body?.pic),
    tips: typeof body?.tips === 'string' && body.tips.length < 40 && await core.isAddress(body.tips) ? body.tips : null };
}

/** What the person typed, ready to sign: {body} or {field, why}. Fields this app doesn't know are kept from `old`. */
export async function write({ name, about, link, tips, pic }, old, core) {
  const { r, ...rest } = old || {}, body = { ...rest }, set = (k, v) => { if (v) body[k] = v; else delete body[k]; };
  const n = oneLine(shown(name || '')), a = shown(about || '').trim();
  if ([...n].length > MOST.name) return { field: 'name', why: `Use ${MOST.name} characters or fewer.` };
  if ([...a].length > MOST.about) return { field: 'about', why: `Use ${MOST.about} characters or fewer.` };
  const url = (link || '').trim() ? webLink(link) : '';
  if (url === null) return { field: 'link', why: 'That isn’t a secure web address. Try one like dogecoin.store/shop.' };
  const to = (tips || '').trim();
  if (to && !await core.isAddress(to)) return { field: 'tips', why: 'That isn’t a Dogecoin address. Check it, then paste it again.' };
  set('name', n); set('about', a); set('link', url); set('tips', to); if (pic !== undefined) set('pic', pic);
  return { body };
}

/** The newest profile the relays have for someone. {item, answered}. item is null when there is none. */
export async function latest(pool, id) {
  const { items, answered } = await pool.get({ authors: [id], kinds: ['profile'], current: true, limit: 50 });
  const best = items.filter((e) => e.item.body).sort((a, b) => b.item.head.ts - a.item.head.ts || (a.id < b.id ? -1 : 1))[0];
  return { item: best || null, answered };
}
