// Runs the browser build of the engine (WebAssembly) on the same vectors and prints its answer.
// node world/tests/wasm_run.mjs <dworld.wasm> <genesis.json> <blocks.jsonl> [key]
import { readFileSync } from 'node:fs';

const [wasmPath, gPath, bPath, key = ''] = process.argv.slice(2);
const { instance } = await WebAssembly.instantiate(readFileSync(wasmPath), {});
const x = instance.exports;
const put = (s) => {
  const b = new TextEncoder().encode(s);
  const p = x.alloc(b.length || 1);
  new Uint8Array(x.memory.buffer, p, b.length).set(b);
  return [p, b.length];
};
const [g, gl] = put(readFileSync(gPath, 'utf8'));
const [b, bl] = put(readFileSync(bPath, 'utf8'));
const [k, kl] = put(key);
const code = x.run(g, gl, b, bl, k, kl);
const out = new TextDecoder().decode(new Uint8Array(x.memory.buffer, x.out_ptr(), x.out_len()));
console.log(out);
process.exit(code);
