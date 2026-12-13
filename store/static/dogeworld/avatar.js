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
const cloth = (c) => mat(c, { rough: 0.78, sheen: 0.4, sheenColor: 0x8a8a8a });   // wool suit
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

// Model library is injected by models.js (keeps this file free of loader code).
export const ModelLibrary = { get: () => null };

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
    const tpl = ModelLibrary.get(look.character?.key);
    if (tpl) { this._useModel(tpl, look); return; }
    this._sculpt(look);
  }

  // ---------------- sculpted Shiba ----------------
  _sculpt(look) {
    const b = this.bulk, ex = b > 1;
    const ch = look.character?.spec || {};
    const furC = col(ch.fur, '#d9a441');
    const furM = ch.glow ? mat(furC, { rough: 0.35, metal: 0.45, emissive: 0x5a3d06, sheen: 1 }) : fur(furC);
    const creamM = fur(col(ch.belly, '#f6ead2'));
    const dark = mat(0x101010, { rough: 0.3, clear: 0.6 });
    const top = look.top?.spec;
    const jacketM = top ? cloth(col(top.color, '#141414')) : furM;
    const trousersM = top?.model === 'suit' ? jacketM : cloth(0x1a1a1a);
    const p = this.parts = {};

    // legs: pivot at the hip so they swing
    for (const side of [-1, 1]) {
      const leg = new THREE.Group(); leg.position.set(0.17 * b * side, 0.92, 0); this.body.add(leg);
      mesh(cap(0.135 * b, 0.5), trousersM, 0, -0.38, 0, leg);
      const shoe = mesh(cap(0.105 * b, 0.2), leather(), 0, -0.84, 0.07, leg); shoe.rotation.x = Math.PI / 2; shoe.scale.set(1.05, 1, 0.75);
      p[side < 0 ? 'legL' : 'legR'] = leg;
    }
    // hips + torso: V-shaped for the executive
    mesh(cap(0.27 * b, 0.12), trousersM, 0, 1.0, 0, this.body).scale.set(1.15, 1, 0.82);
    const chestW = ex ? 1.22 : 1.04;
    const chest = mesh(cap(0.33 * b, 0.42), jacketM, 0, 1.42, 0, this.body); chest.scale.set(chestW, 1, 0.78);
    p.torso = chest;
    if (ex) mesh(ball(0.36 * b), jacketM, 0, 1.6, -0.02, this.body).scale.set(1.3, 0.62, 0.75);   // broad upper chest
    // neck + fur ruff
    mesh(new THREE.CylinderGeometry(0.15 * b, 0.17 * b, 0.18, 14), furM, 0, 1.86, 0, this.body);
    if (!top) mesh(ball(0.22 * b), creamM, 0, 1.5, 0.17 * b, this.body).scale.set(1, 1.4, 0.55);  // bare chest fur

    // shoulders + arms (pivot at the shoulder)
    const sx = 0.43 * b * chestW;
    for (const side of [-1, 1]) {
      mesh(ball(0.17 * b * (ex ? 1.15 : 1)), jacketM, sx * side, 1.72, 0, this.body).scale.set(1.1, 0.85, 0.95);
      const arm = new THREE.Group(); arm.position.set(sx * side, 1.72, 0); this.body.add(arm);
      mesh(cap(0.105 * b * (ex ? 1.15 : 1), 0.42), jacketM, 0, -0.33, 0, arm);
      if (top?.model === 'suit') mesh(new THREE.TorusGeometry(0.1 * b, 0.025, 6, 16), mat(0xf4f1ea, { rough: 0.6 }), 0, -0.6, 0, arm).rotation.x = Math.PI / 2;
      mesh(ball(0.1 * b), furM, 0, -0.68, 0.01, arm).scale.set(0.95, 1.05, 1);          // paw
      p[side < 0 ? 'armL' : 'armR'] = arm;
    }
    p.sleeveL = p.armL.children[0]; p.sleeveR = p.armR.children[0];

    // head
    const h = new THREE.Group(); h.position.set(0, 2.18, 0.02); this.body.add(h); p.head = h;
    mesh(ball(0.37, 28), furM, 0, 0, 0, h).scale.set(1.05, 0.93, 0.98);                       // cranium
    for (const s of [-1, 1]) mesh(ball(0.19), creamM, 0.17 * s, -0.12, 0.17, h).scale.set(1, 0.85, 0.9);   // cheeks
    mesh(ball(0.2, 24), creamM, 0, -0.1, 0.28, h).scale.set(0.88, 0.7, 1.05);                  // muzzle
    mesh(ball(0.065, 14), dark, 0, -0.03, 0.49, h).scale.set(1.35, 0.95, 1);                  // nose
    mesh(new THREE.TorusGeometry(0.05, 0.012, 6, 12, Math.PI), dark, 0, -0.17, 0.44, h).rotation.z = Math.PI;  // smile
    for (const s of [-1, 1]) {
      mesh(ball(0.055, 14), dark, 0.135 * s, 0.07, 0.31, h).scale.set(1, 1.1, 0.7);            // eyes
      mesh(ball(0.016, 8), mat(0xffffff, { rough: 0.1 }), 0.135 * s + 0.018, 0.095, 0.35, h);   // eye shine
      mesh(ball(0.045, 10), creamM, 0.13 * s, 0.17, 0.3, h).scale.set(1.3, 0.75, 0.6);         // Shiba brow dots
      const ear = new THREE.Group(); ear.position.set(0.21 * s, 0.3, -0.03); ear.rotation.set(-0.15, 0, -0.32 * s); h.add(ear);
      mesh(new THREE.ConeGeometry(0.13, 0.3, 4), furM, 0, 0.12, 0, ear).rotation.y = Math.PI / 4;
      mesh(new THREE.ConeGeometry(0.075, 0.19, 4), creamM, 0, 0.08, 0.04, ear).rotation.y = Math.PI / 4;
    }
    // curled Shiba tail with a cream tip, over the lower back
    const tail = new THREE.Group(); tail.position.set(0, 1.1, -0.3 * b); this.body.add(tail); p.tail = tail;
    const curl = mesh(new THREE.TorusGeometry(0.15, 0.075, 10, 20, Math.PI * 1.55), furM, 0, 0.12, -0.08, tail);
    curl.rotation.set(0, Math.PI / 2, 0.3);
    mesh(ball(0.085), creamM, 0, 0.27, -0.02, tail);

    this._wearTop(top);
    this._wearExtras(look);
  }

  _wearTop(top) {
    if (!top) return;
    const b = this.bulk, ex = b > 1, z = 0.27 * b * (ex ? 1.0 : 0.98);
    const front = new THREE.Group(); front.position.set(0, 0, z); this.body.add(front);
    if (top.model === 'suit') {
      const shirt = mat(0xf4f1ea, { rough: 0.55 });
      mesh(flat([[-0.15, 0], [0.15, 0], [0, -0.42]], 0.015), shirt, 0, 1.84, 0.005, front).scale.set(b, 1, 1);     // shirt V
      for (const s of [-1, 1]) {
        mesh(flat([[0, 0], [0.11 * s, -0.02], [0.03 * s, -0.12]], 0.02), shirt, 0, 1.86, 0.02, front);          // collar points
        mesh(flat([[0.05 * s, 0], [0.2 * s * b, -0.05], [0.1 * s * b, -0.5], [0.01 * s, -0.44]], 0.03),
          cloth(col(top.color, '#141414')), 0, 1.83, 0.03, front);                                                // lapels
      }
      const tie = col(top.tie, '#f5c242');
      mesh(flat([[-0.05, 0], [0.05, 0], [0.04, -0.06], [-0.04, -0.06]], 0.035), satin(tie), 0, 1.83, 0.025, front);  // knot
      mesh(flat([[-0.035, 0], [0.035, 0], [0.065, -0.36], [0, -0.43], [-0.065, -0.36]], 0.02), satin(tie), 0, 1.77, 0.03, front);
      mesh(new THREE.CylinderGeometry(0.018, 0.018, 0.012, 10), goldM(), 0, 1.25, 0.04, front).rotation.x = Math.PI / 2;  // button
      if (top.pin) {
        const pin = mesh(new THREE.CylinderGeometry(0.045, 0.045, 0.015, 18), goldM(), -0.16 * b, 1.7, 0.05, front);
        pin.rotation.x = Math.PI / 2;
      }
      if (top.pocket) mesh(flat([[-0.06, 0], [0.06, 0], [0.03, 0.06], [-0.01, 0.04], [-0.04, 0.07]], 0.01), satin(col(top.pocket, '#f5c242')), 0.17 * b, 1.6, 0.035, front);
    } else if (top.model === 'hoodie') {
      const m = cloth(col(top.color, '#111111'));
      mesh(new THREE.TorusGeometry(0.24 * b, 0.08, 8, 20), m, 0, 1.86, -0.27 * b, front).rotation.x = Math.PI / 2.2;  // hood
      mesh(flat([[-0.16, 0], [0.16, 0], [0.13, -0.14], [-0.13, -0.14]], 0.01), satin(col(top.print, '#f5c242')), 0, 1.55, 0.02, front);
      for (const s of [-1, 1]) mesh(new THREE.CylinderGeometry(0.008, 0.008, 0.22, 6), mat(0xeeeeee), 0.06 * s, 1.72, 0.03, front);  // drawstrings
    }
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
      const g = mesh(new THREE.TorusGeometry(0.25 * this.bulk, 0.028, 8, 28), goldM(), 0, 1.74, 0.1, this.body); g.rotation.x = Math.PI / 2.3;
      mesh(new THREE.CylinderGeometry(0.08, 0.08, 0.025, 18), goldM(), 0, 1.48, 0.3 * this.bulk, this.body).rotation.x = Math.PI / 2;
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
      mesh(new THREE.TorusGeometry(0.1 * this.bulk, 0.028, 8, 18), goldM(), 0, -0.57, 0, p.armR).rotation.x = Math.PI / 2;
      mesh(new THREE.CylinderGeometry(0.045, 0.045, 0.03, 16), mat(0x111111, { metal: 0.5, rough: 0.1, clear: 1 }), 0, -0.57, 0.12 * this.bulk, p.armR).rotation.x = Math.PI / 2;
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

  update(dt, reducedMotion) {
    this.t += dt;
    const now = performance.now();
    if (this.bubble && now > this.bubbleUntil) { this.root.remove(this.bubble); disposeSprite(this.bubble); this.bubble = null; }
    if (this.emote && now > this.emoteUntil) this.emote = null;
    if (this.highlight) this.highlight.rotation.z += dt;
    if (this.mixer) {                    // GLB: named animation clips (see models.js)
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
    this.body.position.y = 0; this.body.rotation.set(0, 0, 0);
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
