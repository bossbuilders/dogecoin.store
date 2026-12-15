// Zones. Each zone builds its own scene content and returns its interactive spots (shop doors etc).
// Add a zone: write build<Name>(scene, opts) and register it in ZONES. The server lists which zones exist.
import * as THREE from './vendor/three.module.min.js';

const GOLD = 0xf5c242, GOLD2 = 0xc89d1f, INK = 0x0b0b0b;
const M = {
  ground: new THREE.MeshStandardMaterial({ color: 0x141414, roughness: 0.95 }),
  stone: new THREE.MeshStandardMaterial({ color: 0x1e1e1e, roughness: 0.8 }),
  tile: new THREE.MeshStandardMaterial({ color: 0x232019, roughness: 0.55, metalness: 0.1 }),
  gold: new THREE.MeshStandardMaterial({ color: GOLD, metalness: 0.9, roughness: 0.25, emissive: GOLD2, emissiveIntensity: 0.25 }),
  goldGlow: new THREE.MeshStandardMaterial({ color: GOLD, emissive: GOLD, emissiveIntensity: 1.4 }),
  black: new THREE.MeshStandardMaterial({ color: 0x0f0f0f, roughness: 0.35, metalness: 0.4 }),
  glass: new THREE.MeshStandardMaterial({ color: 0x1a2430, roughness: 0.15, metalness: 0.6, emissive: 0x3a2a08, emissiveIntensity: 0.6 }),
  water: new THREE.MeshStandardMaterial({ color: 0x0d1a22, roughness: 0.1, metalness: 0.8, emissive: 0x1a1406, emissiveIntensity: 0.5 }),
  leaf: new THREE.MeshStandardMaterial({ color: 0x1f3a2c, roughness: 0.9 }),
  trunk: new THREE.MeshStandardMaterial({ color: 0x2b2118, roughness: 0.9 }),
};

function box(parent, w, h, d, m, x, y, z) {
  const o = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), m); o.position.set(x, y, z);
  o.castShadow = o.receiveShadow = true; parent.add(o); return o;
}
function cyl(parent, rt, rb, h, m, x, y, z, seg = 24) {
  const o = new THREE.Mesh(new THREE.CylinderGeometry(rt, rb, h, seg), m); o.position.set(x, y, z);
  o.castShadow = o.receiveShadow = true; parent.add(o); return o;
}

function signTexture(text, sub) {
  const c = document.createElement('canvas'); c.width = 1024; c.height = 256;
  const g = c.getContext('2d');
  g.fillStyle = '#0b0b0b'; g.fillRect(0, 0, 1024, 256);
  g.strokeStyle = '#F5C242'; g.lineWidth = 8; g.strokeRect(12, 12, 1000, 232);
  g.fillStyle = '#F5C242'; g.textAlign = 'center'; g.textBaseline = 'middle';
  g.font = '400 112px Cardo, Georgia, serif'; g.fillText(text, 512, sub ? 108 : 128, 960);
  if (sub) { g.font = '500 40px "DM Sans", system-ui, sans-serif'; g.fillStyle = '#ECE7DC'; g.fillText(sub, 512, 196, 960); }
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4;
  return t;
}

function storefront(group, { x, z, ry, w = 12, h = 9, title, sub, href, label }) {
  const s = new THREE.Group(); s.position.set(x, 0, z); s.rotation.y = ry; group.add(s);
  box(s, w, h, 7, M.black, 0, h / 2, 0);
  box(s, w + 0.4, 0.35, 7.4, M.gold, 0, h + 0.17, 0);
  box(s, w * 0.7, h * 0.45, 0.2, M.glass, 0, h * 0.32, 3.55);
  box(s, 2.6, 4, 0.3, M.goldGlow, 0, 2, 3.6).material = new THREE.MeshStandardMaterial({ color: 0x15110a, emissive: GOLD, emissiveIntensity: 0.35 });
  const sign = new THREE.Mesh(new THREE.PlaneGeometry(w * 0.85, w * 0.85 / 4), new THREE.MeshBasicMaterial({ map: signTexture(title, sub) }));
  sign.position.set(0, h * 0.78, 3.62); s.add(sign);
  const doorWorld = new THREE.Vector3(0, 0, 5.2).applyAxisAngle(new THREE.Vector3(0, 1, 0), ry).add(new THREE.Vector3(x, 0, z));
  const pad = new THREE.Mesh(new THREE.RingGeometry(1.1, 1.35, 40), new THREE.MeshBasicMaterial({ color: GOLD, transparent: true, opacity: 0.8 }));
  pad.rotation.x = -Math.PI / 2; pad.position.set(doorWorld.x, 0.04, doorWorld.z); group.add(pad);
  return { pos: doorWorld, center: new THREE.Vector3(x, 0, z), radius: 2.2, label, href, pad };
}

