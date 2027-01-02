// A person's page, and changing your own.
import { el, icon, seal, day } from './look.mjs';
import { MOST, read, write, latest, picture } from '../client/profile.mjs';
import { b64u } from '../client/me.mjs';

export const shortId = (id) => `ds1 ${id.slice(3, 7)} … ${id.slice(-4)}`;
export const isId = (s) => /^ds1[0-9a-f]{40}$/.test(s || '');
/** Their picture, or the Ð, inside the pattern that only their identity has. */
export const face = (id, pic, size) => el('div', { class: 'face' }, seal(id, size), pic ? el('img', { src: pic, alt: '', width: Math.round(size * .73), height: Math.round(size * .73) }) : el('span', { class: 'mid', 'aria-hidden': 'true' }, 'Ð'));

export function people({ me, pool, core, show, btn, back, line }) {
  const seen = new Map();                         // id -> what was last read, so going back is instant
  const copy = async (text, b) => { const was = b.textContent; try { await navigator.clipboard.writeText(text); b.textContent = 'Copied'; } catch { b.textContent = 'Couldn’t copy'; } setTimeout(() => { b.textContent = was; }, 1600); };
  const linkTo = (id) => `${location.origin}${location.pathname}#p=${id}`;

  /** {item, body, view, answered, waiting}. Your own unsent change counts for you, and is marked as waiting. */
  async function load(id) {
    const got = await latest(pool, id);
    let item = got.item?.item || null, waiting = false;
    if (id === me.id) {
      const mine = (await me.outbox()).filter((o) => o.item.head.kind === 'profile').at(-1)?.item;
      if (mine && !(item && item.head.ts > mine.head.ts)) { item = mine; waiting = true; }
      const kept = await me.keep.get('profile');
      if (!waiting && kept && !(item && item.head.ts >= kept.head.ts)) item = kept; else if (item) await me.keep.set('profile', item);
    }
    const r = { item, answered: got.answered, waiting, view: await read(item?.body, core) };
    if (item || got.answered) seen.set(id, r);
    return r;
  }

  async function person(id, leave, said = '') {
    const mine = id === me.id, holder = el('div', { class: 'profile' });
    const draw = (r) => {
      const v = r?.view || {};
      holder.replaceChildren(...[
        el('div', { class: 'top' }, face(id, v.pic, 124), el('span', { class: 'grow' }), mine && r && btn('Edit profile', () => edit(leave), 'small')),
        el('h1', {}, v.name || (r ? 'No name yet' : ' ')), el('p', { class: 'at' }, shortId(id)),
        v.about && el('p', { class: 'about' }, v.about),
        v.link && el('p', { class: 'out' }, icon('link', 19), el('a', { href: v.link, target: '_blank', rel: 'noopener noreferrer nofollow ugc' }, new URL(v.link).host + new URL(v.link).pathname.replace(/\/$/, ''))),
        v.tips && el('div', { class: 'tips' }, el('small', {}, 'Dogecoin address for tips'), el('code', {}, v.tips), btn('Copy address', (e) => copy(v.tips, e.target), 'small')),
        said && el('p', { class: 'said', role: 'status' }, said),
        r?.waiting && el('p', { class: 'note' }, el('span', { class: 'warn' }, icon('clock')), el('span', {}, 'Your last change hasn’t reached two relays yet. It is safe here and will be sent.')),
        r && !r.item && el('p', { class: 'note' }, el('span', { class: 'warn' }, icon('alert')), el('span', {}, r.answered ? `${mine ? 'You haven’t' : 'This identity hasn’t'} written a profile${mine ? ' yet' : ', or these relays don’t have it'}.` : 'No relay is answering, so this page can’t be read right now.')),
        r?.item && !r.waiting && el('h2', {}, 'What you can check'),
        r?.item && !r.waiting && el('ul', { class: 'lines ruled' }, line('check', 'ok', 'Written by a device this identity’s wallet approved'), line('check', 'ok', `Last changed ${day(r.item.head.ts)}`)),
        r?.item && !mine && el('p', { class: 'note' }, el('span', { class: 'warn' }, icon('alert')), el('span', {}, 'Anyone can pick any name and photo. To be sure who this is, compare the identity with them yourself.')),
        el('details', { class: 'whole' }, el('summary', {}, 'The whole identity'), el('p', { class: 'id' }, id)),
        el('div', { class: 'stack' }, btn('Copy link to this page', (e) => copy(linkTo(id), e.target), 'ghost'))].filter(Boolean));
    };
    show('person', back(leave), holder);
    draw(seen.get(id));
    const r = await load(id);
    if (holder.isConnected) draw(r);
  }

  const JPEG = async (c, q) => { const b = await new Promise((ok) => c.toBlob(ok, 'image/jpeg', q)); return b && b.type === 'image/jpeg' ? new Uint8Array(await b.arrayBuffer()) : null; };
  /** Draws the photo again, small and square. Only the picture itself goes along: not the place, the time or the phone. */
  async function shrink(file) {
    try {
      const img = await createImageBitmap(file), side = Math.min(img.width, img.height), c = document.createElement('canvas'), x = c.getContext('2d');
      for (const size of [256, 192, 128]) {
        c.width = c.height = size; x.fillStyle = '#131312'; x.fillRect(0, 0, size, size); x.imageSmoothingQuality = 'high';
        x.drawImage(img, (img.width - side) / 2, (img.height - side) / 2, side, side, 0, 0, size, size);
        for (const q of [.85, .75, .65, .55, .45]) { const b = await JPEG(c, q); if (b && b.length <= MOST.pic) return b64u(b); }
      }
    } catch { /* said below */ }
    throw new Error('That photo couldn’t be read. Try a JPEG or PNG.');
  }

  async function edit(leave) {
    const done = () => person(me.id, leave);
    show('edit', back(done), el('p', { class: 'lead', role: 'status' }, 'Getting your newest profile from the relays…'));
    const at = document.querySelector('.edit'), r = await load(me.id);
    if (!at.isConnected) return;
    let pic = r.item?.body?.pic;
    const v = r.view, err = el('p', { class: 'err', role: 'alert' }), note = el('small', {}, 'Where it was taken is removed first');
    const photo = el('div'), drawn = () => { photo.replaceChildren(face(me.id, picture(pic), 104)); off.hidden = !pic; };
    const file = el('input', { type: 'file', accept: 'image/*', class: 'file', id: 'photo', onchange: async () => {
      if (!file.files[0]) return;
      note.textContent = 'Making it small…';
      try { pic = await shrink(file.files[0]); note.textContent = 'Ready. Where it was taken is removed'; } catch (e) { note.textContent = e.message; }
      file.value = ''; drawn();
    } });
    const off = el('button', { type: 'button', class: 'link slim', onclick: () => { pic = ''; drawn(); } }, 'Remove photo');
    const text = (name, label, value, more = {}, tag = 'input', after = null) => { const f = el(tag, { name, id: `f-${name}`, ...more }); f.value = value || ''; return el('div', { class: 'field' }, el('label', { for: `f-${name}` }, label), f, after); };
    const save = el('button', { class: 'btn top-save' }, 'Save');
    const form = el('form', { novalidate: true, onsubmit: async (e) => {
      e.preventDefault(); err.textContent = '';
      for (const f of form.querySelectorAll('[aria-invalid]')) f.removeAttribute('aria-invalid');
      const d = new FormData(form), w = await write({ ...Object.fromEntries(d), pic: pic || '' }, r.item?.body, core);
      if (w.why) { const f = form.elements[w.field]; f.setAttribute('aria-invalid', 'true'); f.focus(); err.textContent = w.why; return; }
      save.disabled = true; save.textContent = 'Saving…';
      try {
        const { item } = await me.event('profile', w.body, { after: r.item?.head.ts || 0 });
        await me.keep.set('profile', item);
        const out = await pool.flush(me), sent = !(await me.outbox()).some((o) => o.item.head.kind === 'profile');
        seen.set(me.id, { item, answered: 1, waiting: !sent, view: await read(item.body, core) });
        const no = Object.values(out.at(-1)?.why || {}).find((x) => x === 'removed' || x === 'expired');
        person(me.id, leave, sent ? 'Saved.' : no ? 'Relays refuse this device. Approve it again from Your devices.' : '');
      } catch (x) { err.textContent = x.message; save.disabled = false; save.textContent = 'Save'; }
    } },
      el('header', { class: 'bar' }, el('button', { type: 'button', class: 'plain', onclick: done }, 'Cancel'), el('h1', {}, 'Edit profile'), save),
      err,
      !r.answered && el('p', { class: 'note' }, el('span', { class: 'warn' }, icon('alert')), el('span', {}, 'No relay is answering. If you changed your profile on another device, saving here will replace that.')),
      el('div', { class: 'photo' }, photo, el('div', {}, el('label', { for: 'photo', class: 'btn ghost small' }, 'Change photo'), file, note, off)),
      text('name', 'Name', v.name, { maxlength: MOST.name * 2, autocomplete: 'nickname' }),
      text('about', 'About you', v.about, { maxlength: MOST.about * 2, rows: 4 }, 'textarea'),
      text('link', 'Link', v.link?.replace(/^https:\/\//, '').replace(/\/$/, ''), { inputmode: 'url', placeholder: 'Your site or shop', maxlength: MOST.link, autocapitalize: 'off', spellcheck: 'false' }),
      text('tips', 'Where tips go', v.tips, { autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', placeholder: 'A Dogecoin address' }, 'input',
        el('p', { class: 'note tight' }, el('span', { class: 'warn' }, icon('alert', 18)), el('span', {}, 'Everyone can look up what this address holds. Use one you don’t save in.'))),
      el('p', { class: 'note' }, 'Everything here is public, and copies can outlive a change.'));
    drawn();
    show('edit', form);
  }
  return { person, load, edit, mine: () => seen.get(me.id) };
}
