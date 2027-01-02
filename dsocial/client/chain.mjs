// Who controls an identity, from the recovery records on Dogecoin. Nobody here reads the chain: relays do, and are compared.
import { canon } from '../rules/rules.mjs';

export const AGREE = 2;                          // what fewer relays than this say about the chain isn't believed
export const FIRST_RECORD = 6_580_000;           // the block records count from (dsocial/spec/DSOCIAL-1.md, section 4)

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

/**
 * Where a recovery starts: right after the last one, or at the very beginning. Nothing a thief wrote since can spoil that, and
 * every device since then is asked about again. wallets: who was in control from there on.
 */
export async function startOf(rules, counted, first) {
  let prev = null, seq = 0, wallets = [first];
  for (const { rec } of counted) {
    if (rec.action === 'social.id.recover') { prev = (await rules.checkValue(rec)).id; seq = rec.seq; wallets = [rec.to]; }
    else if (rec.action === 'social.id.rotate') wallets.push(rec.to);
  }
  return { prev, seq: seq + 1, wallets: [...new Set(wallets)] };
}

/**
 * The code a helper hears from the owner and types in, for one exact request (a recovery without its signatures). Twelve digits,
 * and slow to work out on purpose: a short or quick one could be matched by trying changed requests until one fits.
 */
export async function spoken(rules, { sigs, ...request }) {
  const { subtle } = globalThis.crypto, enc = new TextEncoder(), k = await subtle.importKey('raw', enc.encode(rules.recordText(request)), 'PBKDF2', false, ['deriveBits']);
  const b = new Uint8Array(await subtle.deriveBits({ name: 'PBKDF2', hash: 'SHA-256', salt: enc.encode('DSOCIAL-HELP:v1'), iterations: 600_000 }, k, 64));
  return String(b.reduce((n, x) => n << 8n | BigInt(x), 0n) % 10n ** 12n).padStart(12, '0');
}
