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
  ];
  // Colliders: circles around the monument and each building (doors stay reachable).
  const colliders = [{ x: 0, z: 0, r: 8 }];
  for (const s of spots) colliders.push({ x: s.center.x, z: s.center.z, r: 4.6 });
  return {
    group: g, spawn: new THREE.Vector3(0, 0, 18), radius: 88, spots, colliders,
    update(t, reduced) {
      if (!reduced) { mon.D.rotation.y = t * 0.4; mon.halo.rotation.z = t * 0.2; }
      for (const s of spots) s.pad.material.opacity = 0.55 + Math.sin(t * 2.5) * (reduced ? 0 : 0.25);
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

export const ZONES = {
  'genesis-plaza': (scene, o) => buildGenesisPlaza(scene, o),
  'business-district': (scene) => buildSimpleZone(scene, 'Business District'),
  marketplace: (scene) => buildSimpleZone(scene, 'Marketplace'),
};

export function setupSky(scene, renderer, { low = false } = {}) {
  // Golden-hour look: filmic tone mapping, a warm dusk sky dome, soft reflections for gold and leather.
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.15;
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