function lamp(group, x, z) {
  cyl(group, 0.08, 0.12, 4.2, M.black, x, 2.1, z, 10);
  const bulb = cyl(group, 0.28, 0.28, 0.5, M.goldGlow, x, 4.4, z, 12);
  glow(group, x, 4.4, z, 2.6);
  return bulb;
}

function tree(group, x, z, s = 1) {
  cyl(group, 0.18 * s, 0.25 * s, 2.2 * s, M.trunk, x, 1.1 * s, z, 8);
  const top = new THREE.Mesh(new THREE.IcosahedronGeometry(1.3 * s, 0), M.leaf);
  top.position.set(x, 2.9 * s, z); top.castShadow = true; group.add(top);
}

function monument(group) {
  // Center: gold Ð over a fountain ring.
  cyl(group, 7.5, 7.8, 0.6, M.stone, 0, 0.3, 0, 48);
  const water = cyl(group, 6.9, 6.9, 0.1, M.water, 0, 0.62, 0, 48);
  cyl(group, 1.4, 1.8, 2.4, M.black, 0, 1.6, 0, 24);
  const D = new THREE.Group(); D.position.set(0, 4.7, 0); group.add(D);
  const ring = new THREE.Mesh(new THREE.TorusGeometry(1.35, 0.32, 16, 48, Math.PI * 1.15), M.gold);
  ring.rotation.z = -Math.PI * 0.575; D.add(ring);
  box(D, 0.62, 2.95, 0.62, M.gold, -0.62, 0, 0);
  box(D, 1.6, 0.34, 0.5, M.gold, -0.62, 0, 0);
  const halo = new THREE.Mesh(new THREE.RingGeometry(2.1, 2.2, 64), new THREE.MeshBasicMaterial({ color: GOLD, transparent: true, opacity: 0.5, side: THREE.DoubleSide }));
  D.add(halo);
  return { D, water, halo };
}

export function buildGenesisPlaza(scene, { low = false } = {}) {
  const g = new THREE.Group(); g.name = 'genesis-plaza'; scene.add(g);
  const ground = new THREE.Mesh(new THREE.CircleGeometry(95, 64), M.ground);
  ground.rotation.x = -Math.PI / 2; ground.receiveShadow = true; g.add(ground);
  const plaza = new THREE.Mesh(new THREE.CircleGeometry(30, 64), M.tile);
  plaza.rotation.x = -Math.PI / 2; plaza.position.y = 0.01; plaza.receiveShadow = true; g.add(plaza);
  for (let r = 10; r <= 30; r += 10) {
    const line = new THREE.Mesh(new THREE.RingGeometry(r - 0.06, r + 0.06, 96), new THREE.MeshBasicMaterial({ color: GOLD2 }));
    line.rotation.x = -Math.PI / 2; line.position.y = 0.02; g.add(line);
  }
  const mon = monument(g);
  glow(mon.D, 0, 0, 0.4, 7, 0xffc85a, 0.35);
  const lamps = [];
  for (let i = 0; i < 12; i++) {
    const a = (i / 12) * Math.PI * 2;
    lamps.push(lamp(g, Math.sin(a) * 26, Math.cos(a) * 26));
  }
  if (!low) {
    for (let i = 0; i < 18; i++) {
      const a = (i / 18) * Math.PI * 2 + 0.17;
      tree(g, Math.sin(a) * 42, Math.cos(a) * 42, 0.9 + (i % 3) * 0.2);
    }
  }
  const spots = [
    storefront(g, { x: 0, z: -40, ry: 0, w: 16, h: 11, title: 'ÐRIP', sub: 'The Dogecoin.Store label', href: '/collections/drip', label: 'Enter the ÐRIP store' }),
    storefront(g, { x: -38, z: -14, ry: Math.PI * 0.4, title: 'Wardrobe', sub: 'DogeWorld items', href: '/category/dogeworld', label: 'Shop DogeWorld items' }),
    storefront(g, { x: 38, z: -14, ry: -Math.PI * 0.4, title: 'Tip Jar', sub: 'Tip the builders in Ð', href: '/tip/', label: 'Open the tip jar' }),
    storefront(g, { x: -30, z: 28, ry: Math.PI * 0.8, title: 'Sellers', sub: 'Dogecoin businesses', href: '/sellers', label: 'Meet the sellers' }),
    storefront(g, { x: 30, z: 28, ry: -Math.PI * 0.8, title: 'Studio', sub: 'Design your own', href: '/design-your-own', label: 'Open the design studio' }),
    storefront(g, { x: ARCADE.x, z: ARCADE.z, ry: Math.atan2(-ARCADE.x, -ARCADE.z), w: 16, h: 11, title: 'Doge Arcade', sub: 'Chess · Blocks · Poker', href: '#arcade', label: 'Enter the Doge Arcade' }),
    storefront(g, { x: -ARCADE.x, z: ARCADE.z, ry: Math.atan2(ARCADE.x, -ARCADE.z), w: 16, h: 11, title: 'Doge City', sub: 'Land · Build · Visit', href: '#city', label: 'Travel to Doge City' }),
    storefront(g, { x: 0, z: 54, ry: Math.PI, w: 18, h: 12, title: 'Doge Fight Club', sub: 'Spar free · Ranked with a Game Pass', href: '#fightclub', label: 'Enter the Doge Fight Club' }),
  ];
  const octagon = buildOctagon(g);
  const arcade = buildArcadeProps(g);
  // Colliders: circles around the monument and each building (doors stay reachable).
  const colliders = [{ x: 0, z: 0, r: 8 }];
  for (const s of spots) colliders.push({ x: s.center.x, z: s.center.z, r: s.center.z > 50 || s.href === '#arcade' ? 6 : 4.6 });
  for (const c of arcade.colliders) colliders.push(c);
  colliders.push({ x: OCTAGON.x, z: OCTAGON.z, r: OCTAGON.r + 0.8, cage: true });   // fighters are let inside
  return {
    group: g, spawn: new THREE.Vector3(0, 0, 18), radius: 88, spots, colliders, octagon,
    update(t, reduced) {
      if (!reduced) { mon.D.rotation.y = t * 0.4; mon.halo.rotation.z = t * 0.2; }
      for (const s of spots) s.pad.material.opacity = 0.55 + Math.sin(t * 2.5) * (reduced ? 0 : 0.25);
      octagon.update(t, reduced);
      arcade.update(t, reduced);
    },
  };
}

