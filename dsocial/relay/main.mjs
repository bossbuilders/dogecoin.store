// Runs a relay, or looks after one.  node dsocial/relay/main.mjs help
import { readFileSync, writeFileSync, existsSync, mkdirSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { homedir } from 'node:os';
import { parseArgs } from 'node:util';
import { Relay, makeKey } from './relay.mjs';
import { Peer } from './peer.mjs';
import { Store, isCid } from './store.mjs';

const HELP = `node dsocial/relay/main.mjs <command> [options]

  run       start the relay
              --url wss://relay.example/dsocial   its public address. Leave out for a home node, which only connects outward
              --port 5090                         on this computer only; put nginx or Caddy with a certificate in front
              --proxy                             believe the last X-Forwarded-For address (only behind your own proxy)
              --peer wss://other.example/dsocial  another relay to copy from, may be repeated
              --copy all|records|ds1…,ds1…        what to copy from them (default all)
              --dawg http://127.0.0.1:8090        ÐAWG on this computer, to follow identities to a new wallet. Without it this
                                                  relay can't tell apps who is in control, and doesn't serve those who moved
              --storage 20 --traffic 50           most GB to keep, and to send in a day
  key       show this relay's public key, which the operator's wallet approves
  status    what it holds
  reports   what people reported, for you to decide
  block X   refuse an identity (ds1…), an event or a file, and remove what is here. Only on this relay
  unblock X accept it again. What was removed stays removed

  --data DIR  where everything is kept (default ~/.dnode/relay)`;

process.umask(0o077);                            // only this user can read what the relay keeps
const say = (m) => console.log(m), stop = (m) => { console.error(m); process.exit(1); };
let args;
try {
  args = parseArgs({ allowPositionals: true, options: { url: { type: 'string', default: '' }, port: { type: 'string', default: '5090' }, proxy: { type: 'boolean', default: false },
    peer: { type: 'string', multiple: true, default: [] }, copy: { type: 'string', default: 'all' }, dawg: { type: 'string', default: '' }, data: { type: 'string', default: join(homedir(), '.dnode', 'relay') },
    storage: { type: 'string', default: '20' }, traffic: { type: 'string', default: '50' } } });
} catch (e) { stop(`${e.message}\n\n${HELP}`); }
const { values: o, positionals: [cmd, what] } = args, dir = resolve(o.data);

async function key() {
  const p = join(dir, 'relay.key');
  if (!existsSync(p)) { mkdirSync(dir, { recursive: true, mode: 0o700 }); writeFileSync(p, JSON.stringify(await makeKey()), { mode: 0o600, flag: 'wx' }); }
  if (statSync(p).mode & 0o077) stop(`${p} must be readable only by you (chmod 600).`);
  return JSON.parse(readFileSync(p, 'utf8'));
}
// Secure addresses only. ws:// is for another relay on this same computer, as in the tests.
const fine = (u) => { try { const x = new URL(u); return !x.username && !x.search && !x.hash && (x.protocol === 'wss:' || (x.protocol === 'ws:' && ['127.0.0.1', 'localhost'].includes(x.hostname))); } catch { return false; } };
const gb = (s, name) => { const n = Number(s); if (!(n > 0 && n <= 1e6)) stop(`--${name} is a number of GB.`); return n * 1e9; };
const open = () => { if (!existsSync(join(dir, 'relay.sqlite'))) stop(`No relay data in ${dir}.`); return new Store(dir); };

if (cmd === 'run') {
  if (o.url && !fine(o.url)) stop('--url must start with wss://');
  for (const p of o.peer) if (!fine(p)) stop(`--peer ${p} must start with wss://`);
  const copy = o.copy === 'all' || o.copy === 'records' ? o.copy : o.copy.split(',');
  if (Array.isArray(copy) && !copy.every((x) => /^ds1[0-9a-f]{40}$/.test(x))) stop('--copy takes all, records, or identity IDs separated by commas.');
  const port = Number(o.port); if (!(port > 0 && port < 65536)) stop('--port is a number.');
  if (o.dawg && !/^http:\/\/(127\.0\.0\.1|localhost):\d{1,5}$/.test(o.dawg)) stop('--dawg is on this computer, like http://127.0.0.1:8090');
  const log = (m) => say(`${new Date().toISOString().slice(0, 19)} ${m}`);
  const relay = new Relay({ dir, key: await key(), url: o.url, proxy: o.proxy, dawg: o.dawg, limits: { storage: gb(o.storage, 'storage'), traffic: gb(o.traffic, 'traffic') }, log });
  await relay.listen(port);
  const peers = [...new Set(o.peer)].filter((p) => p !== o.url).map((p) => new Peer(relay, p, { copy }).start());
  log(`relay on 127.0.0.1:${port}, ${o.url ? `public at ${o.url}` : 'home node, connects outward only'}, copying from ${peers.length}`);
  const hourly = setInterval(() => log(`${relay.conns.size} connected, ${peers.filter((p) => p.state === 'live').length} of ${peers.length} peers live, refused ${JSON.stringify(relay.refusals)}`), 3600000);
  let ending = false;
  for (const s of ['SIGINT', 'SIGTERM']) process.on(s, async () => {
    if (ending) return; ending = true; clearInterval(hourly);
    await Promise.all(peers.map((p) => p.stop())); await relay.stop(); process.exit(0);
  });
} else if (cmd === 'key') {
  const k = await key(); say(JSON.stringify({ dev: k.dev, msg: k.msg }, null, 2));
} else if (cmd === 'status') {
  const s = open(), n = (sql) => s.one(sql).n;
  say(JSON.stringify({ identities: n('SELECT count(DISTINCT id) n FROM records'), events: n('SELECT count(*) n FROM events'), waiting_messages: n('SELECT count(*) n FROM drops'),
    files: n('SELECT count(DISTINCT cid) n FROM files'), reports: n('SELECT count(*) n FROM reports'), blocked: n('SELECT count(*) n FROM blocked'), used_mb: Math.round(s.used() / 1e6) }, null, 2));
  s.close();
} else if (cmd === 'reports') {
  const s = open();
  // JSON, so nothing a reporter typed can act on the terminal
  for (const r of s.all('SELECT about, count(*) people, group_concat(DISTINCT reason) reasons, max(at) newest FROM reports GROUP BY about ORDER BY people DESC, newest DESC LIMIT 200')) {
    say(JSON.stringify({ ...r, newest: new Date(r.newest * 1000).toISOString(), notes: s.all("SELECT note FROM reports WHERE about=? AND note<>'' LIMIT 5", r.about).map((x) => x.note) }).replace(/[\u007f-\u009f\u200b-\u200f\u2028-\u202e\u2066-\u2069]/g, ''));
  }
  s.close();
} else if (cmd === 'block' || cmd === 'unblock') {
  if (!/^(ds1[0-9a-f]{40}|[0-9a-f]{64})$/.test(what || '') && !isCid(what)) stop('Give an identity (ds1…), an event ID or a file ID.');
  const s = open();
  if (cmd === 'unblock') s.run('DELETE FROM blocked WHERE what=?', what); else s.block(what, Math.floor(Date.now() / 1000));
  s.close(); say(cmd === 'block' ? 'Blocked on this relay. Other relays decide for themselves.' : 'Accepted again.');
} else { say(HELP); process.exit(cmd && cmd !== 'help' ? 1 : 0); }
