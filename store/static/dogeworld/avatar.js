// Shiba avatars built from primitives, dressed from server-issued item specs.
// Specs come from the store (owned + equipped items); nothing here decides ownership.
import * as THREE from './vendor/three.module.min.js';

const GOLD = 0xf5c242;
const mats = new Map();
function mat(color, opts = {}) {
  const key = `${color}|${opts.metal || 0}|${opts.rough ?? 0.7}|${opts.emissive || 0}`;
  if (!mats.has(key)) {
    mats.set(key, new THREE.MeshStandardMaterial({
      color, metalness: opts.metal || 0, roughness: opts.rough ?? 0.7,
      emissive: opts.emissive || 0x000000, emissiveIntensity: opts.emissive ? 0.6 : 0,
    }));
  }
  return mats.get(key);
}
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

export class Avatar {
  constructor({ name = 'Doge', look = {}, isLocal = false, build = 'standard', labelColor = null } = {}) {
    this.root = new THREE.Group();
    this.body = new THREE.Group();
    this.root.add(this.body);
    this.isLocal = isLocal;
    this.bulk = build === 'executive' ? 1.32 : 1;   // the Doge Executive: broad, muscular build
    this.labelColor = labelColor;
    this.anim = 'idle';
    this.emote = null; this.emoteUntil = 0;
    this.t = Math.random() * 10;
    this.parts = {};
    this.wearables = new THREE.Group();
    this.setLook(look);
    this.label = makeLabel(name, isLocal || !!labelColor);
    this.label.position.y = 2.55 + (this.bulk - 1) * 0.6;
    this.root.add(this.label);
    this.bubble = null;
    if (this.bulk > 1) this.root.scale.setScalar(1.08);
  }

  setName(name) {
    this.root.remove(this.label); disposeSprite(this.label);
    this.label = makeLabel(name, this.isLocal || !!this.labelColor); this.label.position.y = 2.55 + (this.bulk - 1) * 0.6; this.root.add(this.label);
  }

  setLook(look) {
    // Rebuild the body + wearables. Cheap: a few dozen primitives.
    while (this.body.children.length) this.body.remove(this.body.children[0]);
    const ch = look.character?.spec || {};
    const fur = col(ch.fur, '#d9a441'), belly = col(ch.belly, '#f6ead2');
    const furM = mat(fur, { emissive: ch.glow ? fur : 0, rough: ch.glow ? 0.35 : 0.8, metal: ch.glow ? 0.3 : 0 });
    const bellyM = mat(belly);
    const dark = mat(0x161616);
    const p = this.parts;

    // legs
    const b = this.bulk;
    p.legL = new THREE.Group(); p.legL.position.set(-0.22 * b, 0.85, 0); this.body.add(p.legL);
    p.legR = new THREE.Group(); p.legR.position.set(0.22 * b, 0.85, 0); this.body.add(p.legR);
    for (const leg of [p.legL, p.legR]) {
      mesh(new THREE.CylinderGeometry(0.13 * b, 0.12 * b, 0.8, 10), mat(0x1a1a1a), 0, -0.4, 0, leg);
      mesh(new THREE.BoxGeometry(0.24 * b, 0.12, 0.38 * b), mat(0x050505, { rough: 0.15, metal: 0.3 }), 0, -0.82, 0.06, leg);
    }
    // torso (fur base; the top item covers it). Executive: V-shaped chest.
    p.torso = mesh(new THREE.CylinderGeometry(0.42 * b * (b > 1 ? 1.12 : 1), 0.36 * b, 0.95, 14), furM, 0, 1.32, 0, this.body);
    mesh(new THREE.SphereGeometry(0.3 * b, 12, 10), bellyM, 0, 1.38, 0.22 * b, this.body).scale.set(1, 1.2, 0.5);
    // arms
    const ax = 0.55 * b * (b > 1 ? 1.08 : 1);
    p.armL = new THREE.Group(); p.armL.position.set(-ax, 1.68, 0); this.body.add(p.armL);
    p.armR = new THREE.Group(); p.armR.position.set(ax, 1.68, 0); this.body.add(p.armR);
    for (const arm of [p.armL, p.armR]) {
      p[arm === p.armL ? 'sleeveL' : 'sleeveR'] = mesh(new THREE.CylinderGeometry(0.11 * b * (b > 1 ? 1.25 : 1), 0.1 * b, 0.7, 10), furM, 0, -0.35, 0, arm);
      mesh(new THREE.SphereGeometry(0.11 * b, 10, 8), furM, 0, -0.72, 0, arm);
    }
    if (b > 1) for (const s of [-1, 1]) mesh(new THREE.SphereGeometry(0.2 * b, 12, 10), furM, s * ax * 0.92, 1.68, 0, this.body);  // shoulders
    // head
    p.head = new THREE.Group(); p.head.position.set(0, 2.05, 0); this.body.add(p.head);
    mesh(new THREE.SphereGeometry(0.36, 18, 14), furM, 0, 0, 0, p.head).scale.set(1.05, 0.95, 1);
    mesh(new THREE.SphereGeometry(0.22, 14, 10), bellyM, 0, -0.1, 0.27, p.head).scale.set(1, 0.75, 1);
    mesh(new THREE.SphereGeometry(0.06, 8, 6), dark, 0, -0.02, 0.48, p.head);
    for (const s of [-1, 1]) {
      mesh(new THREE.SphereGeometry(0.045, 8, 6), dark, 0.13 * s, 0.1, 0.32, p.head);
      const ear = mesh(new THREE.ConeGeometry(0.12, 0.3, 4), furM, 0.22 * s, 0.34, -0.02, p.head);
      ear.rotation.z = -0.25 * s;
    }
    // tail
    p.tail = mesh(new THREE.TorusGeometry(0.16, 0.06, 8, 14, Math.PI * 1.5), furM, 0, 1.05, -0.38, this.body);
    p.tail.rotation.y = Math.PI / 2;

    this._wear(look);
  }