export function buildSimpleZone(scene, title) {
  // Placeholder for zones that are listed but not designed yet: a gold-ringed square with a sign.
  const g = new THREE.Group(); scene.add(g);
  const ground = new THREE.Mesh(new THREE.CircleGeometry(60, 48), M.ground);
  ground.rotation.x = -Math.PI / 2; ground.receiveShadow = true; g.add(ground);
  const sign = new THREE.Mesh(new THREE.PlaneGeometry(12, 3), new THREE.MeshBasicMaterial({ map: signTexture(title, 'Coming soon') }));
  sign.position.set(0, 4, -10); g.add(sign);
  return { group: g, spawn: new THREE.Vector3(0, 0, 10), radius: 55, spots: [], colliders: [], update() {} };
}

// ---------------- placed Doginals (pictures and small 3D models on plots) ----------------
const ITEM_SIZE = { small: 1.2, medium: 2, large: 3.2 };
const MAX_TRIS = 40000;
const texCache = new Map();
function itemTexture(src) {
  if (!texCache.has(src)) texCache.set(src, new Promise((ok) => new THREE.TextureLoader().load(src, (t) => {
    t.colorSpace = THREE.SRGBColorSpace; t.magFilter = THREE.NearestFilter; t.minFilter = THREE.NearestFilter; ok(t);
  }, undefined, () => ok(null))));
  return texCache.get(src);
}
let gltf = null;
async function itemModel(src) {
  if (!gltf) { const m = await import('./vendor/GLTFLoader.js'); gltf = new m.GLTFLoader(); }
  return new Promise((ok) => gltf.load(src, (g) => ok(g.scene), undefined, () => ok(null)));
}
function slotXZ(slot) { return { x: ((slot % 3) - 1) * 2.5, z: (Math.floor(slot / 3) - 1) * 2.5 }; }
function placeItem(parent, it, w) {
  const s = slotXZ(it.slot), h = ITEM_SIZE[it.size] || 2;
  const g = new THREE.Group(); g.position.set(w.x + s.x, 0.2, w.z + s.z); g.rotation.y = -it.rot * Math.PI / 2; parent.add(g);
  if (it.kind === 'model') {
    itemModel(it.src).then((m) => {
      if (!m) return;
      let tris = 0; m.traverse((o) => { if (o.isMesh) { tris += (o.geometry.index ? o.geometry.index.count : o.geometry.attributes.position.count) / 3; o.castShadow = true; } });
      if (tris > MAX_TRIS) return;                       // too heavy for everyone's phone: leave it out
      const box = new THREE.Box3().setFromObject(m), size = box.getSize(new THREE.Vector3());
      const k = h / Math.max(size.x, size.y, size.z, 0.001);
      m.scale.setScalar(k); m.position.set(-(box.min.x + size.x / 2) * k, -box.min.y * k, -(box.min.z + size.z / 2) * k);
      g.add(m);
    });
    return;
  }
  // a picture: framed standee on two little legs
  const frame = new THREE.MeshStandardMaterial({ color: GOLD2, roughness: 0.4, metalness: 0.6 });
  box(g, h + 0.16, h + 0.16, 0.12, frame, 0, h / 2 + 0.35, 0);
  for (const sx of [-1, 1]) box(g, 0.08, 0.4, 0.08, frame, sx * h * 0.35, 0.2, 0);
  const face = new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.8 });
  const pic = new THREE.Mesh(new THREE.PlaneGeometry(h, h), face); pic.position.set(0, h / 2 + 0.35, 0.065); g.add(pic);
  const back = pic.clone(); back.rotation.y = Math.PI; back.position.z = -0.065; g.add(back);
  itemTexture(it.src).then((t) => { if (t) { face.map = t; face.needsUpdate = true; } });
}

