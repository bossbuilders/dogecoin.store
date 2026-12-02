// Read-only blockchain access for ÐTag pages (public BlockCypher API, CORS-enabled).
// Never sends keys or signs anything. Results are cached briefly per page load.
import { normalizeTx } from "./ledger.js";

const BASE = "https://api.blockcypher.com/v1/doge/main";
const cache = new Map();

export class ChainError extends Error {}

async function getJson(url) {
  let r;
  try { r = await fetch(url, { cache: "no-store" }); }
  catch (_) { throw new ChainError("The blockchain lookup service can't be reached right now."); }
  if (r.status === 429) throw new ChainError("The blockchain lookup service is busy. Wait a minute and try again.");
  if (!r.ok) throw new ChainError(`The blockchain lookup service answered ${r.status}.`);
  return r.json();
}

/** Full history for an address, newest first, up to maxPages × 50 transactions. */
export async function addressHistory(address, { maxPages = 6 } = {}) {
  if (cache.has(address)) return cache.get(address);
  const txs = [];
  let before = null, more = true, pages = 0, truncated = false;
  while (more && pages < maxPages) {
    const url = `${BASE}/addrs/${encodeURIComponent(address)}/full?limit=50&txlimit=200` + (before ? `&before=${before}` : "");
    const d = await getJson(url);
    const batch = d.txs || [];
    txs.push(...batch.map(normalizeTx));
    more = !!d.hasMore && batch.length > 0;
    const heights = batch.map((t) => t.block_height).filter((h) => h > 0);
    before = heights.length ? Math.min(...heights) : null;
    if (more && !before) break;
    pages++;
  }
  truncated = more;
  const result = { txs, truncated };
  cache.set(address, result);
  return result;
}

export const txUrl = (txid) => `https://blockchair.com/dogecoin/transaction/${txid}`;
export const addrUrl = (a) => `https://blockchair.com/dogecoin/address/${a}`;
