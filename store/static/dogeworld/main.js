// DogeWorld client entry. The 3D engine only ever sees display data (names, looks, positions).
// No keys, tokens or balances reach this code; purchases happen on normal store pages.
import * as THREE from './vendor/three.module.min.js';
import { Avatar } from './avatar.js';
import { ZONES, setupSky, CITY, buildDogeCity, buildSimpleZone } from './world.js';
import { Live, Interp, api, paidApi } from './net.js';
import { DogeAINPC } from './npc.js';
import { loadModels } from './models.js';
import { createFightUI } from './fight-ui.js';
import { createGamesUI } from './games-ui.js';
import { glow } from './world.js';

const $ = (s) => document.querySelector(s);
const prefs = loadPrefs();
const EMOTE_LABEL = { 'emote-wave': '👋', 'emote-highfive': '✋', 'emote-sit': '🪑', 'emote-dance': '💃', 'emote-moon': '🚀' };

let me, zone, local, live, npc, fightUI, gamesUI, selected = null, follow = null, nearSpot = null, shakeT = 0;
let freezeUntil = 0, slowUntil = 0;       // fight hit-stop and knockout slow motion (animation time only)
const remotes = new Map();   // id -> { avatar, interp, name }

// ---------- renderer ----------
const canvas = $('#scene');
let renderer;
try {
  renderer = new THREE.WebGLRenderer({ canvas, antialias: !prefs.low, powerPreference: 'high-performance' });
} catch {
  document.body.insertAdjacentHTML('beforeend', '<p class="dw-noscript">DogeWorld needs WebGL. Try another browser or turn on hardware acceleration.</p>');
  throw new Error('no webgl');
}
renderer.setPixelRatio(Math.min(devicePixelRatio, prefs.low ? 1 : 2));
renderer.outputColorSpace = THREE.SRGBColorSpace;
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(50, 1, 0.1, 500);
setupSky(scene, renderer, { low: prefs.low });
scene.add(camera);
{ const face = new THREE.PointLight(0xfff0dd, 7, 16, 2); face.position.set(0.6, 0.9, 0); camera.add(face); }   // soft light that follows the camera so faces aren't lost in shadow
function resize() { renderer.setSize(innerWidth, innerHeight, false); camera.aspect = innerWidth / innerHeight; camera.updateProjectionMatrix(); }
addEventListener('resize', resize); resize();