// ---------------- Doge City: land parcels from the land drop ----------------
export const CITY = { pitch: 10, plot: 8 };
const PLOT_COLORS = { open: 0x2f5a34, sale: 0x6b5a1e, owned: 0x2a3550, mine: 0x23503f, premium: 0x3a3320 };

function nameTexture(text, sub) {
  const c = document.createElement('canvas'); c.width = 256; c.height = 96; const g = c.getContext('2d');
  g.fillStyle = 'rgba(11,11,11,.85)'; g.fillRect(0, 0, 256, 96); g.strokeStyle = '#F5C242'; g.lineWidth = 3; g.strokeRect(3, 3, 250, 90);
  g.fillStyle = '#F5C242'; g.textAlign = 'center'; g.textBaseline = 'middle'; g.font = '600 30px "DM Sans", system-ui, sans-serif';
  g.fillText(text, 128, sub ? 36 : 48, 236);
  if (sub) { g.fillStyle = '#ECE7DC'; g.font = '400 22px "DM Sans", system-ui, sans-serif'; g.fillText(sub, 128, 70, 236); }
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; return t;
}

function building(parent, style, color) {
  const m = new THREE.MeshStandardMaterial({ color: new THREE.Color(color), roughness: 0.7 });
  const roof = new THREE.MeshStandardMaterial({ color: 0x1a1a1a, roughness: 0.6 });
  if (style === 'garden') {
    for (const [x, z] of [[-2, -2], [2, -1.5], [-1.5, 2], [2, 2]]) tree(parent, x, z, 0.8);
    box(parent, 3, 0.4, 3, m, 0, 0.2, 0);
  } else if (style === 'tower') {
    box(parent, 4.2, 11, 4.2, m, 0, 5.5, 0); box(parent, 4.6, 0.4, 4.6, M.gold, 0, 11.2, 0);
    box(parent, 1.2, 2, 0.2, M.glass, 0, 1, 2.15);
  } else if (style === 'shop') {
    box(parent, 6.4, 4.4, 5, m, 0, 2.2, 0); box(parent, 6.8, 0.3, 5.4, M.gold, 0, 4.55, 0);
    box(parent, 4.6, 1.8, 0.15, M.glass, 0, 1.6, 2.55); box(parent, 6.4, 0.2, 1.4, roof, 0, 3.2, 3.1);
  } else {
    box(parent, 5, 3.4, 4.4, m, 0, 1.7, 0);
    const r = new THREE.Mesh(new THREE.ConeGeometry(4.1, 2.4, 4), roof); r.rotation.y = Math.PI / 4; r.position.y = 4.6; r.castShadow = true; parent.add(r);
    box(parent, 1.1, 2, 0.15, M.glass, 0, 1, 2.25);
  }
}

