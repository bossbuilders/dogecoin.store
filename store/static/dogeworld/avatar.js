// Shiba avatars, dressed from server-issued item specs. Nothing here decides ownership.
//
// Two ways to draw a character:
//  1. Sculpted from shapes (default): rounded Shiba with muzzle, brows, cheeks, collar, lapels, tie, cuffs, curled tail.
//  2. A real 3D model (GLB) when models/manifest.json lists one for the character (see models.js). Same API, same
//     animation names; wardrobe hats/accessories attach to the model's bones.
import * as THREE from './vendor/three.module.min.js';

const GOLD = 0xf5c242;
const CREAM = 0xf6ead2;
const mats = new Map();
function mat(color, opts = {}) {
  const key = `${color}|${opts.metal || 0}|${opts.rough ?? 0.7}|${opts.emissive || 0}|${opts.sheen || 0}|${opts.clear || 0}`;
  if (!mats.has(key)) {
    const m = new THREE.MeshPhysicalMaterial({
      color, metalness: opts.metal || 0, roughness: opts.rough ?? 0.7,
      emissive: opts.emissive || 0x000000, emissiveIntensity: opts.emissive ? 0.35 : 0,
      sheen: opts.sheen || 0, sheenRoughness: 0.6, sheenColor: new THREE.Color(opts.sheenColor ?? 0xffffff),
      clearcoat: opts.clear || 0, clearcoatRoughness: 0.15,
    });
    mats.set(key, m);
  }
  return mats.get(key);
}
const fur = (c) => mat(c, { rough: 0.85, sheen: 1, sheenColor: 0xfff2d6 });      // soft, velvety
// Fabric sheen takes the cloth's own colour (a grey sheen washed dark suits out to taupe).
const sheenOf = (c) => new THREE.Color(c).offsetHSL(0, 0, 0.08).getHex();
const cloth = (c) => mat(c, { rough: 0.78, sheen: 0.4, sheenColor: sheenOf(c) });   // wool suit
const satin = (c) => mat(c, { rough: 0.28, metal: 0.35, sheen: 0.8, sheenColor: 0xffe9a8 });
const goldM = () => mat(GOLD, { metal: 1, rough: 0.22, emissive: 0x6b4c05 });
const leather = () => mat(0x050505, { rough: 0.25, clear: 1 });
const col = (hex, fallback) => {
  try { return new THREE.Color(typeof hex === 'string' && /^#[0-9a-f]{6}$/i.test(hex) ? hex : fallback).getHex(); }
  catch { return new THREE.Color(fallback).getHex(); }
};
function mesh(geo, material, x = 0, y = 0, z = 0, parent) {
  const m = new THREE.Mesh(geo, material);
  m.position.set(x, y, z); m.castShadow = true; m.receiveShadow = false;
  if (parent) parent.add(m);
  return m;
}
const cap = (r, len, seg = 12) => new THREE.CapsuleGeometry(r, len, 6, seg);
const ball = (r, seg = 20) => new THREE.SphereGeometry(r, seg, Math.round(seg * 0.75));
function flat(points, depth = 0.02) {          // a thin extruded 2D shape (lapels, collar points, tie)
  const s = new THREE.Shape(points.map(([x, y]) => new THREE.Vector2(x, y)));
  return new THREE.ExtrudeGeometry(s, { depth, bevelEnabled: false });
}

// Pure black cloth has no visible folds at all, so only the very darkest colours get a small lift; anything else
// renders as the exact colour chosen (collections rely on that).
function lift(hex) {
  const c = new THREE.Color(hex), hsl = {}; c.getHSL(hsl);
  if (hsl.l < 0.06) c.setHSL(hsl.h, hsl.s, 0.06);
  return c.getHex();
}
function lathe(pts, seg = 32) {
  // phiStart = PI puts u = 0.5 at the front (+Z), so painted details sit on the chest.
  return new THREE.LatheGeometry(pts.map(([r, y]) => new THREE.Vector2(r, y)), seg, Math.PI);
}
const TORSO_Y0 = 0.88, TORSO_Y1 = 1.98, TORSO_N = 14;
function torsoProfile(b, k) {
  // radius by height (evenly spaced in Y so the painted texture maps linearly to height)
  const key = [[0.88, 0.0], [0.9, 0.24], [1.0, 0.27], [1.15, 0.25 * (k > 1 ? 1.03 : 1)], [1.35, 0.3 * k], [1.55, 0.34 * k],
               [1.7, 0.36 * k], [1.8, 0.33 * k], [1.9, 0.22], [1.98, 0.0]];
  const at = (y) => { for (let i = 1; i < key.length; i++) if (y <= key[i][0]) { const [y0, r0] = key[i - 1], [y1, r1] = key[i]; return r0 + (r1 - r0) * (y - y0) / (y1 - y0); } return 0; };
  const pts = [];
  for (let i = 0; i < TORSO_N; i++) { const y = TORSO_Y0 + (TORSO_Y1 - TORSO_Y0) * i / (TORSO_N - 1); pts.push([Math.max(at(y) * b, i === 0 || i === TORSO_N - 1 ? 0 : 0.02), y]); }
  return { geo: lathe(pts, 40), shoulder: (k > 1 ? 0.37 * k : 0.39) * b };   // arms hang just outside the chest
}
const ty = (y) => (1 - (y - TORSO_Y0) / (TORSO_Y1 - TORSO_Y0)) * 512;   // body height -> texture row
const textures = new Map();
function paint(key, draw) {
  if (textures.has(key)) return textures.get(key);
  const c = document.createElement('canvas'); c.width = 1024; c.height = 512;
  const g = c.getContext('2d'); draw(g, c);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4;
  textures.set(key, t); return t;
}
const css = (hex) => '#' + new THREE.Color(hex).getHexString();
function weave(g, w, h, base) {         // faint fabric texture so suits aren't plastic
  g.fillStyle = css(base); g.fillRect(0, 0, w, h);
  g.globalAlpha = 0.05;
  for (let x = 0; x < w; x += 3) { g.fillStyle = x % 6 ? '#ffffff' : '#000000'; g.fillRect(x, 0, 1, h); }
  g.globalAlpha = 1;
}
function jacketMaterial(top, suitC, ex) {
  const key = `${top.model}|${suitC}|${top.tie}|${top.print}|${top.pin ? 1 : 0}|${top.pocket || ''}|${ex ? 1 : 0}`;
  const map = paint(key, (g, c) => {
    const W = c.width, H = c.height, X = W / 2;        // X = centre of the chest
    weave(g, W, H, suitC);
    if (top.model === 'suit') {
      const lapel = new THREE.Color(suitC).offsetHSL(0, 0, 0.06);
      // shirt V
      g.fillStyle = '#f4f1ea'; g.beginPath(); g.moveTo(X - 46, ty(1.94)); g.lineTo(X + 46, ty(1.94)); g.lineTo(X, ty(1.42)); g.closePath(); g.fill();
      // tie: knot + blade with a satin highlight
      const tie = css(col(top.tie, '#f5c242'));
      g.fillStyle = tie; g.beginPath(); g.moveTo(X - 15, ty(1.92)); g.lineTo(X + 15, ty(1.92)); g.lineTo(X + 11, ty(1.86)); g.lineTo(X - 11, ty(1.86)); g.closePath(); g.fill();
      g.beginPath(); g.moveTo(X - 10, ty(1.86)); g.lineTo(X + 10, ty(1.86)); g.lineTo(X + 20, ty(1.33)); g.lineTo(X, ty(1.27)); g.lineTo(X - 20, ty(1.33)); g.closePath(); g.fill();
      g.fillStyle = 'rgba(255,255,255,0.25)'; g.fillRect(X - 3, ty(1.85), 5, ty(1.36) - ty(1.85));
      // lapels: wide, notched, slightly lighter with a stitched edge
      for (const s of [-1, 1]) {
        g.fillStyle = css(lapel.getHex()); g.beginPath();
        g.moveTo(X + 46 * s, ty(1.95)); g.lineTo(X + 118 * s, ty(1.86)); g.lineTo(X + 96 * s, ty(1.8)); g.lineTo(X + 112 * s, ty(1.74));
        g.lineTo(X + 8 * s, ty(1.38)); g.lineTo(X + 2 * s, ty(1.42)); g.closePath(); g.fill();
        g.strokeStyle = 'rgba(255,255,255,0.12)'; g.lineWidth = 2; g.stroke();
      }
      // jacket opening below the V, buttons, pocket flaps
      g.strokeStyle = 'rgba(0,0,0,0.5)'; g.lineWidth = 3; g.beginPath(); g.moveTo(X, ty(1.38)); g.lineTo(X + 4, ty(0.9)); g.stroke();
      g.fillStyle = '#c9a032'; for (const y of [1.25, 1.12]) { g.beginPath(); g.arc(X + 10, ty(y), 6, 0, Math.PI * 2); g.fill(); }
      g.fillStyle = 'rgba(0,0,0,0.35)'; for (const s of [-1, 1]) g.fillRect(X + (s < 0 ? -150 : 70), ty(1.12), 80, 6);
      if (top.pocket) {                                   // pocket square on the chest pocket
        g.fillStyle = css(col(top.pocket, '#f5c242'));
        g.beginPath(); g.moveTo(X + 70, ty(1.62)); g.lineTo(X + 132, ty(1.62)); g.lineTo(X + 122, ty(1.7)); g.lineTo(X + 104, ty(1.65)); g.lineTo(X + 88, ty(1.71)); g.closePath(); g.fill();
        g.fillStyle = 'rgba(0,0,0,0.4)'; g.fillRect(X + 66, ty(1.62), 70, 4);
      }
      if (top.pin) {                                      // gold Ð lapel pin
        g.fillStyle = '#f5c242'; g.beginPath(); g.arc(X - 72, ty(1.72), 13, 0, Math.PI * 2); g.fill();
        g.fillStyle = '#7a5a0a'; g.font = 'bold 18px Georgia, serif'; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText('Ð', X - 72, ty(1.72) + 1);
      }
    } else if (top.model === 'hoodie') {
      g.fillStyle = 'rgba(0,0,0,0.35)'; g.beginPath(); g.ellipse(X, ty(1.93), 60, 26, 0, 0, Math.PI * 2); g.fill();       // neck opening
      g.strokeStyle = '#e8e4da'; g.lineWidth = 4; for (const s of [-1, 1]) { g.beginPath(); g.moveTo(X + 22 * s, ty(1.9)); g.lineTo(X + 26 * s, ty(1.68)); g.stroke(); }
      const pr = css(col(top.print, '#f5c242'));
      g.fillStyle = pr; g.font = 'bold 64px Georgia, serif'; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText('ÐRIP', X, ty(1.55));
      g.fillStyle = 'rgba(0,0,0,0.25)'; g.fillRect(X - 90, ty(1.22), 180, ty(1.02) - ty(1.22));                       // kangaroo pocket
      g.fillStyle = 'rgba(255,255,255,0.08)'; g.fillRect(0, ty(0.96), W, 10);                                            // ribbed hem
    }
    // side shading so the silhouette stays readable in the dark
    const grad = g.createLinearGradient(0, 0, W, 0);
    grad.addColorStop(0, 'rgba(0,0,0,0.35)'); grad.addColorStop(0.3, 'rgba(0,0,0,0)'); grad.addColorStop(0.7, 'rgba(0,0,0,0)'); grad.addColorStop(1, 'rgba(0,0,0,0.35)');
    g.fillStyle = grad; g.fillRect(0, 0, W, H);
  });
  return new THREE.MeshPhysicalMaterial({ map, roughness: top.model === 'suit' ? 0.7 : 0.85, sheen: 0.5, sheenColor: new THREE.Color(sheenOf(suitC)), sheenRoughness: 0.5 });
}
function furChestMaterial(furC, creamC) {
  const map = paint(`fur|${furC}|${creamC}`, (g, c) => {
    const W = c.width, X = W / 2;
    g.fillStyle = css(furC); g.fillRect(0, 0, W, c.height);
    const grad = g.createRadialGradient(X, ty(1.55), 10, X, ty(1.55), 190);
    grad.addColorStop(0, css(creamC)); grad.addColorStop(0.7, css(creamC)); grad.addColorStop(1, 'rgba(0,0,0,0)');
    g.fillStyle = grad; g.beginPath(); g.ellipse(X, ty(1.5), 150, 230, 0, 0, Math.PI * 2); g.fill();
  });
  return new THREE.MeshPhysicalMaterial({ map, roughness: 0.85, sheen: 1, sheenColor: new THREE.Color(0xfff2d6), sheenRoughness: 0.6 });
}

// Model library is injected by models.js (keeps this file free of loader code).
export const ModelLibrary = { get: () => null };

// ---------- approved Doginal collectibles ----------
const BADGE_SRC = /^\/doginals\/content\/[0-9a-f]{64}i\d{1,6}$/;
const HEX = /^#[0-9a-f]{6}$/i;
const badgeCache = new Map();
function badgeTexture(src) {
  if (!badgeCache.has(src)) {
    badgeCache.set(src, new Promise((resolve) => {
      new THREE.TextureLoader().load(src, (t) => { t.colorSpace = THREE.SRGBColorSpace; t.magFilter = THREE.NearestFilter; t.anisotropy = 4; resolve(t); }, undefined, () => resolve(null));
    }));
  }
  return badgeCache.get(src);
}
// The collection's colours override the player's fur and suit while they wear it.
export function withCollectible(look) {
  const c = look?.collectible?.spec;
  if (!c) return look;
  const out = { ...look };
  const ch = { ...(look.character?.spec || {}) };
  if (HEX.test(c.fur || '')) ch.fur = c.fur;
  if (HEX.test(c.belly || '')) ch.belly = c.belly;
  out.character = { ...(look.character || {}), spec: ch };
  if (HEX.test(c.suit || '')) out.top = { key: look.top?.key || 'collectible-suit', spec: { model: 'suit', ...(look.top?.spec || {}), color: c.suit } };
  return out;
}

export class Avatar {
  constructor({ name = 'Doge', look = {}, isLocal = false, build = 'standard', labelColor = null } = {}) {
    this.root = new THREE.Group();
    this.body = new THREE.Group();
    this.root.add(this.body);
    this.isLocal = isLocal;
    this.bulk = build === 'executive' ? 1.28 : 1;   // the Doge Executive: broad, muscular build
    this.labelColor = labelColor;
    this.anim = 'idle';
    this.emote = null; this.emoteUntil = 0;
    this.t = Math.random() * 10;
    this.parts = {};
    this.setLook(look);
    this.label = makeLabel(name, isLocal || !!labelColor);
    this.label.position.y = this._labelY();
    this.root.add(this.label);
    this.bubble = null;
  }

  _labelY() { return 3.02 + (this.bulk - 1) * 0.5; }

  setName(name) {
    this.root.remove(this.label); disposeSprite(this.label);
    this.label = makeLabel(name, this.isLocal || !!this.labelColor); this.label.position.y = this._labelY(); this.root.add(this.label);
  }

  setLook(look) {
    this.look = look;
    while (this.body.children.length) this.body.remove(this.body.children[0]);
    this.mixer = null; this.actions = null; this.model = null;
    look = withCollectible(look);
    const tpl = ModelLibrary.get(look.character?.key);
    if (tpl) this._useModel(tpl, look); else this._sculpt(look);
    this._wearBadge(look.collectible?.spec);
  }

  // An approved Doginal worn as a round pin on the chest (its picture, served by the store).
  _wearBadge(c) {
    if (!c?.badge || typeof c.image !== 'string' || !BADGE_SRC.test(c.image)) return;
    const b = this.bulk, ex = b > 1;
    const pin = new THREE.Group(); pin.position.set(0.17 * b * (ex ? 1.1 : 1), 1.6, 0.25 * b * (ex ? 1.15 : 1)); pin.rotation.y = 0.25;
    this.body.add(pin);
    mesh(new THREE.CylinderGeometry(0.15, 0.15, 0.025, 32), mat(0xd4af37, { rough: 0.3, metal: 0.8 }), 0, 0, 0, pin).rotation.x = Math.PI / 2;
    const face = new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.5, emissive: 0xffffff, emissiveIntensity: 0.15 });
    const disc = mesh(new THREE.CircleGeometry(0.13, 32), face, 0, 0, 0.014, pin);
    badgeTexture(c.image).then((t) => { if (t) { face.map = t; face.emissiveMap = t; face.needsUpdate = true; } });
    this.parts.badge = disc;
  }

  // ---------------- sculpted Shiba ----------------
  // Bodies are lathed (smooth, shaped profiles). Suit details (shirt, lapels, tie, buttons, pocket square, pin)
  // are painted onto the jacket so they follow its curves, instead of floating as flat pieces.
  _sculpt(look) {
    const b = this.bulk, ex = b > 1;
    const ch = look.character?.spec || {};
    const furC = col(ch.fur, '#d9a441');
    const furM = ch.glow ? mat(furC, { rough: 0.35, metal: 0.45, emissive: 0x5a3d06, sheen: 1 }) : fur(furC);
    const creamM = fur(col(ch.belly, '#f6ead2'));
    const top = look.top?.spec;
    const suitC = top ? lift(col(top.color, '#141414')) : null;
    const jacketM = top ? jacketMaterial(top, suitC, ex) : furChestMaterial(furC, col(ch.belly, '#f6ead2'));
    const trousersM = top?.model === 'suit' ? cloth(suitC) : cloth(0x2a2a2e);
    const p = this.parts = {};

    // legs (pivot at the hip): tapered thigh to ankle, glossy shoes
    const legProfile = lathe([[0.0, -0.86], [0.1, -0.86], [0.105, -0.7], [0.115, -0.45], [0.135, -0.2], [0.15 * b, -0.02], [0.0, 0.02]]);
    for (const side of [-1, 1]) {
      const leg = new THREE.Group(); leg.position.set(0.15 * b * side, 0.95, 0); this.body.add(leg);
      mesh(legProfile, trousersM, 0, 0, 0, leg).scale.z = 0.92;
      const shoe = mesh(ball(0.11, 24), leather(), 0, -0.86, 0.08, leg); shoe.scale.set(1.0, 0.55, 1.9);
      p[side < 0 ? 'legL' : 'legR'] = leg;
    }
    // torso: hips → waist → chest → shoulders, V-shaped; the executive is broader and more muscular
    const k = ex ? 1.22 : 1.0;
    const torso = torsoProfile(b, k);
    const body = mesh(torso.geo, jacketM, 0, 0, 0, this.body); body.scale.z = 0.74;
    p.torso = body;
    const sx = torso.shoulder;
    // shoulders, arms (upper + forearm), cuffs, paws. Pivot at the shoulder for animation.
    for (const side of [-1, 1]) {
      mesh(ball(0.13 * b * (ex ? 1.18 : 1), 24), top ? cloth(suitC) : furM, sx * side * 0.95, 1.73, 0, this.body).scale.set(0.85, 0.75, 0.9);   // deltoid, not a pad
      const arm = new THREE.Group(); arm.position.set(sx * side, 1.74, 0); this.body.add(arm);
      const sleeve = top ? cloth(suitC) : furM;
      mesh(cap(0.105 * b * (ex ? 1.25 : 1), 0.24, 16), sleeve, 0, -0.18, 0, arm);                 // upper arm (biceps)
      const fore = new THREE.Group(); fore.position.set(0, -0.36, 0); fore.rotation.x = -0.12; arm.add(fore);
      mesh(cap(0.092 * b * (ex ? 1.18 : 1), 0.22, 16), sleeve, 0, -0.14, 0, fore);               // forearm
      if (top?.model === 'suit') mesh(new THREE.CylinderGeometry(0.085 * b, 0.085 * b, 0.05, 18), mat(0xf4f1ea, { rough: 0.6 }), 0, -0.3, 0, fore);
      mesh(ball(0.09 * b, 20), furM, 0, -0.38, 0.01, fore).scale.set(0.95, 1.1, 1);               // paw
      p[side < 0 ? 'armL' : 'armR'] = arm;
      p[side < 0 ? 'foreL' : 'foreR'] = fore;
    }
    p.sleeveL = p.armL.children[0]; p.sleeveR = p.armR.children[0];
    // neck
    mesh(new THREE.CylinderGeometry(0.12 * b, 0.15 * b, 0.2, 18), furM, 0, 1.93, 0.01, this.body);
    if (top?.model === 'suit') mesh(new THREE.CylinderGeometry(0.135 * b, 0.15 * b, 0.07, 20, 1, true), mat(0xf4f1ea, { rough: 0.55 }), 0, 1.88, 0.01, this.body);

    // head: rounded skull, tapered muzzle with an orange bridge and cream underside, small cheeks, almond eyes,
    // Shiba brow dots, flat triangular ears with cream insides. Scaled so the body reads heroic, not chibi.
    const h = new THREE.Group(); h.position.set(0, 2.2, 0.03); h.scale.setScalar(0.86); this.body.add(h); p.head = h;
    mesh(ball(0.36, 36), furM, 0, 0, 0, h).scale.set(1.0, 0.9, 0.96);
    mesh(ball(0.17, 32), furM, 0, -0.05, 0.27, h).scale.set(0.9, 0.62, 1.12);                       // muzzle bridge
    mesh(ball(0.17, 32), creamM, 0, -0.11, 0.27, h).scale.set(1.0, 0.62, 1.1);                      // muzzle underside
    for (const s of [-1, 1]) mesh(ball(0.15, 28), creamM, 0.17 * s, -0.12, 0.15, h).scale.set(1.0, 0.8, 0.8);    // cheeks
    mesh(ball(0.12, 24), creamM, 0, -0.22, 0.12, h).scale.set(1.1, 0.6, 1);                       // chin
    mesh(ball(0.058, 18), mat(0x0d0d0d, { rough: 0.25, clear: 1 }), 0, -0.04, 0.46, h).scale.set(1.3, 0.85, 0.9);  // nose
    mesh(new THREE.TorusGeometry(0.035, 0.009, 6, 14, Math.PI), mat(0x1a0d06), 0, -0.13, 0.43, h).rotation.z = Math.PI;  // smile
    const eyeM = mat(0x24130a, { rough: 0.15, clear: 1 });
    for (const s of [-1, 1]) {
      const eye = mesh(ball(0.054, 20), eyeM, 0.125 * s, 0.05, 0.3, h); eye.scale.set(1.3, 0.9, 0.6); eye.rotation.z = 0.18 * s;  // almond
      mesh(ball(0.013, 8), mat(0xffffff, { rough: 0.05 }), 0.125 * s + 0.02, 0.07, 0.33, h);
      mesh(ball(0.04, 14), creamM, 0.12 * s, 0.14, 0.29, h).scale.set(1.4, 0.7, 0.5);              // brow dots
      const ear = new THREE.Group(); ear.position.set(0.19 * s, 0.25, -0.01); ear.rotation.set(-0.12, 0, -0.3 * s); h.add(ear);
      mesh(new THREE.ConeGeometry(0.12, 0.27, 20), furM, 0, 0.11, 0, ear).scale.z = 0.42;
      mesh(new THREE.ConeGeometry(0.075, 0.19, 18), creamM, 0, 0.08, 0.035, ear).scale.z = 0.25;
    }
    // curled Shiba tail with a cream tip, over the lower back
    const tail = new THREE.Group(); tail.position.set(0, 1.08, -0.22 * b); this.body.add(tail); p.tail = tail;
    const curl = mesh(new THREE.TorusGeometry(0.14, 0.07, 14, 24, Math.PI * 1.55), furM, 0, 0.12, -0.08, tail);
    curl.rotation.set(0, Math.PI / 2, 0.3);
    mesh(ball(0.08, 18), creamM, 0, 0.26, -0.02, tail);

    this._wearExtras(look);
    if (this._titles) { const t = this._titles; this._titles = null; this.setTitles(t.split(',').filter(Boolean)); }
  }

  _wearExtras(look) {
    const p = this.parts, h = p.head;
    const hat = look.hat?.spec;
    if (hat) {
      const c = col(hat.color, '#111111');
      if (hat.model === 'cap') {
        mesh(new THREE.SphereGeometry(0.385, 24, 12, 0, Math.PI * 2, 0, Math.PI / 2), cloth(c), 0, 0.1, 0, h).scale.set(1.04, 0.85, 1);
        mesh(new THREE.CylinderGeometry(0.24, 0.24, 0.03, 20, 1, false, -Math.PI / 2, Math.PI), cloth(c), 0, 0.11, 0.3, h).scale.set(1, 1, 0.9);
        mesh(flat([[-0.07, 0], [0.07, 0], [0.07, 0.1], [-0.07, 0.1]], 0.01), satin(col(hat.trim, '#f5c242')), 0, 0.2, 0.34, h).rotation.x = -0.35;
      } else if (hat.model === 'tuque') {
        mesh(new THREE.SphereGeometry(0.39, 24, 14, 0, Math.PI * 2, 0, Math.PI / 1.8), fur(c), 0, 0.08, 0, h).scale.y = 1.15;
        mesh(new THREE.TorusGeometry(0.37, 0.06, 8, 28), fur(col(hat.trim, '#f5c242')), 0, 0.1, 0, h).rotation.x = Math.PI / 2;
        mesh(ball(0.1), fur(col(hat.trim, '#f5c242')), 0, 0.56, 0, h);
      } else if (hat.model === 'crown') {
        mesh(new THREE.CylinderGeometry(0.26, 0.28, 0.16, 16, 1, true), goldM(), 0, 0.36, 0, h);
        for (let i = 0; i < 5; i++) {
          const a = (i / 5) * Math.PI * 2;
          mesh(new THREE.ConeGeometry(0.055, 0.16, 4), goldM(), Math.sin(a) * 0.25, 0.52, Math.cos(a) * 0.25, h);
          mesh(ball(0.03, 8), mat(0xc0392b, { rough: 0.1, clear: 1 }), Math.sin(a) * 0.27, 0.38, Math.cos(a) * 0.27, h);
        }
      }
    }
    const acc = look.accessory?.spec;
    if (acc?.model === 'chain') {
      const g = mesh(new THREE.TorusGeometry(0.19 * this.bulk, 0.024, 8, 32), goldM(), 0, 1.84, 0.07, this.body); g.rotation.x = Math.PI / 2.6;
      mesh(new THREE.CylinderGeometry(0.07, 0.07, 0.022, 20), goldM(), 0, 1.64, 0.26 * this.bulk, this.body).rotation.x = Math.PI / 2.2;
    } else if (acc?.model === 'shades') {
      const m = mat(col(acc.color, '#050505'), { metal: 0.6, rough: 0.1, clear: 1 });
      for (const s of [-1, 1]) mesh(flat([[-0.08, 0.03], [0.08, 0.03], [0.07, -0.04], [-0.06, -0.05]], 0.02), m, 0.14 * s, 0.08, 0.33, h);
      mesh(new THREE.BoxGeometry(0.4, 0.02, 0.02), m, 0, 0.12, 0.34, h);
    }
    if (look.prop?.spec?.model === 'briefcase') {
      const bc = new THREE.Group(); bc.position.set(0, -0.92, 0.04); p.armL.add(bc);
      mesh(new THREE.BoxGeometry(0.48, 0.34, 0.12), leather(), 0, 0, 0, bc);
      mesh(new THREE.BoxGeometry(0.5, 0.025, 0.13), goldM(), 0, 0.14, 0, bc);
      mesh(new THREE.TorusGeometry(0.06, 0.014, 6, 12, Math.PI), goldM(), 0, 0.18, 0, bc);
      mesh(new THREE.CylinderGeometry(0.055, 0.055, 0.01, 18), goldM(), 0, -0.01, 0.065, bc).rotation.x = Math.PI / 2;
    }
    if (look.watch?.spec) {
      const w = p.foreR || p.armR, y = p.foreR ? -0.25 : -0.57;
      mesh(new THREE.TorusGeometry(0.095 * this.bulk, 0.022, 8, 20), goldM(), 0, y, 0, w).rotation.x = Math.PI / 2;
      mesh(new THREE.CylinderGeometry(0.042, 0.042, 0.025, 18), mat(0x111111, { metal: 0.5, rough: 0.1, clear: 1 }), 0, y, 0.1 * this.bulk, w).rotation.x = Math.PI / 2;
    }
  }

  // ---------------- real 3D model (GLB) ----------------
  _useModel(tpl, look) {
    const { object, mixer, actions, bones, def } = tpl.instantiate();
    const s = (def.scale || 1) * (this.bulk > 1 ? 1.06 : 1);
    object.scale.setScalar(s);
    this.body.add(object);
    this.model = object; this.mixer = mixer; this.actions = actions; this.current = null;
    this.parts = { head: bones.head || object, armL: bones.hand_L || object, armR: bones.hand_R || object };
    // Wardrobe hats/accessories ride on the model's bones (their sizes are in the same units as the sculpted Shiba).
    const holder = (bone) => { const g = new THREE.Group(); g.scale.setScalar(1 / s); bone.add(g); return g; };
    const hp = holder(bones.head || object); hp.position.y = def.hat_offset ?? 0;
    this.parts = { head: hp, armL: holder(bones.hand_L || object), armR: holder(bones.hand_R || object) };
    const extras = { hat: look.hat, accessory: look.accessory?.spec?.model === 'shades' ? look.accessory : null };
    this._wearExtras({ ...extras, prop: def.has_briefcase ? null : look.prop, watch: def.has_watch ? null : look.watch });
  }

  _play(name) {
    if (!this.actions) return;
    const a = this.actions[name] || this.actions.idle;
    if (!a || a === this.current) return;
    a.reset().fadeIn(0.25).play();
    if (this.current) this.current.fadeOut(0.25);
    this.current = a;
  }

  say(text, hideBubbles) {
    if (this.bubble) { this.root.remove(this.bubble); disposeSprite(this.bubble); this.bubble = null; }
    if (hideBubbles) return;
    this.bubble = makeBubble(text);
    this.bubble.position.y = this._labelY() + 0.5;
    this.root.add(this.bubble);
    this.bubbleUntil = performance.now() + 6000;
  }

  playEmote(key, ms = 2200) { this.emote = key; this.emoteUntil = performance.now() + ms; }

  // ---- Fight Club ----
  setFighting(on) { this.fighting = on; if (!on) { this.fightMove = null; this.knockedOut = false; } }
  fightAct(move, ms = 450) { this.fightMove = move; this.fightUntil = performance.now() + ms; this.fightStart = performance.now(); }
  knockout() { this.knockedOut = true; this.koAt = performance.now(); }

  update(dt, reducedMotion) {
    this.t += dt;
    const now = performance.now();
    if (this.bubble && now > this.bubbleUntil) { this.root.remove(this.bubble); disposeSprite(this.bubble); this.bubble = null; }
    if (this.emote && now > this.emoteUntil) this.emote = null;
    if (this.highlight) this.highlight.rotation.z += dt;
    if (this.mixer) {                    // GLB: named animation clips (see models.js)
      if (this.fightMove && now > this.fightUntil) this.fightMove = null;
      if (this.knockedOut && this.actions.ko) { this._play('ko'); this.mixer.update(dt); return; }
      if (this.fightMove && this.actions[this.fightMove]) { this._play(this.fightMove); this.mixer.update(dt); return; }
      const emoteClip = { 'emote-wave': 'wave', 'emote-highfive': 'highfive', 'emote-dance': 'dance', 'emote-sit': 'sit', 'emote-moon': 'cheer' }[this.emote];
      this._play(emoteClip && this.actions[emoteClip] ? emoteClip : this.anim);
      this.mixer.update(reducedMotion ? dt * 0.6 : dt);
      return;
    }
    const p = this.parts;
    const speed = this.anim === 'run' ? 11 : 7;
    const swing = this.anim === 'walk' || this.anim === 'run' ? Math.sin(this.t * speed) * (this.anim === 'run' ? 0.85 : 0.5) : 0;
    const k = reducedMotion ? 0.3 : 1;
    p.legL.rotation.x = swing * k; p.legR.rotation.x = -swing * k;
    p.armL.rotation.set(-swing * 0.7 * k, 0, 0.06); p.armR.rotation.set(swing * 0.7 * k, 0, -0.06);
    this.body.position.set(0, 0, 0); this.body.rotation.set(0, 0, 0);
    if (p.foreL) p.foreL.rotation.x = -0.12; if (p.foreR) p.foreR.rotation.x = -0.12;
    p.head.rotation.set(0, Math.sin(this.t * 0.7) * 0.08 * k, 0);
    p.tail.rotation.z = Math.sin(this.t * 6) * 0.3 * k;
    if (this.anim === 'walk' || this.anim === 'run') this.body.position.y = Math.abs(Math.sin(this.t * speed)) * 0.04 * k;
    if (this.anim === 'idle') { this.body.position.y = Math.sin(this.t * 2) * 0.012 * k; p.torso.scale.y = 1 + Math.sin(this.t * 2) * 0.01 * k; }
    if (this.anim === 'sit' || this.emote === 'emote-sit') {
      this.body.position.y = -0.5; p.legL.rotation.x = p.legR.rotation.x = -1.4;
    }
    switch (this.emote) {
      case 'emote-wave': p.armR.rotation.set(0, 0, -2.6 + Math.sin(this.t * 12) * 0.35 * k); p.head.rotation.z = -0.12; break;
      case 'emote-highfive': p.armR.rotation.set(-0.4, 0, -2.9); break;
      case 'emote-dance': {
        this.body.rotation.y = Math.sin(this.t * 6) * 0.5 * k; this.body.position.y = Math.abs(Math.sin(this.t * 8)) * 0.18 * k;
        p.armL.rotation.set(0, 0, 2.2 + Math.sin(this.t * 8) * 0.4 * k); p.armR.rotation.set(0, 0, -2.2 - Math.sin(this.t * 8) * 0.4 * k);
        break;
      }
      case 'emote-moon': {
        p.armL.rotation.set(0, 0, 2.9); p.armR.rotation.set(0, 0, -2.9);
        this.body.position.y = (reducedMotion ? 0.2 : Math.min(1.6, (this.emoteUntil - now < 1100 ? (this.emoteUntil - now) / 700 : 1.6)));
        p.head.rotation.x = -0.4;
        break;
      }
      default: break;
    }
    if (this.fighting) this._fightPose(now, k);
  }

  _fightPose(now, k) {
    const p = this.parts;
    if (this.fightMove && now > this.fightUntil) this.fightMove = null;
    if (this.knockedOut) {                         // fall back onto the canvas
      const a = Math.min(1, (now - this.koAt) / 500);
      this.body.rotation.x = -1.45 * a; this.body.position.y = 0.25 * a;
      p.armL.rotation.set(-0.3, 0, 1.2 * a); p.armR.rotation.set(-0.3, 0, -1.2 * a);
      return;
    }
    const fL = p.foreL, fR = p.foreR;
    // guard: fists up by the chin, slight crouch
    p.armL.rotation.set(-0.9, 0, 0.35); p.armR.rotation.set(-0.75, 0, -0.35);
    if (fL) fL.rotation.x = -1.7; if (fR) fR.rotation.x = -1.8;
    this.body.position.y += -0.05;
    p.legL.rotation.x = Math.max(p.legL.rotation.x, -0.2) + 0.15; p.legR.rotation.x = Math.min(p.legR.rotation.x, 0.2) - 0.25;
    const m = this.fightMove;
    if (!m) return;
    const t = Math.min(1, (now - this.fightStart) / Math.max(1, (this.fightUntil - this.fightStart) * 0.45));
    const ext = Math.sin(Math.min(1, t) * Math.PI / 2) * k + (1 - k);
    switch (m) {
      case 'jab': p.armL.rotation.set(-1.55 * ext - 0.9 * (1 - ext), 0, 0.1); if (fL) fL.rotation.x = -1.7 * (1 - ext); this.body.rotation.y = 0.15 * ext; break;
      case 'cross': p.armR.rotation.set(-1.55 * ext - 0.75 * (1 - ext), 0, -0.1); if (fR) fR.rotation.x = -1.8 * (1 - ext); this.body.rotation.y = -0.4 * ext; break;
      case 'kick': p.legR.rotation.x = -1.35 * ext; this.body.rotation.x = 0.2 * ext; this.body.rotation.y = -0.3 * ext; break;
      case 'block': p.armL.rotation.set(-1.5, 0, 0.25); p.armR.rotation.set(-1.5, 0, -0.25); if (fL) fL.rotation.x = -2.1; if (fR) fR.rotation.x = -2.1; break;
      case 'dodge': this.body.rotation.z = 0.35 * ext; this.body.position.x = -0.25 * ext; this.body.position.y -= 0.12 * ext; break;
      case 'takedown': this.body.rotation.x = 0.65 * ext; this.body.position.y -= 0.25 * ext; p.armL.rotation.set(-1.4, 0, 0.3); p.armR.rotation.set(-1.4, 0, -0.3); break;
      case 'stun': p.head.rotation.x = 0.35; this.body.rotation.x = -0.18; break;
      default: break;
    }
  }

  // Titles won in DogeWorld games: the Fight Club champion wears the gold belt; other champions get a gold star.
  setTitles(list = []) {
    const want = new Set(list || []);
    const key = [...want].sort().join(',');
    if (key === this._titles) return;
    this._titles = key;
    for (const o of this.titleParts || []) { o.parent?.remove(o); o.traverse?.((c) => { c.geometry?.dispose?.(); c.material?.dispose?.(); }); }
    this.titleParts = [];
    const b = this.bulk || 1;
    if (want.has('fight')) {
      const belt = new THREE.Group();
      const band = new THREE.Mesh(new THREE.TorusGeometry(0.36 * b, 0.055, 10, 40), goldM());
      band.rotation.x = Math.PI / 2; band.scale.set(1, 0.78, 1); belt.add(band);
      const plate = new THREE.Mesh(new THREE.CylinderGeometry(0.13, 0.13, 0.04, 24), goldM());
      plate.rotation.x = Math.PI / 2; plate.position.set(0, 0, 0.29 * b); belt.add(plate);
      belt.position.y = 1.02; this.body.add(belt); this.titleParts.push(belt);   // on the body: it moves with fight poses
    }
    if ([...want].some((k) => k !== 'fight')) {
      const star = new THREE.Mesh(new THREE.OctahedronGeometry(0.11), goldM());
      star.position.y = this._labelY() + 0.32; this.root.add(star); this.titleParts.push(star); this.titleStar = star;
    }
  }

  setSelected(on) {
    if (on && !this.highlight) {
      this.highlight = new THREE.Mesh(new THREE.RingGeometry(0.7, 0.82, 32), new THREE.MeshBasicMaterial({ color: GOLD, transparent: true, opacity: 0.85, side: THREE.DoubleSide }));
      this.highlight.rotation.x = -Math.PI / 2; this.highlight.position.y = 0.03;
      this.root.add(this.highlight);
    } else if (!on && this.highlight) {
      this.root.remove(this.highlight); this.highlight.geometry.dispose(); this.highlight.material.dispose(); this.highlight = null;
    }
  }

  dispose() {
    disposeSprite(this.label); if (this.bubble) disposeSprite(this.bubble);
    this.mixer?.stopAllAction();
    this.root.traverse((o) => { if (o.geometry && o !== this.label && o !== this.bubble && !o.userData.sharedGeometry) o.geometry.dispose(); });
  }
}

