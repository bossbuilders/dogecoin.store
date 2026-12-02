// ÐTag ledger: turns a ÐTag address's on-chain history + its signed split policy
// into sales, shares, payouts and balances. Pure functions, no network, no keys.
//
// Model (no database, no custody):
//   * Every ÐTag has its own receiving address, controlled by the business.
//   * Any payment INTO that address from someone else is a sale (a "receipt").
//   * The split policy in force at the time of the sale decides who earned what.
//   * Any payment OUT of that address to a stakeholder is a payout to them.
//   * owed = earned (confirmed sales) − paid out.  Nothing else is trusted.
// Amounts are integers in koinu (1 DOGE = 100,000,000). BigInt throughout.

export const BPS_TOTAL = 10000;

/** Normalize a BlockCypher /addrs/{a}/full tx into a small, explorer-independent shape. */
export function normalizeTx(t) {
  const time = Date.parse(t.confirmed || t.received || 0) / 1000 | 0;
  return {
    txid: t.hash,
    time,
    confirmations: t.confirmations | 0,
    ins: (t.inputs || []).map((i) => ({ address: (i.addresses || [])[0] || null, value: BigInt(i.output_value || 0) })),
    outs: (t.outputs || []).map((o) => ({ address: (o.addresses || [])[0] || null, value: BigInt(o.value || 0), data: o.data_string || null })),
  };
}

/** The policy version in force at unix time t (latest version with effective_from ≤ t). */
export function policyAt(versions, t) {
  let best = null;
  for (const v of versions || []) {
    if (v.effective_from <= t && (!best || v.effective_from > best.effective_from || (v.effective_from === best.effective_from && v.version > best.version))) best = v;
  }
  return best;
}

/** Split an amount by basis points. Rounding remainder goes to the first allocation. */
export function splitAmount(value, allocations) {
  const v = BigInt(value);
  const shares = allocations.map((a) => (v * BigInt(a.bps)) / BigInt(BPS_TOTAL));
  const rem = v - shares.reduce((x, y) => x + y, 0n);
  if (shares.length) shares[0] += rem;
  return shares;
}

export function validateAllocations(allocations) {
  if (!Array.isArray(allocations) || !allocations.length) return "Add at least one stakeholder.";
  let total = 0;
  const seen = new Set();
  for (const a of allocations) {
    if (!Number.isInteger(a.bps) || a.bps <= 0 || a.bps > BPS_TOTAL) return "Each share must be more than 0% and at most 100%.";
    if (seen.has(a.address)) return "Each stakeholder address can appear only once.";
    seen.add(a.address);
    total += a.bps;
  }
  return total === BPS_TOTAL ? null : `Shares add up to ${total / 100}%. They must add up to exactly 100%.`;
}

/**
 * analyze(tag, txs, {minConf, now})
 *   tag: { address, versions: [{version, effective_from, allocations:[{name, role, address, bps}]}] }
 *   txs: normalized txs touching tag.address (any order, duplicates ignored)
 */
export function analyze(tag, txs, { minConf = 1, now = Math.floor(Date.now() / 1000) } = {}) {
  const addr = tag.address;
  const seen = new Set();
  const receipts = [], payouts = [], otherSpends = [];
  const people = new Map();
  const person = (a) => {
    if (!people.has(a.address)) people.set(a.address, { address: a.address, name: a.name, role: a.role, earned: 0n, pending: 0n, paid: 0n, keeps: a.address === addr });
    return people.get(a.address);
  };
  for (const v of tag.versions || []) for (const a of v.allocations) person(a);

  const sorted = [...txs].sort((a, b) => (a.time || now) - (b.time || now));
  for (const tx of sorted) {
    if (seen.has(tx.txid)) continue;
    seen.add(tx.txid);
    const fromTag = tx.ins.some((i) => i.address === addr);
    const confirmed = tx.confirmations >= minConf;
    const t = tx.time || now;
    if (!fromTag) {
      const value = tx.outs.filter((o) => o.address === addr).reduce((s, o) => s + o.value, 0n);
      if (value <= 0n) continue;
      const policy = policyAt(tag.versions, t);
      const shares = policy ? splitAmount(value, policy.allocations).map((k, i) => ({ ...policy.allocations[i], koinu: k })) : [];
      for (const s of shares) {
        const p = person(s);
        if (confirmed) p.earned += s.koinu; else p.pending += s.koinu;
      }
      receipts.push({ txid: tx.txid, time: t, value, confirmations: tx.confirmations, confirmed, version: policy ? policy.version : null, shares,
                      memo: tx.outs.find((o) => o.data)?.data || null });
    } else {
      for (const o of tx.outs) {
        if (!o.address || o.address === addr || o.value <= 0n) continue;
        if (people.has(o.address)) {
          const p = people.get(o.address);
          if (!p.keeps) {
            p.paid += o.value;
            payouts.push({ txid: tx.txid, time: t, to: o.address, name: p.name, value: o.value, confirmations: tx.confirmations });
            continue;
          }
        }
        otherSpends.push({ txid: tx.txid, time: t, to: o.address, value: o.value, confirmations: tx.confirmations });
      }
    }
  }
  const stakeholders = [...people.values()].map((p) => ({
    ...p,
    owed: p.keeps ? 0n : (p.earned > p.paid ? p.earned - p.paid : 0n),
    prepaid: !p.keeps && p.paid > p.earned ? p.paid - p.earned : 0n,
  }));
  const received = receipts.filter((r) => r.confirmed).reduce((s, r) => s + r.value, 0n);
  const pendingReceived = receipts.filter((r) => !r.confirmed).reduce((s, r) => s + r.value, 0n);
  const unallocated = receipts.filter((r) => r.version === null).reduce((s, r) => s + r.value, 0n);
  return { receipts: receipts.reverse(), payouts: payouts.reverse(), otherSpends: otherSpends.reverse(), stakeholders,
           totals: { received, pendingReceived, unallocated, sales: receipts.length } };
}