export function buildDogeCity(scene, { low = false } = {}) {
  const g = new THREE.Group(); g.name = 'doge-city'; scene.add(g);
  const ground = new THREE.Mesh(new THREE.PlaneGeometry(360, 360), new THREE.MeshStandardMaterial({ color: 0x1c1c1c, roughness: 0.95 }));
  ground.rotation.x = -Math.PI / 2; ground.receiveShadow = true; g.add(ground);
  const portal = storefront(g, { x: 0, z: 30, ry: Math.PI, w: 14, h: 9, title: 'Genesis Plaza', sub: 'Back to the plaza', href: '#plaza', label: 'Go back to Genesis Plaza' });
  const monG = new THREE.Group(); g.add(monG); const mon = monument(monG);
  const lots = new THREE.Group(); g.add(lots);
  let tiles = null, parcelSpots = [], byId = new Map();
  const zoneObj = {
    group: g, spawn: new THREE.Vector3(0, 0, 14), radius: 170, spots: [portal], colliders: [],
    parcels: [], center: { x: 0, y: 0 },
    update(t, reduced) { if (!reduced) { mon.D.rotation.y = t * 0.4; } portal.pad.material.opacity = 0.55 + Math.sin(t * 2.5) * (reduced ? 0 : 0.25); },
    worldOf(p) { return { x: (p.x - this.center.x) * CITY.pitch, z: (p.y - this.center.y) * CITY.pitch }; },
    parcelAt(x, z) {
      const px = Math.round(x / CITY.pitch + this.center.x), py = Math.round(z / CITY.pitch + this.center.y);
      return this.parcels.find((p) => p.x === px && p.y === py) || null;
    },
    setParcels(list, { buyUrl } = {}) {
      this.parcels = list;
      while (lots.children.length) { const o = lots.children.pop(); o.traverse?.((m) => { m.geometry?.dispose?.(); }); }
      if (tiles) { g.remove(tiles); tiles.geometry.dispose(); }
      byId = new Map(list.map((p) => [p.id, p]));
      if (!list.length) { this.spots = [portal]; return; }
      const xs = list.map((p) => p.x), ys = list.map((p) => p.y);
      this.center = { x: (Math.min(...xs) + Math.max(...xs)) / 2, y: (Math.min(...ys) + Math.max(...ys)) / 2 };
      // the plaza (premium centre) stays walkable: move the portal and monument just south of the grid
      const south = (Math.max(...ys) - this.center.y) * CITY.pitch + 16;
      tiles = new THREE.InstancedMesh(new THREE.BoxGeometry(CITY.plot, 0.2, CITY.plot), new THREE.MeshStandardMaterial({ roughness: 0.85 }), list.length);
      tiles.receiveShadow = true;
      const mtx = new THREE.Matrix4(), col = new THREE.Color();
      parcelSpots = [];
      list.forEach((p, i) => {
        const w = this.worldOf(p);
        mtx.makeTranslation(w.x, 0.1, w.z); tiles.setMatrixAt(i, mtx);
        const kind = p.owner ? (p.owner.me ? 'mine' : 'owned') : p.sale ? 'sale' : 'open';
        col.setHex(PLOT_COLORS[kind]); if (p.tier !== 'regular' && !p.owner) col.lerp(new THREE.Color(0xc2a633), 0.25); tiles.setColorAt(i, col);
        for (const it of p.items || []) placeItem(lots, it, w);
        if (p.build) {
          const b = new THREE.Group(); b.position.set(w.x, 0.2, w.z); lots.add(b); building(b, p.build.style, p.build.color);
          if (p.build.title) { const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: nameTexture(p.build.title, p.owner?.name || '') })); s.scale.set(5, 1.9, 1); s.position.set(w.x, p.build.style === 'tower' ? 13 : 7.5, w.z); lots.add(s); }
        } else if (p.owner) {
          const post = cyl(lots, 0.08, 0.08, 1.4, M.black, w.x, 0.7, w.z + 3, 6);
          const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: nameTexture(p.owner.name, p.owner.me ? 'Your plot' : '') })); s.scale.set(2.4, 0.9, 1); s.position.set(w.x, 1.75, w.z + 3); lots.add(s);
        } else if (p.sale && !low) {
          const post = cyl(lots, 0.12, 0.12, 2.2, M.gold, w.x + 3.2, 1.1, w.z + 3.2, 8);
          glow(lots, post.position.x, 2.4, post.position.z, 1.2);
        }
        const label = p.owner ? (p.owner.me ? `Build on your plot (${p.x}, ${p.y})` : `${p.owner.name}'s plot (${p.x}, ${p.y})`)
          : p.sale ? `${p.sale.kind === 'english' ? 'Bid on' : 'Buy'} plot (${p.x}, ${p.y})` : `Plot (${p.x}, ${p.y})`;
        const href = p.owner?.me ? `#plot:${p.id}` : p.sale && buyUrl ? `${buyUrl}#buy=${p.sale.listing}` : null;
        if (href) parcelSpots.push({ pos: new THREE.Vector3(w.x, 0, w.z + CITY.plot / 2 + 0.6), radius: 2.2, label, href, pad: { material: {} }, parcel: p });
      });
      tiles.instanceMatrix.needsUpdate = true; if (tiles.instanceColor) tiles.instanceColor.needsUpdate = true;
      g.add(tiles);
      // the gate back to the plaza and the fountain sit just south of the grid
      portal.pad.parent.remove(portal.pad); g.add(portal.pad);
      const gate = g.children.find((o) => o.isGroup && o !== lots && o !== monG && o.position.z === 30);
      if (gate) gate.position.z = south + 6;
      portal.pos.set(0, 0, south + 6 - 5.2); portal.center.set(0, 0, south + 6); portal.pad.position.set(0, 0.04, portal.pos.z);
      monG.position.set(0, 0, south + 22);
      this.colliders = [{ x: 0, z: south + 22, r: 8 }, { x: 0, z: south + 6, r: 4.6 }];
      this.spots = [portal, ...parcelSpots];
      this.radius = Math.max(60, Math.hypot((Math.max(...xs) - this.center.x + 1) * CITY.pitch, (Math.max(...ys) - this.center.y + 2) * CITY.pitch) + 20);
      this.spawn.set(0, 0, south - 4);
    },
    byId: (id) => byId.get(id),
  };
  return zoneObj;
}

export const ZONES = {
  'doge-city': (scene, o) => buildDogeCity(scene, o),
  'genesis-plaza': (scene, o) => buildGenesisPlaza(scene, o),
  'business-district': (scene) => buildSimpleZone(scene, 'Business District'),
  marketplace: (scene) => buildSimpleZone(scene, 'Marketplace'),
};

