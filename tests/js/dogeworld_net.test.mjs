import { test } from 'node:test';
import assert from 'node:assert/strict';
import { paidApi } from '../../store/static/dogeworld/net.js';

const err = (status, data) => Object.assign(new Error(data?.error || ''), { status, data });
const PAY = { token: 'tok', to: 'DFee', koinu: '100000000', op_return: 'DSF:tok', doge: '1' };

test('no fee: the call goes straight through', async () => {
  assert.deepEqual(await paidApi('/x', { a: 1 }, { call: async () => ({ ok: true }) }), { ok: true });
});

test('402 → pay in ÐWallet → retry with the fee token until it arrives', async () => {
  const calls = [], paid = [];
  let seen = 0;
  const call = async (path, body) => {
    calls.push(body);
    if (!body.fee_token) throw err(402, { pay: PAY });
    if (++seen < 3) throw err(409, { error: "The fee payment hasn't arrived yet. Approve it in ÐWallet, then try again." });
    return { ok: true, city: 'x' };
  };
  const r = await paidApi('/x', { name: 'Shibe' }, { call, pay: async (req) => paid.push(req), wait: async () => {} });
  assert.deepEqual(r, { ok: true, city: 'x' });
  assert.equal(paid.length, 1);
  assert.deepEqual({ ...paid[0], memo: undefined }, { kind: 'pay', to: 'DFee', koinu: '100000000', op_return: 'DSF:tok', memo: undefined });
  assert.equal(calls.at(-1).fee_token, 'tok');
  assert.equal(calls.at(-1).name, 'Shibe');
});

test('declining in the wallet, other errors, and no wallet stop it', async () => {
  const call = async (p, b) => { if (!b.fee_token) throw err(402, { pay: PAY }); throw err(409, { error: 'That fee was already used.' }); };
  await assert.rejects(paidApi('/x', {}, { call, pay: async () => { throw new Error('You declined in the wallet.'); } }), /declined/);
  await assert.rejects(paidApi('/x', {}, { call, pay: async () => {}, wait: async () => {} }), /already used/);
  await assert.rejects(paidApi('/x', {}, { call }), /ÐWallet/);
  await assert.rejects(paidApi('/x', {}, { call: async () => { throw err(400, { error: 'bad name' }); } }), /bad name/);
});

test('gives up after its tries', async () => {
  let n = 0;
  const call = async (p, b) => { if (!b.fee_token) throw err(402, { pay: PAY }); n++; throw err(409, { error: "hasn't arrived" }); };
  await assert.rejects(paidApi('/x', {}, { call, pay: async () => {}, wait: async () => {}, tries: 4 }));
  assert.equal(n, 5);
});