  _wear(look) {
    const p = this.parts;
    const top = look.top?.spec;
    if (top) {
      const c = col(top.color, '#141414');
      const m = mat(c, { rough: top.model === 'suit' ? 0.5 : 0.85 });
      const b = this.bulk, wide = b > 1 ? 1.12 : 1;
      const jacket = mesh(new THREE.CylinderGeometry(0.45 * b * wide, 0.39 * b, 0.98, 14), m, 0, 1.32, 0, this.body);
      jacket.scale.z = 0.95;
      if (b > 1) for (const s of [-1, 1]) mesh(new THREE.SphereGeometry(0.22 * b, 12, 10), m, s * 0.55 * b * 1.08 * 0.92, 1.7, 0, this.body);
      p.sleeveL.material = m; p.sleeveR.material = m;
      if (top.model === 'suit') {
        const z = 0.4 * this.bulk;
        mesh(new THREE.BoxGeometry(0.2 * this.bulk, 0.55, 0.05), mat(0xf4f1ea), 0, 1.5, z, this.body);
        mesh(new THREE.BoxGeometry(0.08, 0.45, 0.06), mat(col(top.tie, '#f5c242'), { metal: 0.4, rough: 0.35 }), 0, 1.47, z + 0.03, this.body);
        if (top.pin) mesh(new THREE.CylinderGeometry(0.05, 0.05, 0.02, 14), mat(0xf5c242, { metal: 1, rough: 0.2, emissive: GOLD }), -0.24 * this.bulk, 1.68, z - 0.02, this.body).rotation.x = Math.PI / 2;
        if (top.pocket) { const sq = mesh(new THREE.ConeGeometry(0.07, 0.1, 3), mat(col(top.pocket, '#f5c242'), { metal: 0.5, rough: 0.3 }), 0.25 * this.bulk, 1.62, z - 0.03, this.body); sq.rotation.z = Math.PI; }
      } else if (top.model === 'hoodie') {
        mesh(new THREE.TorusGeometry(0.3, 0.09, 8, 16), m, 0, 1.85, -0.05, this.body).rotation.x = Math.PI / 2;
        mesh(new THREE.BoxGeometry(0.34, 0.2, 0.05), mat(col(top.print, '#f5c242'), { metal: 0.5, rough: 0.3 }), 0, 1.45, 0.43, this.body);
      }
    }
    const hat = look.hat?.spec;
    if (hat) {
      const c = col(hat.color, '#111111');
      if (hat.model === 'cap') {
        mesh(new THREE.SphereGeometry(0.37, 16, 8, 0, Math.PI * 2, 0, Math.PI / 2), mat(c), 0, 0.12, 0, p.head);
        mesh(new THREE.BoxGeometry(0.42, 0.04, 0.3), mat(c), 0, 0.13, 0.4, p.head);
        mesh(new THREE.BoxGeometry(0.16, 0.12, 0.02), mat(col(hat.trim, '#f5c242'), { metal: 0.6, rough: 0.3 }), 0, 0.3, 0.33, p.head);
      } else if (hat.model === 'tuque') {
        mesh(new THREE.SphereGeometry(0.38, 16, 10, 0, Math.PI * 2, 0, Math.PI / 1.8), mat(c, { rough: 0.95 }), 0, 0.1, 0, p.head).scale.y = 1.15;
        mesh(new THREE.CylinderGeometry(0.39, 0.39, 0.12, 16), mat(col(hat.trim, '#f5c242')), 0, 0.12, 0, p.head);
        mesh(new THREE.SphereGeometry(0.09, 8, 6), mat(col(hat.trim, '#f5c242')), 0, 0.55, 0, p.head);
      } else if (hat.model === 'crown') {
        const gold = mat(c, { metal: 0.9, rough: 0.2, emissive: GOLD });
        mesh(new THREE.CylinderGeometry(0.26, 0.28, 0.16, 12, 1, true), gold, 0, 0.38, 0, p.head);
        for (let i = 0; i < 5; i++) {
          const a = (i / 5) * Math.PI * 2;
          mesh(new THREE.ConeGeometry(0.06, 0.16, 4), gold, Math.sin(a) * 0.25, 0.54, Math.cos(a) * 0.25, p.head);
        }
      }
    }
    const prop = look.prop?.spec;
    if (prop?.model === 'briefcase') {            // carried in the left hand, like the blueprint
      const bc = new THREE.Group(); bc.position.set(0, -0.98, 0.05); p.armL.add(bc);
      mesh(new THREE.BoxGeometry(0.5, 0.36, 0.12), mat(0x0d0d0d, { rough: 0.25, metal: 0.3 }), 0, 0, 0, bc);
      mesh(new THREE.BoxGeometry(0.52, 0.03, 0.14), mat(GOLD, { metal: 1, rough: 0.25 }), 0, 0.15, 0, bc);
      mesh(new THREE.TorusGeometry(0.07, 0.015, 6, 12, Math.PI), mat(GOLD, { metal: 1, rough: 0.25 }), 0, 0.2, 0, bc);
      mesh(new THREE.CylinderGeometry(0.06, 0.06, 0.01, 16), mat(GOLD, { metal: 1, rough: 0.2, emissive: GOLD }), 0, -0.02, 0.065, bc).rotation.x = Math.PI / 2;
    }
    if (look.watch?.spec) mesh(new THREE.TorusGeometry(0.115 * this.bulk, 0.03, 8, 16), mat(GOLD, { metal: 1, rough: 0.2, emissive: GOLD }), 0, -0.62, 0, p.armR).rotation.x = Math.PI / 2;
    const acc = look.accessory?.spec;
    if (acc) {
      if (acc.model === 'chain') {
        const g = mesh(new THREE.TorusGeometry(0.28, 0.035, 8, 24), mat(col(acc.color, '#f5c242'), { metal: 0.95, rough: 0.2, emissive: GOLD }), 0, 1.66, 0.12, this.body);
        g.rotation.x = Math.PI / 2.4;
        mesh(new THREE.CylinderGeometry(0.09, 0.09, 0.03, 16), mat(GOLD, { metal: 1, rough: 0.2, emissive: GOLD }), 0, 1.42, 0.42, this.body).rotation.x = Math.PI / 2;
      } else if (acc.model === 'shades') {
        const m = mat(col(acc.color, '#050505'), { metal: 0.6, rough: 0.15 });
        for (const s of [-1, 1]) mesh(new THREE.BoxGeometry(0.16, 0.09, 0.03), m, 0.13 * s, 0.1, 0.35, p.head);
        mesh(new THREE.BoxGeometry(0.42, 0.025, 0.02), m, 0, 0.13, 0.35, p.head);
      }
    }
  }

