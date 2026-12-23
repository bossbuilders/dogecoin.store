// Ðnode hub: tokens, long-polls, relaying the store's questions, and what it refuses.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import { createHub, checkToken, signedMessage } from '../../deploy/network/hub.mjs';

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
    assert.deepEqual(await say('nA', { height: 10, indexer: true, index_height: 9, version: '1.1.0' }), { height: 10, index_height: 9, indexer: true, software: '', paused: false, version: '1.1.0' });
    assert.deepEqual(await say('nB', { height: -1, index_height: '9' }), { height: null, index_height: null, indexer: false, software: '', paused: false, version: '' });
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

test('nodes with their own key must sign every message', async () => {
  const { hub, base, stop } = await start();
  try {
    const k = crypto.generateKeyPairSync('ed25519'), other = crypto.generateKeyPairSync('ed25519');
    const AUD = 'https://dogecoin.store/network/hub', P = '/network/hub/reply';
    hub.setKeys({ nK: k.publicKey.export({ format: 'der', type: 'spki' }).subarray(12).toString('hex') }, AUD);
    const now = Math.floor(Date.now() / 1000);
    const go = (o = {}) => {
      const v = { key: k.privateKey, aud: AUD, node: 'nK', path: P, ts: String(now + 1), nonce: crypto.randomBytes(16).toString('hex'), body: '{"id":"x"}', ...o };
      const sig = crypto.sign(null, signedMessage(v.aud, v.node, v.path, v.ts, v.nonce, Buffer.from(v.body)), v.key).toString('base64');
      return post(base + (v.sendTo || P), v.sendBody || v.body, { 'X-Dnode-Node': v.node, 'X-Dnode-Ts': v.ts, 'X-Dnode-Nonce': v.nonce, 'X-Dnode-Sig': sig });
    };
    assert.equal((await go()).status, 200);
    const nonce = 'ab'.repeat(16);
    assert.equal((await go({ nonce })).status, 200);
    assert.equal((await go({ nonce })).status, 401);                                 // replayed
    assert.equal((await go({ key: other.privateKey })).status, 401);                 // someone else's key
    assert.equal((await go({ sendBody: '{"id":"y"}' })).status, 401);                // body changed
    assert.equal((await go({ aud: 'https://other.example/network/hub' })).status, 401); // meant for another hub
    assert.equal((await go({ path: '/network/hub/poll' })).status, 401);             // meant for another path
    const late = await go({ ts: String(now - 300) });
    assert.equal(late.status, 401);
    assert.ok(Math.abs((await late.json()).time - now) < 10);                        // tells the node the right time
    assert.equal((await go({ ts: String(now - 60) })).status, 401);                  // from before this hub started
    assert.equal((await go({ ts: String(now + 300) })).status, 401);
    assert.equal((await go({ node: 'nZ' })).status, 401);
    assert.equal((await post(base + P, {}, { Authorization: 'Bearer ' + token('nK') })).status, 401);  // no falling back to a token
    const huge = '{"id":"' + 'x'.repeat(100_000) + '"}';
    assert.equal((await go({ body: huge })).status, 200);
    await assert.rejects(go({ body: huge, node: 'nZ' }).then((r) => { if (r.status !== 200) throw new Error('refused'); }));   // strangers can't send big messages
    hub.setRemoved(['nK']);
    assert.equal((await go()).status, 403);
  } finally { await stop(); }
});

test('a backup hub answers the store from another server, but only fresh signed questions', async () => {
  const hub = createHub({ secret: SECRET, pollMs: 2000, syncMs: 0, remote: true, hubId: 'hub2' });
  await new Promise((r) => hub.server.listen(0, '127.0.0.1', r));
  const base = `http://127.0.0.1:${hub.server.address().port}`;
  const ask = (o) => { const b = JSON.stringify(o); return post(base + '/network/hub/internal/ask', b, { 'X-Hub-Signature': crypto.createHmac('sha256', SECRET).update(b).digest('hex') }); };
  try {
    const ts = Math.floor(Date.now() / 1000);
    assert.equal((await ask({ nodes: [], path: PATH, ts })).status, 200);
    assert.equal((await ask({ nodes: [], path: PATH, ts: ts - 600 })).status, 403);
    assert.equal((await ask({ nodes: [], path: PATH })).status, 403);
  } finally { hub.server.closeAllConnections?.(); hub.server.close(); }
});
