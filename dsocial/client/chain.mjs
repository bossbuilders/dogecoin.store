// Who controls an identity, from the recovery records on Dogecoin. Nobody here reads the chain: relays do, and are compared.
import { canon } from '../rules/rules.mjs';

export const AGREE = 2;                          // what fewer relays than this say about the chain isn't believed

/** entries: [{height, place, rec}] about one identity, in chain order. Null when nothing there counts: then the first wallet is in control. */
export async function controlOf(rules, id, entries, at) {
  for (const by of new Set(entries.map((e) => e.rec?.by))) {
    if (typeof by !== 'string' || await rules.identity(by).catch(() => null) !== id) continue;
    const counted = [], c = await rules.control(by, entries, at, (e) => counted.push(e));
    return counted.length ? { ...c, first: by, counted } : null;
  }
  return null;
}

/** answers: [{at, entries}] from different relays. Only what at least two say in the same words and the same place is left, or null. */
export function agreed(answers) {
  const fine = answers.filter((a) => Number.isSafeInteger(a?.at) && Array.isArray(a.entries));
  if (fine.length < AGREE) return null;
  const said = new Map();
  for (const a of fine) {
    for (const [k, e] of new Map(a.entries.slice(0, 2000).filter((e) => Number.isSafeInteger(e?.height) && Number.isSafeInteger(e.place) && e.rec).map((e) => [canon([e.height, e.place, e.rec]), e]))) {
      const s = said.get(k) || { e, n: 0 }; s.n++; said.set(k, s);
    }
  }
  return { at: fine.map((a) => a.at).sort((x, y) => y - x)[AGREE - 1],
    entries: [...said.values()].filter((s) => s.n >= AGREE).map((s) => s.e).sort((x, y) => x.height - y.height || x.place - y.place) };
}