// ---------------- Doge Fight Club octagon ----------------
export const ARCADE = { x: -54, z: 6 };          // Doge Arcade (chess, blocks, poker)
export const OCTAGON = { x: 0, z: 40, r: 5.4 };   // must match dogeworld/realtime/fight.mjs

function canvasTex(w, h, draw) {
  const c = document.createElement('canvas'); c.width = w; c.height = h;
  draw(c.getContext('2d'), w, h);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4; return t;
}

function buildOctagon(parent) {
  const g = new THREE.Group(); g.position.set(OCTAGON.x, 0, OCTAGON.z); parent.add(g);
  const R = OCTAGON.r + 0.6;
  // canvas floor with the gold Ð and Fight Club lettering
  const floorTex = canvasTex(1024, 1024, (c, w, h) => {
    c.fillStyle = '#1c1a17'; c.fillRect(0, 0, w, h);
    c.strokeStyle = '#3a342a'; c.lineWidth = 3; c.beginPath(); c.arc(w / 2, h / 2, 380, 0, Math.PI * 2); c.stroke();
    c.fillStyle = '#F5C242'; c.font = '400 360px Georgia, serif'; c.textAlign = 'center'; c.textBaseline = 'middle'; c.fillText('Ð', w / 2, h / 2 + 20);
    c.font = '700 56px "DM Sans", system-ui, sans-serif'; c.fillText('DOGE FIGHT CLUB', w / 2, h / 2 + 300);
  });
  const floor = new THREE.Mesh(new THREE.CylinderGeometry(R, R + 0.15, 0.14, 8), [
    new THREE.MeshStandardMaterial({ color: 0x111111, roughness: 0.6 }),
    new THREE.MeshStandardMaterial({ map: floorTex, roughness: 0.85 }),
    new THREE.MeshStandardMaterial({ color: 0x111111 })]);
  floor.position.y = 0.07; floor.rotation.y = Math.PI / 8; floor.receiveShadow = true; g.add(floor);
  // posts, padded tops, chain-link cage, gold top rail
  const post = new THREE.MeshStandardMaterial({ color: 0x0d0d0d, roughness: 0.4, metalness: 0.6 });
  const pad = new THREE.MeshStandardMaterial({ color: 0xF5C242, roughness: 0.5 });
  for (let i = 0; i < 8; i++) {
    const a = (i / 8) * Math.PI * 2 + Math.PI / 8;
    const x = Math.sin(a) * R, z = Math.cos(a) * R;
    const p = new THREE.Mesh(new THREE.CylinderGeometry(0.09, 0.09, 2.2, 10), post); p.position.set(x, 1.15, z); p.castShadow = true; g.add(p);
    const t = new THREE.Mesh(new THREE.CylinderGeometry(0.16, 0.16, 0.35, 12), pad); t.position.set(x, 2.3, z); g.add(t);
  }
  const mesh = canvasTex(256, 256, (c, w, h) => {
    c.clearRect(0, 0, w, h); c.strokeStyle = 'rgba(200,200,200,0.9)'; c.lineWidth = 2;
    for (let i = -h; i < w + h; i += 22) { c.beginPath(); c.moveTo(i, 0); c.lineTo(i + h, h); c.stroke(); c.beginPath(); c.moveTo(i, h); c.lineTo(i + h, 0); c.stroke(); }
  });
  mesh.wrapS = mesh.wrapT = THREE.RepeatWrapping; mesh.repeat.set(14, 2);
  const cage = new THREE.Mesh(new THREE.CylinderGeometry(R, R, 1.9, 8, 1, true),
    new THREE.MeshBasicMaterial({ map: mesh, transparent: true, opacity: 0.35, side: THREE.DoubleSide, depthWrite: false }));
  cage.position.y = 1.15; cage.rotation.y = Math.PI / 8; g.add(cage);
  const rail = new THREE.Mesh(new THREE.TorusGeometry(R, 0.05, 6, 8), new THREE.MeshStandardMaterial({ color: 0xF5C242, metalness: 1, roughness: 0.3 }));
  rail.rotation.set(Math.PI / 2, 0, Math.PI / 8); rail.position.y = 2.1; g.add(rail);
  // arena lights over the cage
  const spot = new THREE.SpotLight(0xfff1d6, 90, 20, Math.PI / 5, 0.5, 1.5); spot.position.set(0, 9, 0); spot.target = floor; g.add(spot);
  for (let i = 0; i < 4; i++) { const a = i * Math.PI / 2 + Math.PI / 4; glow(g, Math.sin(a) * (R + 0.8), 3.2, Math.cos(a) * (R + 0.8), 2.4); }
  // simple stepped seating on three sides
  const seat = new THREE.MeshStandardMaterial({ color: 0x1a1a1a, roughness: 0.8 });
  for (let row = 0; row < 3; row++) {
    const ring = new THREE.Mesh(new THREE.CylinderGeometry(R + 3 + row * 1.2, R + 3 + row * 1.2, 0.4 + row * 0.4, 32, 1, true, Math.PI * 0.6, Math.PI * 0.8), seat);
    ring.position.y = 0.2 + row * 0.2; g.add(ring);
  }
  const banner = new THREE.Mesh(new THREE.PlaneGeometry(4, 1), new THREE.MeshBasicMaterial({ map: canvasTex(512, 128, (c, w, h) => {
    c.fillStyle = '#0b0b0b'; c.fillRect(0, 0, w, h); c.fillStyle = '#F5C242'; c.font = '700 54px "DM Sans", sans-serif'; c.textAlign = 'center'; c.textBaseline = 'middle'; c.fillText('FIGHT NIGHT', w / 2, h / 2);
  }), side: THREE.DoubleSide }));
  banner.position.set(0, 4.2, 0); g.add(banner);
  return { group: g, banner, update(t, reduced) { if (!reduced) banner.rotation.y = t * 0.5; } };
}