  say(text, hideBubbles) {
    if (this.bubble) { this.root.remove(this.bubble); disposeSprite(this.bubble); this.bubble = null; }
    if (hideBubbles) return;
    this.bubble = makeBubble(text);
    this.bubble.position.y = 3.05;
    this.root.add(this.bubble);
    this.bubbleUntil = performance.now() + 6000;
  }

  playEmote(key, ms = 2200) { this.emote = key; this.emoteUntil = performance.now() + ms; }

  update(dt, reducedMotion) {
    this.t += dt;
    const p = this.parts;
    const now = performance.now();
    if (this.bubble && now > this.bubbleUntil) { this.root.remove(this.bubble); disposeSprite(this.bubble); this.bubble = null; }
    if (this.emote && now > this.emoteUntil) this.emote = null;
    const speed = this.anim === 'run' ? 11 : 7;
    const swing = this.anim === 'walk' || this.anim === 'run' ? Math.sin(this.t * speed) * (this.anim === 'run' ? 0.9 : 0.55) : 0;
    const k = reducedMotion ? 0.3 : 1;
    p.legL.rotation.x = swing * k; p.legR.rotation.x = -swing * k;
    p.armL.rotation.set(-swing * 0.8 * k, 0, 0.08); p.armR.rotation.set(swing * 0.8 * k, 0, -0.08);
    this.body.position.y = 0; this.body.rotation.set(0, 0, 0);
    p.head.rotation.set(0, 0, 0);
    p.tail.rotation.z = Math.sin(this.t * 6) * 0.35 * k;
    if (this.anim === 'idle') this.body.position.y = Math.sin(this.t * 2) * 0.02 * k;
    if (this.anim === 'sit' || this.emote === 'emote-sit') {
      this.body.position.y = -0.55; p.legL.rotation.x = p.legR.rotation.x = -1.4;
    }
    switch (this.emote) {
      case 'emote-wave': p.armR.rotation.set(0, 0, -2.6 + Math.sin(this.t * 12) * 0.35 * k); break;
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
    if (this.highlight) this.highlight.rotation.z += dt;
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
    this.root.traverse((o) => { if (o.geometry && o !== this.label && o !== this.bubble) o.geometry.dispose(); });
  }
}

// ---------- text sprites (canvas → texture) ----------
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