// ---------- input ----------
const keys = new Set();
const typing = () => document.activeElement && ['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName);
addEventListener('keydown', (e) => {
  if (typing()) { if (e.key === 'Escape') document.activeElement.blur(); return; }
  if (gamesUI?.keydown(e)) return;
  if (gamesUI?.active() && !e.target.closest?.('input, textarea')) return;
  if (fightUI?.keydown(e)) return;
  if (e.key === 'Enter') { e.preventDefault(); $('#chat-input').focus(); return; }
  if (e.key === 'Escape') { closePanels(); select(null); return; }
  if (e.key.toLowerCase() === 'e' && nearSpot) { goSpot(nearSpot); return; }
  keys.add(e.key.toLowerCase());
});
addEventListener('keyup', (e) => { keys.delete(e.key.toLowerCase()); fightUI?.keyup(e); });
addEventListener('blur', () => keys.clear());

const stick = { x: 0, y: 0, id: null };
const stickEl = $('#stick'), knob = stickEl.querySelector('.dw-knob');
stickEl.addEventListener('pointerdown', (e) => { stick.id = e.pointerId; stickEl.setPointerCapture(e.pointerId); moveStick(e); });
stickEl.addEventListener('pointermove', (e) => { if (e.pointerId === stick.id) moveStick(e); });
const endStick = (e) => { if (e.pointerId === stick.id) { stick.id = null; stick.x = stick.y = 0; knob.style.transform = ''; } };
stickEl.addEventListener('pointerup', endStick); stickEl.addEventListener('pointercancel', endStick);
function moveStick(e) {
  const r = stickEl.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2, max = r.width / 2;
  let dx = e.clientX - cx, dy = e.clientY - cy; const d = Math.hypot(dx, dy);
  if (d > max) { dx *= max / d; dy *= max / d; }
  stick.x = dx / max; stick.y = dy / max;
  knob.style.transform = `translate(${dx}px, ${dy}px)`;
}

// camera orbit: drag on the canvas; tap selects a player
const cam = { yaw: 0, pitch: 0.2, dist: 6.5 };   // low and close, over the shoulder: faces, not the tops of heads
let drag = null;
canvas.addEventListener('pointerdown', (e) => { drag = { x: e.clientX, y: e.clientY, moved: 0, id: e.pointerId }; canvas.setPointerCapture(e.pointerId); });
canvas.addEventListener('pointermove', (e) => {
  if (!drag || e.pointerId !== drag.id) return;
  const dx = e.clientX - drag.x, dy = e.clientY - drag.y; drag.x = e.clientX; drag.y = e.clientY; drag.moved += Math.abs(dx) + Math.abs(dy);
  cam.yaw -= dx * 0.006; cam.pitch = Math.min(1.1, Math.max(0.02, cam.pitch + dy * 0.004));
});
canvas.addEventListener('pointerup', (e) => { if (drag && drag.moved < 8) pick(e.clientX, e.clientY); drag = null; });
canvas.addEventListener('wheel', (e) => { cam.dist = Math.min(18, Math.max(3, cam.dist + e.deltaY * 0.01)); }, { passive: true });

const ray = new THREE.Raycaster(), ndc = new THREE.Vector2();
function pick(x, y) {
  ndc.set((x / innerWidth) * 2 - 1, -(y / innerHeight) * 2 + 1);
  ray.setFromCamera(ndc, camera);
  const roots = [...remotes.values()].map((r) => r.avatar.root);
  if (npc) roots.push(npc.avatar.root);
  const hit = ray.intersectObjects(roots, true)[0];
  if (!hit) return select(null);
  if (npc) { let o = hit.object; while (o) { if (o === npc.avatar.root) { select(null); openDogeAI(); return; } o = o.parent; } }
  for (const [id, r] of remotes) { let o = hit.object; while (o) { if (o === r.avatar.root) return select(id); o = o.parent; } }
}

// ---------- boot ----------
boot().catch((e) => { console.error(e); toast(e.status === 401 ? 'Sign in with your wallet to play.' : 'DogeWorld could not load. Refresh to try again.'); });

async function boot() {
  me = await api('/dogeworld/api/me');
  await loadModels();          // real 3D characters if the server has any; otherwise the sculpted Shibas
  enterZone('genesis-plaza');
  local = new Avatar({ name: me.player.display_name, look: me.player.look, isLocal: true });
  local.root.position.copy(zone.spawn);
  scene.add(local.root);
  buildEmoteBar(); buildWardrobe();
  api('/dogeworld/api/city/doge-city').then((c) => buildPlotList(c.parcels, 'doge-city')).catch(() => {});
  buildTravel();
  npc = new DogeAINPC(scene, { serverOffsetMs: (me.server_time_ms || Date.now()) - Date.now() });
  setupDogeAI();
  fightUI = createFightUI({ $, api, toast, getLive: () => live, getNpc: () => npc, local, remotes, me, closePanels, openPanel,
    setFollow: (v) => { follow = v; }, spark: (av) => { if (!av) return; const p = av.root.position; const s = glow(scene, p.x, 2.4, p.z, 1.4, 0xffffff, 0.95); setTimeout(() => scene.remove(s), 140); },
    shake: (a) => { shakeT = Math.max(shakeT, a); },
    hitstop: (ms) => { if (!prefs.reducedMotion) freezeUntil = Math.max(freezeUntil, performance.now() + ms); },
    slowmo: (ms) => { if (!prefs.reducedMotion) slowUntil = Math.max(slowUntil, performance.now() + ms); } });
  $('#btn-fightclub').addEventListener('click', () => fightUI.open());
  gamesUI = createGamesUI({ $, api, toast, getLive: () => live, closePanels, openPanel, openFight: () => fightUI.open(),
    players: () => [...remotes.entries()].map(([id, r]) => ({ id, name: r.name, playing: !!r.playing })),
    myPid: () => live?.you?.id });
  $('#btn-games').addEventListener('click', () => gamesUI.open());
  if (me.live.enabled) {
    live = new Live({ url: me.live.url, zone: 'genesis-plaza', onEvent, onStatus });
    live.connect();
  } else onStatus('disabled');
  requestAnimationFrame(loop);
}

function enterZone(id) {
  if (zone) scene.remove(zone.group);
  const z = me.zones.find((x) => x.id === id);
  zone = ZONES[id] ? ZONES[id](scene, { low: prefs.low })
    : z?.city ? buildDogeCity(scene, { low: prefs.low }) : buildSimpleZone(scene, z?.name || id);
  zone.id = id; zone.city = z?.city || null;
  $('#zone-name').textContent = me.zones.find((z) => z.id === id)?.name || id;
  if (npc) npc.avatar.root.visible = id === 'genesis-plaza';
  if (zone.city) loadCity();
}

// ---------- travelling between zones ----------
async function travel(id) {
  if (!me.zones.some((z) => z.id === id) || zone?.id === id) return;
  closePanels(); hideToast(); nearSpot = null; follow = null;
  for (const rid of [...remotes.keys()]) removeRemote(rid);
  enterZone(id);
  local.root.position.copy(zone.spawn);
  if (live) live.switchZone(id);
  toast(`Welcome to ${me.zones.find((z) => z.id === id)?.name || id}`);
}
const walletBase = (document.querySelector('meta[name=dsw-origin]')?.content || '') + '/wallet/';
async function loadCity({ keepPlace = false } = {}) {
  try {
    const slug = zone?.city; if (!slug) return;
    const c = await api(`/dogeworld/api/city/${slug}`);
    if (zone?.city !== slug) return;
    zone.setParcels(c.parcels, { buyUrl: document.querySelector('meta[name=dsw-origin]') ? walletBase : '' });
    if (!keepPlace) local.root.position.copy(zone.spawn);
    if (pendingPlot) { goPlot(pendingPlot); pendingPlot = null; }
    const mine = c.parcels.filter((p) => p.owner?.me).length;
    const cname = me.zones.find((z) => z.id === zone.id)?.name || slug;
    if (!c.parcels.length) toast(slug === 'doge-city' ? 'Doge City opens with the first land drop.' : `${cname} opens when its founder drops land.`);
    else toast(`${c.parcels.length} parcels · ${c.parcels.filter((p) => p.owner).length} owned${mine ? ` · ${mine} yours` : ''}`);
    buildPlotList(c.parcels, slug);
  } catch (e) { toast('Could not load this city. Try again in a moment.'); }
}

// ---------- your plots ----------
let editingPlot = null, pendingPlot = null;
function goPlot(id) {
  const p = zone.byId?.(id); if (!p) return;
  const w = zone.worldOf(p); local.root.position.set(w.x, 0, w.z + CITY.plot / 2 + 0.6); openPlot(id);
}
function buildPlotList(parcels, slug = 'doge-city') {
  const host = $('#plot-list'); if (!host) return; host.textContent = '';
  const mine = parcels.filter((p) => p.owner?.me);
  $('#plot-none').classList.toggle('hidden', mine.length > 0);
  for (const p of mine) {
    const b = document.createElement('button'); b.type = 'button'; b.className = 'dw-item'; b.textContent = `(${p.x}, ${p.y})${p.build?.title ? ' · ' + p.build.title : ''}`;
    const zid = slug === 'doge-city' ? 'doge-city' : `city-${slug}`;
    b.addEventListener('click', () => { closePanels(); if (zone.id === zid) goPlot(p.id); else { pendingPlot = p.id; travel(zid); } });
    host.appendChild(b);
  }
}
let placing = null, placeSlot = 7;
function slotButtons() {
  const host = $('#place-slots'); host.textContent = '';
  const used = new Map((editingPlot.items || []).map((i) => [i.slot, i]));
  for (let s = 0; s < 9; s++) {
    const b = document.createElement('button'); b.type = 'button'; b.className = 'dw-slot-b' + (s === placeSlot ? ' on' : '');
    const blocked = editingPlot.build && s < 6;
    b.disabled = blocked; b.textContent = used.has(s) ? '■' : ''; b.setAttribute('aria-label', `Spot ${s + 1}${used.has(s) ? ' (taken)' : ''}${blocked ? ' (building)' : ''}`);
    b.addEventListener('click', () => { placeSlot = s; slotButtons(); }); host.appendChild(b);
  }
}
async function loadPlaceables() {
  const host = $('#place-items'); host.textContent = ''; $('#place-form').classList.add('hidden');
  let r; try { r = await api('/dogeworld/api/city/placeables'); } catch { return; }
  $('#place-none').classList.toggle('hidden', r.items.length > 0);
  for (const it of r.items) {
    const b = document.createElement('button'); b.type = 'button'; b.className = 'dw-item';
    if (it.kind === 'image') { const im = document.createElement('img'); im.src = it.image; im.alt = ''; im.className = 'dw-dg'; b.appendChild(im); }
    b.append(document.createTextNode((it.name || 'Doginal') + (it.placed ? (it.placed.parcel === editingPlot.id ? ' · here' : ' · elsewhere') : '')));
    b.addEventListener('click', () => {
      placing = it; placeSlot = it.placed && it.placed.parcel === editingPlot.id ? it.placed.slot : (editingPlot.build ? 7 : 4);
      $('#place-form').classList.remove('hidden'); $('#place-remove').classList.toggle('hidden', !(it.placed && it.placed.parcel === editingPlot.id));
      host.querySelectorAll('.dw-item').forEach((x) => x.classList.toggle('on', x === b)); slotButtons();
    });
    host.appendChild(b);
  }
}
$('#place-go')?.addEventListener('click', async () => {
  if (!placing || !editingPlot) return;
  try {
    await paid('/dogeworld/api/city/place', { parcel: editingPlot.id, slot: placeSlot, item: placing.id, size: $('#place-size').value, rot: +$('#place-rot').value });
    closePanels(); toast('Placed!'); loadCity({ keepPlace: true });
  } catch (e) { toast(e.data?.error || e.message); }
});
$('#place-remove')?.addEventListener('click', async () => {
  if (!placing?.placed) return;
  try { await api('/dogeworld/api/city/place', { parcel: placing.placed.parcel, slot: placing.placed.slot }); closePanels(); toast('Removed.'); loadCity({ keepPlace: true }); }
  catch (e) { toast(e.data?.error || e.message); }
});
function openPlot(id) {
  const p = zone.byId?.(id); if (!p) return;
  editingPlot = p; openPanel('plot'); loadPlaceables();
  $('#plot-title-h').textContent = `Your plot (${p.x}, ${p.y})${p.tier !== 'regular' ? ' · ' + p.tier : ''}`;
  $('#plot-style').value = p.build?.style || 'cottage'; $('#plot-color').value = p.build?.color || '#c98a3a'; $('#plot-name').value = p.build?.title || '';
}
// Platform fees: the store asks for the fee, ÐWallet pays it, then the action goes through.
function paid(url, body) {
  return paidApi(url, body, { pay: window.dswAsk, onPaying: (p) => toast(`Fee of Ð${p.doge} sent. Waiting for the network…`) });
}

// ---------- travel list + founding a city ----------
function buildTravel() {
  const host = $('#travel-list'); if (!host) return; host.textContent = '';
  for (const z of me.zones.filter((x) => x.id === 'genesis-plaza' || x.city)) {
    const b = document.createElement('button'); b.type = 'button'; b.className = 'dw-item'; b.textContent = z.name;
    b.addEventListener('click', () => travel(z.id)); host.appendChild(b);
  }
}
async function openFound() {
  openPanel('found');
  $('#found-msg').textContent = '';
  let r; try { r = await api('/dogeworld/api/cities'); } catch (e) { $('#found-msg').textContent = e.message; return; }
  const sel = $('#found-founder'); sel.textContent = '';
  for (const a of r.addresses) { const o = document.createElement('option'); o.value = a; o.textContent = a; sel.appendChild(o); }
  $('#found-none').classList.toggle('hidden', r.addresses.length > 0);
  $('#found-go').disabled = !r.addresses.length;
  $('#found-fee').textContent = r.fee_doge ? `Founding a city costs Ð${r.fee_doge}, paid from your ÐWallet.` : '';
  const mine = $('#found-mine'); mine.textContent = '';
  for (const slug of r.mine) {
    const c = r.cities.find((x) => x.slug === slug); if (!c) continue;
    const li = document.createElement('li');
    const go = document.createElement('button'); go.type = 'button'; go.className = 'dw-link'; go.textContent = c.name;
    go.addEventListener('click', () => travel(c.zone));
    const snap = document.createElement('a'); snap.href = `/dogeworld/api/cities/${slug}/snapshot.json`; snap.textContent = 'Snapshot (JSON to inscribe)';
    li.append(go, ' · ', snap); mine.appendChild(li);
  }
  $('#found-mine-h').classList.toggle('hidden', !r.mine.length);
}
$('#btn-found')?.addEventListener('click', openFound);
$('#found-go')?.addEventListener('click', async () => {
  const msg = $('#found-msg');
  try {
    const r = await paid('/dogeworld/api/cities', { name: $('#found-name').value, description: $('#found-desc').value, founder: $('#found-founder').value });
    Object.assign(me, await api('/dogeworld/api/me')); buildTravel(); closePanels();
    toast(`${r.city.name} is founded. Drop its land from ÐWallet → Drops.`);
    travel(r.city.zone);
  } catch (e) { msg.textContent = e.data?.error || e.message || 'Could not found the city.'; }
});
$('#plot-save')?.addEventListener('click', async () => {
  if (!editingPlot) return;
  try {
    await paid('/dogeworld/api/city/plot', { id: editingPlot.id, style: $('#plot-style').value, color: $('#plot-color').value, title: $('#plot-name').value });
    closePanels(); toast('Built!'); loadCity({ keepPlace: true });
  } catch (e) { toast(e.data?.error || e.message); }
});

// ---------- live events ----------
function onStatus(s, welcome) {
  const el = $('#live-status');
  const text = { connecting: 'Connecting…', live: 'Live', offline: 'Offline · retrying', signed_out: 'Signed out', elsewhere: 'Open in another tab', removed: 'Removed by a moderator', full: 'Zone full · retrying', disabled: 'Solo mode' }[s] || s;
  el.textContent = text; el.dataset.state = s;
  if (s === 'live' && welcome) {
    for (const id of [...remotes.keys()]) removeRemote(id);
    for (const p of welcome.players) addRemote(p);
    local.root.position.set(welcome.you.x, 0, welcome.you.z);
    local.setTitles(welcome.you.titles || []);
  }
  if (s !== 'live') { for (const id of [...remotes.keys()]) removeRemote(id); }
  if (s === 'elsewhere') toast('DogeWorld is open in another tab or device. This one is paused.');
  updatePlayers();
}

function onEvent(m) {
  if (gamesUI?.onEvent(m)) return;
  if (fightUI?.onEvent(m)) return;
  switch (m.t) {
    case 'join': addRemote(m.p); toast(`${m.p.name} joined`); break;
    case 'leave': removeRemote(m.id); break;
    case 'state': for (const [id, x, z, ry, anim] of m.ps) { const r = remotes.get(id); if (r) r.interp.push(x, z, ry, anim); } break;
    case 'chat': {
      const a = m.id === live.you?.id ? local : remotes.get(m.id)?.avatar;
      if (a && !(remotes.get(m.id)?.muted)) a.say(m.text, prefs.hideChat);
      break;
    }
    case 'emote': {
      const a = m.id === live.you?.id ? local : remotes.get(m.id)?.avatar;
      a?.playEmote(m.key);
      if (m.to && m.to === live.you?.id) toast(`${remotes.get(m.id)?.name || 'Someone'} waved at you 👋`);
      break;
    }
    case 'interact':
      if (m.kind === 'highfive') toast(`${m.name} wants a high five ✋ — tap them and high five back`, 6000);
      if (m.kind === 'follow') toast(`${m.name} is following you`);
      break;
    case 'highfive': {
      for (const id of [m.a, m.b]) (id === live.you?.id ? local : remotes.get(id)?.avatar)?.playEmote('emote-highfive', 1400);
      if ([m.a, m.b].includes(live.you?.id)) toast('High five! ✋');
      break;
    }
    case 'look': { const r = remotes.get(m.id); if (r) { r.avatar.setLook(m.look); r.avatar.setName(m.name); r.name = m.name; updatePlayers(); } break; }
    case 'correct': local.root.position.set(m.x, 0, m.z); break;
    case 'error': if (m.message) toast(m.message); break;
    default: break;
  }
}

function addRemote(p) {
  if (remotes.has(p.id)) removeRemote(p.id);
  const avatar = new Avatar({ name: p.name, look: p.look });
  avatar.root.position.set(p.x, 0, p.z); avatar.root.rotation.y = p.ry;
  const interp = new Interp(); interp.push(p.x, p.z, p.ry, p.anim);
  scene.add(avatar.root);
  remotes.set(p.id, { avatar, interp, name: p.name, muted: prefs.muted.includes(p.id), playing: !!p.playing });
  avatar.setTitles(p.titles || []);
  updatePlayers();
}
function removeRemote(id) {
  const r = remotes.get(id); if (!r) return;
  scene.remove(r.avatar.root); r.avatar.dispose(); remotes.delete(id);
  if (selected === id) select(null);
  if (follow === id) follow = null;
  updatePlayers();
}

// ---------- movement ----------
const v = new THREE.Vector3();
function stepLocal(dt) {
  let fx = 0, fz = 0;
  if (keys.has('w') || keys.has('arrowup')) fz -= 1;
  if (keys.has('s') || keys.has('arrowdown')) fz += 1;
  if (keys.has('a') || keys.has('arrowleft')) fx -= 1;
  if (keys.has('d') || keys.has('arrowright')) fx += 1;
  fx += stick.x; fz += stick.y;
  const followPos = follow === 'dogeai' ? npc?.position : remotes.get(follow)?.avatar.root.position;
  if (follow === 'dogeai' && npc?.engaged) follow = null;
  if (follow && followPos && !fx && !fz) {
    const t = followPos, p = local.root.position;
    const d = Math.hypot(t.x - p.x, t.z - p.z);
    if (d > 2.5) { const a = Math.atan2(t.x - p.x, t.z - p.z) - cam.yaw; fx = Math.sin(a); fz = Math.cos(a); }
  }
  const mag = Math.min(1, Math.hypot(fx, fz));
  const running = keys.has('shift') || mag > 0.92;
  const speed = mag ? (running ? 7 : 3.6) * Math.max(mag, 0.4) : 0;
  if (mag > 0.05) {
    const a = Math.atan2(fx, fz) + cam.yaw;
    v.set(Math.sin(a), 0, Math.cos(a)).multiplyScalar(speed * dt);
    const p = local.root.position;
    let nx = p.x + v.x, nz = p.z + v.z;
    for (const c of zone.colliders) {          // push out of circles (the cage: fighters stay in, others out)
      const dx = nx - c.x, dz = nz - c.z, d = Math.hypot(dx, dz);
      if (c.cage && fightUI?.cageRule() === 'inside') { const R = c.r - 1.3; if (d > R) { nx = c.x + dx / d * R; nz = c.z + dz / d * R; } continue; }
      if (d < c.r) { nx = c.x + (dx / (d || 1)) * c.r; nz = c.z + (dz / (d || 1)) * c.r; }
    }
    const r = Math.hypot(nx, nz);
    if (r > zone.radius) { nx *= zone.radius / r; nz *= zone.radius / r; }
    p.x = nx; p.z = nz;
    const target = a;
    let dr = target - local.root.rotation.y; while (dr > Math.PI) dr -= Math.PI * 2; while (dr < -Math.PI) dr += Math.PI * 2;
    local.root.rotation.y += dr * Math.min(1, dt * 12);
    local.anim = running ? 'run' : 'walk';
    local.emote = null;
  } else local.anim = local.emote === 'emote-sit' ? 'sit' : 'idle';
  live?.move(local.root.position.x, local.root.position.z, local.root.rotation.y, local.anim);

  // shop doors
  const p = local.root.position;
  const spot = zone.spots.find((s) => Math.hypot(s.pos.x - p.x, s.pos.z - p.z) < s.radius) || null;
  if (spot !== nearSpot) {
    nearSpot = spot;
    if (spot) toastAction(spot.label, spot.href, spot); else hideToast();
  }
}

function stepCamera(dt) {
  const p = local.root.position;
  const want = new THREE.Vector3(p.x + Math.sin(cam.yaw) * Math.cos(cam.pitch) * cam.dist, 2.0 + Math.sin(cam.pitch) * cam.dist, p.z + Math.cos(cam.yaw) * Math.cos(cam.pitch) * cam.dist);
  camera.position.lerp(want, prefs.reducedMotion ? 1 : Math.min(1, dt * 8));
  if (shakeT > 0 && !prefs.reducedMotion) { camera.position.x += (Math.random() - 0.5) * shakeT; camera.position.y += (Math.random() - 0.5) * shakeT; shakeT = Math.max(0, shakeT - dt * 1.5); }
  camera.lookAt(p.x + Math.cos(cam.yaw) * 0.45, 1.95, p.z - Math.sin(cam.yaw) * 0.45);
}

// ---------- loop ----------
const clock = new THREE.Clock();
function loop() {
  const dt = Math.min(0.05, clock.getDelta()), t = clock.elapsedTime;
  const now = performance.now();
  const adt = now < freezeUntil ? 0 : now < slowUntil ? dt * 0.3 : dt;     // avatars' animation clock
  stepLocal(dt);
  for (const r of remotes.values()) {
    const s = r.interp.sample();
    if (s) { r.avatar.root.position.set(s.x, 0, s.z); r.avatar.root.rotation.y = s.ry; r.avatar.anim = s.anim; }
    r.avatar.update(adt, prefs.reducedMotion);
  }
  local.update(adt, prefs.reducedMotion);
  npc?.update(adt, local.root.position, prefs.reducedMotion);
  zone.update(t, prefs.reducedMotion);
  stepCamera(dt);
  if (selected) placeTargetCard();
  renderer.render(scene, camera);
  requestAnimationFrame(loop);
}

// ---------- chat & emotes ----------
$('#chat-form').addEventListener('submit', (e) => {
  e.preventDefault();
  const input = $('#chat-input'), text = input.value.trim();
  if (!text) return;
  if (!live?.send({ t: 'chat', text })) local.say(text, prefs.hideChat);
  input.value = ''; input.blur();
});

function buildEmoteBar() {
  const bar = $('#emote-bar'); bar.textContent = '';
  const emotes = me.items.filter((i) => i.slot === 'emote');
  for (const it of emotes) {
    const owned = me.owned.includes(it.key);
    const b = document.createElement(owned ? 'button' : 'a');
    b.className = 'dw-emote' + (owned ? '' : ' locked');
    b.textContent = EMOTE_LABEL[it.key] || '★';
    b.title = owned ? it.name : `${it.name} — get it in the shop`;
    b.setAttribute('aria-label', b.title);
    if (owned) {
      b.type = 'button';
      b.addEventListener('click', () => { if (!live?.send({ t: 'emote', key: it.key })) local.playEmote(it.key); });
    } else if (it.product_url) b.href = it.product_url;
    else continue;
    bar.appendChild(b);
  }
}

// ---------- players & interactions ----------
function select(id) {
  if (selected && remotes.has(selected)) remotes.get(selected).avatar.setSelected(false);
  selected = id;
  const card = $('#target-card');
  if (!id) { card.classList.add('hidden'); return; }
  const r = remotes.get(id);
  r.avatar.setSelected(true);
  $('#target-name').textContent = r.name;
  card.querySelector('[data-interact="follow"]').textContent = follow === id ? 'Stop following' : 'Follow';
  card.classList.remove('hidden');
}
const tmp = new THREE.Vector3();
function placeTargetCard() {
  const r = remotes.get(selected); if (!r) return;
  tmp.copy(r.avatar.root.position); tmp.y = 3.4; tmp.project(camera);
  const card = $('#target-card');
  card.style.left = `${Math.min(innerWidth - 120, Math.max(120, (tmp.x + 1) / 2 * innerWidth))}px`;
  card.style.top = `${Math.max(70, (1 - tmp.y) / 2 * innerHeight - 20)}px`;
}
$('#target-card').addEventListener('click', (e) => {
  if (e.target.dataset.game && selected) { gamesUI.challenge(selected); select(null); return; }
  if (e.target.dataset.fight && selected) { fightUI.challenge(selected, e.target.dataset.fight === 'ranked'); select(null); return; }
  const kind = e.target.dataset.interact; if (!kind || !selected) return;
  if (kind === 'follow') { follow = follow === selected ? null : selected; select(selected); if (follow) live?.send({ t: 'interact', to: selected, kind }); return; }
  if (kind === 'highfive') local.playEmote('emote-highfive', 1200);
  if (!live?.send({ t: 'interact', to: selected, kind })) toast('Live play is offline right now.');
});

function updatePlayers() {
  $('#player-count').textContent = String(remotes.size + (live?.you ? 1 : 0));
  const ul = $('#player-list'); ul.textContent = '';
  if (!remotes.size) { const li = document.createElement('li'); li.className = 'dw-note'; li.textContent = live?.you ? "It's just you here for now. Share the link and bring a friend." : 'Live play is offline.'; ul.appendChild(li); return; }
  for (const [id, r] of remotes) {
    const li = document.createElement('li');
    const name = document.createElement('button'); name.type = 'button'; name.className = 'dw-linkish'; name.textContent = r.name;
    name.addEventListener('click', () => { closePanels(); select(id); });
    const mute = document.createElement('button'); mute.type = 'button'; mute.textContent = r.muted ? 'Unmute' : 'Mute';
    mute.addEventListener('click', () => { r.muted = !r.muted; prefs.muted = r.muted ? [...new Set([...prefs.muted, id])] : prefs.muted.filter((x) => x !== id); savePrefs(); updatePlayers(); });
    const rep = document.createElement('button'); rep.type = 'button'; rep.textContent = 'Report';
    rep.addEventListener('click', () => { live?.send({ t: 'report', id, reason: 'reported from player list' }); toast('Thanks. A moderator will take a look.'); });
    li.append(name, mute, rep); ul.appendChild(li);
  }
}

// ---------- wardrobe ----------
function buildWardrobe() {
  const nameEl = $('#display-name'); nameEl.value = me.player.display_name;
  nameEl.addEventListener('change', async () => {
    try { const r = await api('/dogeworld/api/profile', { display_name: nameEl.value }); me.player.display_name = r.display_name; local.setName(r.display_name); live?.refreshLook(); toast('Name saved'); }
    catch (e) { toast(e.message); nameEl.value = me.player.display_name; }
  });
  const host = $('#wardrobe-slots'); host.textContent = '';
  const titles = { character: 'Character', top: 'Top', hat: 'Hat', accessory: 'Accessory' };
  for (const slot of ['character', 'top', 'hat', 'accessory']) {
    const sec = document.createElement('div'); sec.className = 'dw-slot';
    const h = document.createElement('h3'); h.textContent = titles[slot]; sec.appendChild(h);
    const row = document.createElement('div'); row.className = 'dw-items';
    if (slot === 'hat' || slot === 'accessory') row.appendChild(itemButton({ key: null, name: 'None', rarity: 'common' }, slot, true));
    for (const it of me.items.filter((i) => i.slot === slot)) {
      const owned = me.owned.includes(it.key);
      if (!owned && !it.for_sale) continue;
      row.appendChild(itemButton(it, slot, owned));
    }
    sec.appendChild(row); host.appendChild(sec);
  }
  loadCollectibles();
}
// Approved Doginal collections the player holds (checked by the store with the Doginals indexer).
async function loadCollectibles(fresh = false) {
  const host = $('#collectible-items'); if (!host) return;
  let c;
  try { c = await api('/dogeworld/api/collectibles' + (fresh ? '?fresh=1' : '')); } catch { return; }
  if (!c?.ok) return;
  const btn = $('#collectible-link'); if (btn) btn.dataset.message = c.link_message;
  host.textContent = '';
  const wear = async (id) => {
    try {
      const r = await api('/dogeworld/api/collectibles/equip', { id });
      me.player.look = r.look; local.setLook(r.look); live?.refreshLook(); loadCollectibles();
    } catch (e) { toast(e.message); }
  };
  if (c.items.length) {
    const none = document.createElement('button'); none.type = 'button'; none.className = `dw-item${c.equipped ? '' : ' on'}`; none.textContent = 'None';
    none.addEventListener('click', () => wear(null)); host.appendChild(none);
  }
  for (const it of c.items) {
    const b = document.createElement('button'); b.type = 'button'; b.className = `dw-item r-legendary${c.equipped === it.id ? ' on' : ''}`;
    b.setAttribute('aria-pressed', String(c.equipped === it.id));
    const img = document.createElement('img'); img.src = it.image; img.alt = ''; img.className = 'dw-dg';
    b.append(img, document.createTextNode(it.name || 'Doginal'));
    b.addEventListener('click', () => wear(it.id)); host.appendChild(b);
  }
  $('#collectible-note').textContent = c.items.length ? `From ${c.linked.length} linked address${c.linked.length === 1 ? '' : 'es'}.`
    : 'Hold a Doginal from an approved collection in your ÐWallet (spending or vault) to wear it here.';
}
document.addEventListener('dsw-linked', async (e) => {
  try { await api('/dogeworld/api/collectibles/link', { items: e.detail }); toast('ÐWallet linked'); loadCollectibles(true); }
  catch (err) { toast(err.message); }
});

function itemButton(it, slot, owned) {
  const on = (me.player.equipped[slot] || null) === it.key;
  const el = document.createElement(owned ? 'button' : 'a');
  el.className = `dw-item r-${it.rarity}${on ? ' on' : ''}${owned ? '' : ' locked'}`;
  el.textContent = it.name;
  if (owned) {
    el.type = 'button'; el.setAttribute('aria-pressed', String(on));
    el.addEventListener('click', async () => {
      try {
        const r = await api('/dogeworld/api/profile', { equipped: { [slot]: it.key } });
        me.player.equipped = r.equipped; me.player.look = r.look; local.setLook(r.look); buildWardrobe(); live?.refreshLook();
      } catch (e) { toast(e.message); }
    });
  } else { el.href = it.product_url; el.title = 'Buy in the shop with Ð'; el.append(Object.assign(document.createElement('span'), { className: 'dw-buy', textContent: 'Get' })); }
  return el;
}

// ---------- panels, toasts, settings ----------
document.querySelectorAll('[data-panel]').forEach((b) => b.addEventListener('click', () => openPanel(b.dataset.panel)));
$('#btn-settings').addEventListener('click', () => openPanel('settings'));
document.querySelectorAll('[data-close]').forEach((b) => b.addEventListener('click', closePanels));
function openPanel(name) { closePanels(); $(`#panel-${name}`).classList.remove('hidden'); if (name === 'players') updatePlayers(); }
function closePanels() { document.querySelectorAll('.dw-panel').forEach((p) => p.classList.add('hidden')); }

let toastTimer;
function toast(text, ms = 3500) {
  const el = $('#toast'); el.textContent = text; el.classList.remove('hidden');
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { if (!nearSpot) el.classList.add('hidden'); }, ms);
}
function goSpot(spot) {
  const h = spot.href;
  if (h === '#fightclub') return fightUI?.open();
  if (h === '#arcade') return gamesUI?.open();
  if (h === '#city') return travel('doge-city');
  if (h === '#plaza') return travel('genesis-plaza');
  if (/^#city-[a-z0-9-]+$/.test(h)) return travel(h.slice(1));
  if (h.startsWith('#plot:')) return openPlot(h.slice(6));
  if (h.startsWith('#')) return;
  if (/^https?:/.test(h) && !h.startsWith(location.origin)) window.open(h, '_blank', 'noopener'); else location.href = h;
}
function toastAction(label, href, spot) {
  const el = $('#toast'); el.textContent = '';
  const a = document.createElement('a'); a.href = href; a.className = 'dw-door'; a.textContent = `${label} →`;
  if (href.startsWith('#')) a.addEventListener('click', (e) => { e.preventDefault(); goSpot(spot); });
  const hint = document.createElement('span'); hint.className = 'dw-hint'; hint.textContent = ' (E)';
  el.append(a, hint); el.classList.remove('hidden'); clearTimeout(toastTimer);
}
function hideToast() { $('#toast').classList.add('hidden'); }

for (const [id, key] of [['#opt-reduced-motion', 'reducedMotion'], ['#opt-low-gfx', 'low'], ['#opt-hide-chat', 'hideChat']]) {
  const el = $(id); el.checked = !!prefs[key];
  el.addEventListener('change', () => { prefs[key] = el.checked; savePrefs(); if (key === 'low') toast('Reload the page to apply graphics settings.'); });
}

function loadPrefs() {
  let p = {};
  try { p = JSON.parse(localStorage.getItem('dogeworld.prefs') || '{}') || {}; } catch { /* storage blocked */ }
  return {
    reducedMotion: p.reducedMotion ?? matchMedia('(prefers-reduced-motion: reduce)').matches,
    low: p.low ?? ((navigator.hardwareConcurrency || 4) <= 4 && /Mobi|Android/i.test(navigator.userAgent)),
    hideChat: !!p.hideChat, muted: Array.isArray(p.muted) ? p.muted.slice(0, 200) : [],
  };
}
function savePrefs() { try { localStorage.setItem('dogeworld.prefs', JSON.stringify(prefs)); } catch { /* ignore */ } }

// ---------- DogeAI ----------
function setupDogeAI() {
  $('#ai-mode').textContent = me.is_ceo
    ? 'Executive line: DogeAI knows you as the CEO and can check the business, remember decisions and propose tasks.'
    : 'Ask DogeAI how to play, where things are, or what to try on. It can’t see orders or accounts.';
  if (me.is_ceo) $('#ai-summon').classList.remove('hidden');
  $('#btn-dogeai').addEventListener('click', openDogeAI);
  $('#ai-find').addEventListener('click', () => { follow = 'dogeai'; closePanels(); toast(`Walking to DogeAI, near ${npc.where(zone)}…`); });
  $('#ai-summon').addEventListener('click', () => { npc.summon(local.root.position); closePanels(); toast('DogeAI is on the way.'); });
  aiLine('ai', me.is_ceo ? 'Welcome back, boss. Want the numbers, or a walk around the plaza?' : 'Much wow, welcome to Genesis Plaza! Ask me anything.');
  $('#ai-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const input = $('#ai-input'), text = input.value.trim(); if (!text) return;
    input.value = ''; aiLine('me', text);
    const wait = aiLine('ai wait', 'DogeAI is thinking…');
    try {
      const r = await api('/dogeworld/api/dogeai', { message: text });
      wait.remove(); aiLine('ai', r.reply);
      npc.avatar.say(r.reply.length > 90 ? r.reply.slice(0, 87) + '…' : r.reply, prefs.hideChat);
      if (r.tasks_proposed?.length) aiLine('ai', `${r.tasks_proposed.length} task proposal(s) are waiting for you in Admin → DogeAI.`);
    } catch (err) { wait.remove(); aiLine('ai err', err.data?.error || err.message || 'DogeAI couldn’t answer right now.'); }
  });
}
function openDogeAI() { openPanel('dogeai'); setTimeout(() => $('#ai-input').focus(), 50); }
function aiLine(cls, text) {
  const d = document.createElement('div'); d.className = 'dw-ai-msg ' + cls; d.textContent = text;
  const log = $('#ai-log'); log.appendChild(d); log.scrollTop = log.scrollHeight; return d;
}
