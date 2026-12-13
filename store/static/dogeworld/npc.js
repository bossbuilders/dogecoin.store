// DogeAI, the Doge Executive, walking Genesis Plaza.
// Its route is a pure function of server time, so every player sees it in the same place without
// extra network traffic. When you walk up to it, it stops and turns to you (on your screen only).
import { Avatar } from './avatar.js';

export const EXEC_LOOK = {
  character: { key: 'npc-exec', spec: { fur: '#d9973f', belly: '#f6ead2' } },
  top: { key: 'npc-exec-suit', spec: { model: 'suit', color: '#141414', tie: '#f5c242', pin: true, pocket: '#f5c242' } },
  prop: { key: 'npc-briefcase', spec: { model: 'briefcase' } },
  watch: { key: 'npc-watch', spec: { model: 'watch' } },
};

// Waypoints: a loop past each storefront, pausing to "inspect" it.
const ROUTE = [[0, -22], [-20, -10], [-24, 6], [-14, 20], [0, 12], [14, 20], [24, 6], [20, -10]];
const WALK_MS = 9000, PAUSE_MS = 6000, SEG = WALK_MS + PAUSE_MS;

export function patrol(tMs) {
  const n = ROUTE.length, i = Math.floor(tMs / SEG) % n, into = tMs % SEG;
  const [ax, az] = ROUTE[i], [bx, bz] = ROUTE[(i + 1) % n];
  if (into < WALK_MS) {
    const k = into / WALK_MS, e = k * k * (3 - 2 * k);     // ease in/out
    return { x: ax + (bx - ax) * e, z: az + (bz - az) * e, ry: Math.atan2(bx - ax, bz - az), anim: 'walk' };
  }
  return { x: bx, z: bz, ry: Math.atan2(-bx, -bz) + Math.PI, anim: 'idle' };   // pause facing outward, toward a shop
}

export class DogeAINPC {
  constructor(scene, { serverOffsetMs = 0 } = {}) {
    this.avatar = new Avatar({ name: 'DogeAI · Doge Executive', look: EXEC_LOOK, build: 'executive', labelColor: 'gold' });
    this.offset = serverOffsetMs;
    this.engaged = false; this.greeted = false; this.summonUntil = 0; this.summonTarget = null;
    const p = patrol(this.now());
    this.avatar.root.position.set(p.x, 0, p.z);
    scene.add(this.avatar.root);
  }

  now() { return Date.now() + this.offset; }

  get position() { return this.avatar.root.position; }

  fightAt(x, z, ry) {                                 // the Fight Club places DogeAI while sparring
    if (x === null || x === undefined) { this.override = null; this.avatar.setFighting(false); return; }
    this.override = { x, z, ry: ry ?? this.avatar.root.rotation.y }; this.avatar.setFighting(true);
  }

  summon(target, ms = 120000) { this.summonTarget = target; this.summonUntil = performance.now() + ms; }

  update(dt, player, reducedMotion) {
    const a = this.avatar, pos = a.root.position;
    if (this.override) {
      pos.x += (this.override.x - pos.x) * Math.min(1, dt * 10); pos.z += (this.override.z - pos.z) * Math.min(1, dt * 10);
      turnTo(a.root, this.override.ry, dt * 10); a.anim = 'idle'; a.update(dt, reducedMotion); this.engaged = false; return;
    }
    const dPlayer = Math.hypot(player.x - pos.x, player.z - pos.z);
    const summoned = this.summonTarget && performance.now() < this.summonUntil;
    this.engaged = dPlayer < 4.5;
    if (this.engaged) {
      turnTo(a.root, Math.atan2(player.x - pos.x, player.z - pos.z), dt * 6);
      a.anim = 'idle';
      if (!this.greeted) { a.playEmote('emote-wave', 1800); this.greeted = true; }
    } else if (summoned) {
      const t = this.summonTarget, d = Math.hypot(t.x - pos.x, t.z - pos.z);
      if (d > 2.2) {
        const s = Math.min(d - 2.2, 4.2 * dt);
        pos.x += (t.x - pos.x) / d * s; pos.z += (t.z - pos.z) / d * s;
        turnTo(a.root, Math.atan2(t.x - pos.x, t.z - pos.z), dt * 8); a.anim = 'walk';
      } else a.anim = 'idle';
    } else {
      const p = patrol(this.now());
      const d = Math.hypot(p.x - pos.x, p.z - pos.z);
      if (d > 6) {                                    // walk back to the route instead of teleporting
        const s = 3.2 * dt; pos.x += (p.x - pos.x) / d * s; pos.z += (p.z - pos.z) / d * s;
        turnTo(a.root, Math.atan2(p.x - pos.x, p.z - pos.z), dt * 8); a.anim = 'walk';
      } else {
        pos.x += (p.x - pos.x) * Math.min(1, dt * 4); pos.z += (p.z - pos.z) * Math.min(1, dt * 4);
        turnTo(a.root, p.ry, dt * 5); a.anim = p.anim;
      }
      if (dPlayer > 9) this.greeted = false;
    }
    a.update(dt, reducedMotion);
  }

  where(zone) {
    const p = this.position;
    let best = null, bd = 1e9;
    for (const s of zone.spots) { const d = Math.hypot(s.pos.x - p.x, s.pos.z - p.z); if (d < bd) { bd = d; best = s; } }
    return best ? best.label.replace(/^(Enter|Shop|Open|Meet)\s+/i, '').replace(/^the\s+/i, 'the ') : 'the plaza';
  }
}

function turnTo(obj, a, k) {
  let d = a - obj.rotation.y; while (d > Math.PI) d -= Math.PI * 2; while (d < -Math.PI) d += Math.PI * 2;
  obj.rotation.y += d * Math.min(1, k);
}