export function setupSky(scene, renderer, { low = false } = {}) {
  // Golden-hour look: filmic tone mapping, a warm dusk sky dome, soft reflections for gold and leather.
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.3;
  scene.fog = new THREE.Fog(0x1a120a, 50, 150);
  const sky = new THREE.Mesh(new THREE.SphereGeometry(180, 32, 16), new THREE.ShaderMaterial({
    side: THREE.BackSide, depthWrite: false, fog: false,
    uniforms: { top: { value: new THREE.Color(0x07080c) }, mid: { value: new THREE.Color(0x3a2610) }, low: { value: new THREE.Color(0xd99a3a) } },
    vertexShader: 'varying vec3 vP; void main(){ vP = normalize(position); gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.0); }',
    fragmentShader: 'uniform vec3 top; uniform vec3 mid; uniform vec3 low; varying vec3 vP; void main(){ float h = vP.y; vec3 c = h > 0.08 ? mix(mid, top, smoothstep(0.08, 0.6, h)) : mix(low, mid, smoothstep(-0.05, 0.08, h)); gl_FragColor = vec4(c, 1.0); }',
  }));
  scene.add(sky);
  scene.background = new THREE.Color(0x07080c);
  // Environment map for reflections, rendered once from a small warm "studio": no files to download.
  try {
    const pm = new THREE.PMREMGenerator(renderer);
    const env = new THREE.Scene();
    env.add(new THREE.Mesh(new THREE.SphereGeometry(10, 16, 8), new THREE.MeshBasicMaterial({ color: 0x2a1c10, side: THREE.BackSide })));
    for (const [x, y, z, c, s] of [[0, 8, 0, 0xfff1d6, 4], [-7, 3, 4, 0xffb54a, 2.5], [7, 2, -4, 0xffd27a, 2], [0, -2, 8, 0x6a4a20, 3]]) {
      const panel = new THREE.Mesh(new THREE.PlaneGeometry(s, s), new THREE.MeshBasicMaterial({ color: c, side: THREE.DoubleSide }));
      panel.position.set(x, y, z); panel.lookAt(0, 0, 0); env.add(panel);
    }
    scene.environment = pm.fromScene(env, 0.04).texture;
    scene.environmentIntensity = 0.7;
    pm.dispose();
  } catch { /* older GPUs: plain lighting still works */ }
  scene.add(new THREE.HemisphereLight(0xffe2b0, 0x1a1208, 0.9));
  const key = new THREE.DirectionalLight(0xffd9a0, 2.2);          // low golden sun
  key.position.set(-30, 22, 25);
  key.castShadow = !low;
  if (!low) {
    key.shadow.mapSize.set(2048, 2048);
    key.shadow.bias = -0.0005; key.shadow.normalBias = 0.02;
    Object.assign(key.shadow.camera, { left: -45, right: 45, top: 45, bottom: -45, near: 1, far: 140 });
  }
  scene.add(key);
  const rim = new THREE.DirectionalLight(0x9fb4ff, 0.6); rim.position.set(20, 15, -30); scene.add(rim);   // cool rim light
  const fill = new THREE.PointLight(GOLD, 60, 34, 2); fill.position.set(0, 7, 0); scene.add(fill);
  if (!low) {
    const stars = new THREE.BufferGeometry();
    const n = 500, pos = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) {
      const a = Math.random() * Math.PI * 2, e = Math.random() * 0.4 + 0.25, r = 170;
      pos[i * 3] = Math.cos(a) * Math.cos(e) * r; pos[i * 3 + 1] = Math.sin(e) * r; pos[i * 3 + 2] = Math.sin(a) * Math.cos(e) * r;
    }
    stars.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    scene.add(new THREE.Points(stars, new THREE.PointsMaterial({ color: 0xece7dc, size: 0.6, fog: false })));
  }
  renderer.shadowMap.enabled = !low;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
}