function textSprite(draw, w, h, worldW) {
  const c = document.createElement('canvas');
  const dpr = 2; c.width = w * dpr; c.height = h * dpr;
  const g = c.getContext('2d'); g.scale(dpr, dpr);
  draw(g);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, transparent: true, depthWrite: false }));
  s.scale.set(worldW, worldW * (h / w), 1);
  s.renderOrder = 10;
  return s;
}

function makeLabel(name, isLocal) {
  return textSprite((g) => {
    g.font = '600 26px "DM Sans", system-ui, sans-serif';
    const w = Math.min(300, g.measureText(name).width + 32);
    g.fillStyle = 'rgba(11,11,11,.78)'; roundRect(g, (320 - w) / 2, 4, w, 40, 20); g.fill();
    g.strokeStyle = isLocal ? '#F5C242' : 'rgba(245,194,66,.35)'; g.lineWidth = 2; g.stroke();
    g.fillStyle = isLocal ? '#F5C242' : '#ECE7DC'; g.textAlign = 'center'; g.textBaseline = 'middle';
    g.fillText(name, 160, 25, 290);
  }, 320, 48, 2.0);
}

function makeBubble(text) {
  const lines = wrap(text, 26).slice(0, 4);
  const h = 24 + lines.length * 30;
  return textSprite((g) => {
    g.fillStyle = 'rgba(236,231,220,.96)'; roundRect(g, 4, 4, 392, h - 8, 18); g.fill();
    g.fillStyle = '#0b0b0b'; g.font = '500 24px "DM Sans", system-ui, sans-serif'; g.textAlign = 'center'; g.textBaseline = 'top';
    lines.forEach((l, i) => g.fillText(l, 200, 14 + i * 30, 380));
  }, 400, h, 3.0);
}

function wrap(text, n) {
  const out = []; let line = '';
  for (const word of String(text).split(/\s+/)) {
    if ((line + ' ' + word).trim().length > n) { if (line) out.push(line); line = word.slice(0, n * 2); }
    else line = (line + ' ' + word).trim();
  }
  if (line) out.push(line);
  return out;
}

function roundRect(g, x, y, w, h, r) {
  g.beginPath(); g.moveTo(x + r, y); g.arcTo(x + w, y, x + w, y + h, r); g.arcTo(x + w, y + h, x, y + h, r);
  g.arcTo(x, y + h, x, y, r); g.arcTo(x, y, x + w, y, r); g.closePath();
}

function disposeSprite(s) { if (!s) return; s.material.map?.dispose(); s.material.dispose(); }
