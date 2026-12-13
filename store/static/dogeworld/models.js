// Real 3D characters (GLB) for DogeWorld, when they exist.
//
// Drop a model in store/static/dogeworld/models/ and describe it in models/manifest.json:
// {
//   "characters": {
//     "npc-exec": {                                   // character key: npc-exec, shiba-classic, shiba-gold, ...
//       "url": "/static/dogeworld/models/doge-executive.glb",
//       "scale": 1.0,                                 // so the model stands ~2.6 m tall like the sculpted Shiba
//       "bones": { "head": "mixamorigHead", "hand_L": "mixamorigLeftHand", "hand_R": "mixamorigRightHand" },
//       "clips": {                                    // our names -> clip name inside the GLB, or a separate GLB
//         "idle": "Idle", "walk": "Walking", "run": { "url": "/static/dogeworld/models/run.glb" },
//         "wave": "Waving", "highfive": "High Five", "dance": "Dance", "sit": "Sitting", "cheer": "Cheering"
//       },
//       "has_briefcase": true, "has_watch": true,      // the model already includes them
//       "hat_offset": 0.12                            // lift wardrobe hats above the head bone
//     }
//   }
// }
// No manifest, or a model that fails to load, simply keeps the sculpted Shiba.
import * as THREE from './vendor/three.module.min.js';
import { ModelLibrary } from './avatar.js';

const templates = new Map();

export async function loadModels({ timeoutMs = 8000, manifestUrl = '/static/dogeworld/models/manifest.json' } = {}) {
  let manifest;
  try {
    const r = await fetch(manifestUrl, { cache: 'no-cache' });
    if (!r.ok) return 0;
    manifest = await r.json();
  } catch { return 0; }
  const chars = manifest?.characters || {};
  if (!Object.keys(chars).length) return 0;
  let GLTFLoader, SkeletonUtils;
  try {
    ({ GLTFLoader } = await import('./vendor/GLTFLoader.js'));
    SkeletonUtils = await import('./vendor/SkeletonUtils.js');
  } catch (e) { console.warn('DogeWorld: 3D model loader not installed (run scripts/vendor_three.sh)', e); return 0; }
  const loader = new GLTFLoader();
  const load = (url) => new Promise((res, rej) => loader.load(url, res, undefined, rej));

  const work = Object.entries(chars).map(async ([key, def]) => {
    try {
      if (typeof def.url !== 'string' || !def.url.startsWith('/static/dogeworld/models/')) throw new Error('model must live in /static/dogeworld/models/');
      const gltf = await load(def.url);
      const clips = {};
      for (const [name, ref] of Object.entries(def.clips || {})) {
        if (typeof ref === 'string') clips[name] = THREE.AnimationClip.findByName(gltf.animations, ref);
        else if (ref?.url?.startsWith('/static/dogeworld/models/')) clips[name] = (await load(ref.url)).animations[0];
      }
      if (!clips.idle && gltf.animations[0]) clips.idle = gltf.animations[0];
      gltf.scene.traverse((o) => { if (o.isMesh) { o.castShadow = true; o.userData.sharedGeometry = true; } });
      templates.set(key, { def, scene: gltf.scene, clips, SkeletonUtils });
    } catch (e) { console.warn(`DogeWorld: model for ${key} not used`, e); }
  });
  await Promise.race([Promise.all(work), new Promise((r) => setTimeout(r, timeoutMs))]);
  return templates.size;
}

ModelLibrary.get = (key) => {
  const t = key && templates.get(key);
  if (!t) return null;
  return {
    instantiate() {
      const object = t.SkeletonUtils.clone(t.scene);     // skinned meshes need a real skeleton copy per player
      const mixer = new THREE.AnimationMixer(object);
      const actions = {};
      for (const [name, clip] of Object.entries(t.clips)) if (clip) actions[name] = mixer.clipAction(clip);
      for (const n of ['wave', 'highfive', 'cheer']) if (actions[n]) { actions[n].setLoop(THREE.LoopOnce); actions[n].clampWhenFinished = true; }
      const bones = {};
      for (const [slot, name] of Object.entries(t.def.bones || {})) bones[slot] = object.getObjectByName(name) || null;
      return { object, mixer, actions, bones, def: t.def };
    },
  };
};