// Soft glow halos (a cheap stand-in for bloom) for lamps and gold.
let glowTex = null;
export function glow(parent, x, y, z, size = 2.2, color = 0xffc85a, opacity = 0.55) {
  if (!glowTex) {
    const c = document.createElement('canvas'); c.width = c.height = 64;
    const g = c.getContext('2d'), grad = g.createRadialGradient(32, 32, 0, 32, 32, 32);
    grad.addColorStop(0, 'rgba(255,255,255,1)'); grad.addColorStop(0.35, 'rgba(255,255,255,0.35)'); grad.addColorStop(1, 'rgba(255,255,255,0)');
    g.fillStyle = grad; g.fillRect(0, 0, 64, 64);
    glowTex = new THREE.CanvasTexture(c);
  }
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: glowTex, color, transparent: true, opacity, blending: THREE.AdditiveBlending, depthWrite: false }));
  s.position.set(x, y, z); s.scale.set(size, size, 1); parent.add(s);
  return s;
}

// ---------- Doge Arcade: game tables in front of the arcade ----------
function buildArcadeProps(g) {
  const props = new THREE.Group(); g.add(props);
  const gold = new THREE.MeshStandardMaterial({ color: 0xd4af37, metalness: 0.8, roughness: 0.3 });
  const dark = new THREE.MeshStandardMaterial({ color: 0x151515, roughness: 0.6 });
  const colliders = [];
  const board = (() => {
    const c = document.createElement('canvas'); c.width = c.height = 128; const x = c.getContext('2d');
    for (let i = 0; i < 8; i++) for (let j = 0; j < 8; j++) { x.fillStyle = (i + j) % 2 ? '#1b1b1b' : '#d4af37'; x.fillRect(i * 16, j * 16, 16, 16); }
    const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; return t;
  })();
  const felt = new THREE.MeshStandardMaterial({ color: 0x0f5132, roughness: 0.9 });
  // positions in front of the arcade door, toward the plaza
  const len = Math.hypot(ARCADE.x, ARCADE.z), dir = { x: -ARCADE.x / len, y: -ARCADE.z / len }, side = { x: -dir.y, y: dir.x };
  const at = (fwd, lat) => [ARCADE.x + dir.x * fwd + side.x * lat, ARCADE.z + dir.y * fwd + side.y * lat];
  for (const lat of [-5, 5]) {                                   // chess tables
    const [x, z] = at(10, lat);
    const t = new THREE.Mesh(new THREE.CylinderGeometry(0.12, 0.3, 0.8, 12), gold); t.position.set(x, 0.4, z); props.add(t);
    const top = new THREE.Mesh(new THREE.BoxGeometry(1.3, 0.08, 1.3), [dark, dark, new THREE.MeshStandardMaterial({ map: board }), dark, dark, dark]);
    top.position.set(x, 0.84, z); props.add(top);
    for (const s of [-1, 1]) { const st = new THREE.Mesh(new THREE.CylinderGeometry(0.28, 0.28, 0.5, 14), dark); st.position.set(x + side.x * s * 1.1, 0.25, z + side.y * s * 1.1); props.add(st); }
    colliders.push({ x, z, r: 1.2 });
  }
  {                                                              // poker table
    const [x, z] = at(15, 0);
    const top = new THREE.Mesh(new THREE.CylinderGeometry(2.1, 2.1, 0.12, 40), felt); top.position.set(x, 0.86, z); top.scale.z = 0.65; props.add(top);
    const rim = new THREE.Mesh(new THREE.TorusGeometry(2.1, 0.09, 8, 48), gold); rim.rotation.x = Math.PI / 2; rim.position.set(x, 0.92, z); rim.scale.y = 0.65; props.add(rim);
    const leg = new THREE.Mesh(new THREE.CylinderGeometry(0.3, 0.6, 0.8, 16), dark); leg.position.set(x, 0.4, z); props.add(leg);
    colliders.push({ x, z, r: 2.3 });
  }
  const screens = [];
  for (const lat of [-9, 9]) {                                   // Doge Blocks cabinets
    const [x, z] = at(5, lat);
    const cab = new THREE.Mesh(new THREE.BoxGeometry(1, 2, 0.8), dark); cab.position.set(x, 1, z); cab.rotation.y = Math.atan2(dir.x, dir.y); props.add(cab);
    const scr = new THREE.Mesh(new THREE.PlaneGeometry(0.75, 0.6), new THREE.MeshBasicMaterial({ color: 0xd4af37 }));
    scr.position.set(x + dir.x * 0.41, 1.4, z + dir.y * 0.41); scr.rotation.y = Math.atan2(dir.x, dir.y); props.add(scr); screens.push(scr);
    colliders.push({ x, z, r: 0.9 });
  }
  return { colliders, update(t, reduced) { if (!reduced) screens.forEach((s, i) => s.material.color.setHSL(0.12, 0.7, 0.35 + 0.15 * Math.sin(t * 3 + i))); } };
}
