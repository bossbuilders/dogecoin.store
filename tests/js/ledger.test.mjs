// Run: node --test tests/js/
import test from "node:test";
import assert from "node:assert/strict";
import { analyze, normalizeTx, policyAt, splitAmount, validateAllocations } from "../../assets/ledger.js";

const TAG = "DTagAddressxxxxxxxxxxxxxxxxxxxxxx", A = "DArtistxxx", P = "DPrinterxx", R = "DReferrerx", BUYER = "DBuyerxxxx", OTHER = "DSupplierx";
const K = (doge) => BigInt(Math.round(doge * 1e8));
const tag = {
  address: TAG,
  versions: [
    { version: 1, effective_from: 1000, allocations: [
      { name: "Business", role: "owner", address: TAG, bps: 6000 },
      { name: "Artist", role: "creator", address: A, bps: 3000 },
      { name: "Printer", role: "supplier", address: P, bps: 1000 }] },
    { version: 2, effective_from: 5000, allocations: [
      { name: "Business", role: "owner", address: TAG, bps: 5000 },
      { name: "Artist", role: "creator", address: A, bps: 3000 },
      { name: "Referrer", role: "referral", address: R, bps: 2000 }] },
  ],
};
const tx = (txid, time, conf, ins, outs) => ({ txid, time, confirmations: conf,
  ins: ins.map(([address, v]) => ({ address, value: K(v) })), outs: outs.map(([address, v, data]) => ({ address, value: K(v), data: data || null })) });

test("splits use integer math and give the rounding remainder to the first stakeholder", () => {
  const s = splitAmount(101n, [{ bps: 3333 }, { bps: 3333 }, { bps: 3334 }]);
  assert.deepEqual(s, [35n, 33n, 33n]);
  assert.equal(s.reduce((a, b) => a + b, 0n), 101n);
});

test("allocations must be positive, unique and total exactly 100%", () => {
  assert.equal(validateAllocations([{ address: "a", bps: 5000 }, { address: "b", bps: 5000 }]), null);
  assert.match(validateAllocations([{ address: "a", bps: 5000 }, { address: "b", bps: 4000 }]), /90%/);
  assert.match(validateAllocations([{ address: "a", bps: 5000 }, { address: "a", bps: 5000 }]), /once/);
  assert.match(validateAllocations([{ address: "a", bps: 0 }, { address: "b", bps: 10000 }]), /more than 0/);
});

test("the policy in force at the time of each sale is used", () => {
  assert.equal(policyAt(tag.versions, 999), null);
  assert.equal(policyAt(tag.versions, 1000).version, 1);
  assert.equal(policyAt(tag.versions, 4999).version, 1);
  assert.equal(policyAt(tag.versions, 5000).version, 2);
});

test("sales, shares, payouts and owed balances come only from the chain", () => {
  const txs = [
    tx("sale1", 2000, 10, [[BUYER, 105]], [[TAG, 100], [BUYER, 4.9]]),            // v1: 60/30/10
    tx("sale2", 6000, 10, [[BUYER, 200]], [[TAG, 200, "BUY|H:abc"]]),            // v2: 50/30/20
    tx("pay1", 7000, 3, [[TAG, 300]], [[A, 50], [P, 10], [TAG, 239]]),            // payouts + change
    tx("spend", 7100, 3, [[TAG, 239]], [[OTHER, 20], [TAG, 218.9]]),              // business spending, not a payout
    tx("sale3", 8000, 0, [[BUYER, 10]], [[TAG, 10]]),                             // unconfirmed
    tx("old", 500, 10, [[BUYER, 5]], [[TAG, 5]]),                                 // before any policy
  ];
  const r = analyze(tag, txs, { minConf: 1 });
  const by = Object.fromEntries(r.stakeholders.map((s) => [s.name, s]));
  assert.equal(r.totals.sales, 4);
  assert.equal(r.totals.received, K(305));
  assert.equal(r.totals.pendingReceived, K(10));
  assert.equal(r.totals.unallocated, K(5));
  assert.equal(by.Artist.earned, K(30 + 60));          // 30% of 100 + 30% of 200
  assert.equal(by.Artist.paid, K(50));
  assert.equal(by.Artist.owed, K(40));
  assert.equal(by.Artist.pending, K(3));               // 30% of unconfirmed 10
  assert.equal(by.Printer.earned, K(10));
  assert.equal(by.Printer.owed, 0n);
  assert.equal(by.Referrer.earned, K(40));
  assert.equal(by.Referrer.owed, K(40));
  assert.equal(by.Business.keeps, true);
  assert.equal(by.Business.owed, 0n);
  assert.equal(r.payouts.length, 2);
  assert.equal(r.otherSpends.length, 1);
  assert.equal(r.receipts.find((x) => x.txid === "sale2").memo, "BUY|H:abc");
});

test("change back to the tag address is never counted as a sale", () => {
  const r = analyze(tag, [tx("self", 2000, 5, [[TAG, 50]], [[TAG, 49]])]);
  assert.equal(r.totals.sales, 0);
});

test("overpaying a stakeholder shows as prepaid, never negative", () => {
  const r = analyze(tag, [tx("s", 2000, 5, [[BUYER, 10]], [[TAG, 10]]), tx("p", 2100, 5, [[TAG, 10]], [[P, 5]])]);
  const p = r.stakeholders.find((s) => s.name === "Printer");
  assert.equal(p.owed, 0n);
  assert.equal(p.prepaid, K(4));
});

test("BlockCypher full-tx shape is normalized", () => {
  const n = normalizeTx({ hash: "h", confirmed: "2026-12-02T10:00:00Z", confirmations: 7,
    inputs: [{ addresses: [BUYER], output_value: 150000000 }], outputs: [{ addresses: [TAG], value: 100000000 }, { addresses: null, value: 0, script_type: "null-data", data_string: "BUY|H:x" }] });
  assert.equal(n.time, Date.parse("2026-12-02T10:00:00Z") / 1000);
  assert.equal(n.outs[0].value, 100000000n);
  assert.equal(n.outs[1].data, "BUY|H:x");
});
