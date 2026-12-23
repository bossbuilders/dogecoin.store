// Ðnode hub: tokens, long-polls, relaying the store's questions, and what it refuses.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import { createHub, checkToken } from '../../deploy/network/hub.mjs';

const SECRET = 'hub-test-secret';
const b64u = (b) => b.toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const token = (pid, exp = Math.floor(Date.now() / 1000) + 3600) => `${pid}.${exp}.${b64u(crypto.createHmac('sha256', SECRET).update(`${pid}.${exp}`).digest())}`;
const PATH = '/output/' + 'ab'.repeat(32) + ':0';

async function start() {
  const hub = createHub({ secret: SECRET, pollMs: 2000, syncMs: 0 });
  await new Promise((r) => hub.server.listen(0, '127.0.0.1', r));
  const base = `http://127.0.0.1:${hub.server.address().port}`;
  return { hub, base, stop: () => new Promise((r) => { hub.server.closeAllConnections?.(); hub.server.close(r); }) };
}
const post = (url, body, headers = {}) => fetch(url, { method: 'POST', body: typeof body === 'string' ? body : JSON.stringify(body), headers: { 'Content-Type': 'application/json', ...headers } });

test('tokens are checked like the store makes them', () => {
  assert.equal(checkToken(token('n1'), SECRET), 'n1');
  assert.equal(checkToken(token('n1', 10), SECRET), null);
  assert.equal(checkToken(token('n1').slice(0, -2) + 'aa', SECRET), null);
});

test('a question reaches a polling node and its answer comes back', async () => {
  const { base, stop } = await start();
  try {
    const auth = { Authorization: 'Bearer ' + token('nodeA') };
    // node A starts polling
    const poll = post(base + '/network/hub/poll', { height: 5, indexer: true }, auth).then((r) => r.json());
    await new Promise((r) => setTimeout(r, 50));
    const body = JSON.stringify({ nodes: ['nodeA', 'nodeB'], path: PATH, timeout_ms: 1500 });
    const sig = crypto.createHmac('sha256', SECRET).update(body).digest('hex');
    const ask = post(base + '/internal/ask', body, { 'X-Hub-Signature': sig }).then((r) => r.json());
    const job = (await poll).jobs[0];
    assert.equal(job.path, PATH);
    await post(base + '/network/hub/reply', { id: job.id, status: 200, ctype: 'application/json', body: Buffer.from('{"inscriptions":[]}').toString('base64') }, auth);
    const out = await ask;
    assert.deepEqual(Object.keys(out.replies), ['nodeA']);          // B isn't connected: not waited for
    assert.equal(Buffer.from(out.replies.nodeA.body, 'base64').toString(), '{"inscriptions":[]}');
  } finally { await stop(); }
});

test('the hub passes heights on only when they are real numbers', async () => {
  const { hub, base, stop } = await start();
  try {
    const say = async (pid, b) => { post(base + '/network/hub/poll', b, { Authorization: 'Bearer ' + token(pid) }).catch(() => {}); await new Promise((r) => setTimeout(r, 50)); return hub.agents.get(pid).info; };
    assert.deepEqual(await say('nA', { height: 10, indexer: true, index_height: 9, version: '1.1.0' }), { height: 10, index_height: 9, indexer: true, version: '1.1.0' });
    assert.deepEqual(await say('nB', { height: -1, index_height: '9' }), { height: null, index_height: null, indexer: false, version: '' });
    assert.equal((await say('nC', { height: 1e30 })).height, null);
  } finally { await stop(); }
});

test('the hub refuses strangers, bad signatures and paths outside the list', async () => {
  const { hub, base, stop } = await start();
  try {
    assert.equal((await post(base + '/network/hub/poll', {}, { Authorization: 'Bearer nope' })).status, 401);
    const body = JSON.stringify({ nodes: ['x'], path: PATH });
    assert.equal((await post(base + '/internal/ask', body, { 'X-Hub-Signature': 'bad' })).status, 403);
    const bad = JSON.stringify({ nodes: ['x'], path: '/../../etc/passwd' });
    assert.equal((await post(base + '/internal/ask', bad, { 'X-Hub-Signature': crypto.createHmac('sha256', SECRET).update(bad).digest('hex') })).status, 400);
    hub.setRemoved(['nodeA']);
    assert.equal((await post(base + '/network/hub/poll', {}, { Authorization: 'Bearer ' + token('nodeA') })).status, 403);   // removed node
  } finally { await stop(); }
});
