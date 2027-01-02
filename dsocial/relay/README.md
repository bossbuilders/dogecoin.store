# ÐSocial relay

Takes in signed posts and encrypted messages, checks them, keeps them, and hands them on. Any operator can run one. Apps
use several at once, so no single relay is needed.

**State:** works in tests, with three relays on one computer. Not yet run on separate servers or under real load. Nothing uses
it until an operator turns it on. Node.js 22.13 or newer, no packages to install. Node's built-in SQLite is a release candidate:
check its status again before opening the network.

| File | What it does |
| --- | --- |
| `main.mjs` | the program: `run`, `key`, `status`, `reports`, `block`, `unblock` |
| `relay.mjs` | connections, questions and answers, files, limits |
| `intake.mjs` | every check an item passes before it is kept |
| `chain.mjs` | reading from ÐAWG who controls an identity |
| `peer.mjs` | copying from other relays |
| `store.mjs` | SQLite, and files named by their hash |
| `ws.mjs` | WebSocket, from DogeWorld's live server |
| `testing/` | made-up people for the tests |

## Two kinds

- **Public relay:** has a domain, a certificate and `--url`. People's apps connect to it.
- **Home node:** no `--url` and nothing open. It connects outward, copies what its owner chooses, and gives public relays back
  anything they lost.

```
node dsocial/relay/main.mjs run --url wss://relay.example/dsocial --proxy --dawg http://127.0.0.1:8090 --peer wss://other.example/dsocial
node dsocial/relay/main.mjs run --peer wss://relay.example/dsocial          # a home node
```
Or let the node agent run it: `docs/DNODE_SERVICES.md`.

It listens on 127.0.0.1 only. For a public relay, nginx in front needs:
```
location /dsocial { proxy_pass http://127.0.0.1:5090; proxy_http_version 1.1; proxy_set_header Upgrade $http_upgrade; proxy_set_header Connection upgrade;
                    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for; proxy_read_timeout 120s; }
location /f/      { proxy_pass http://127.0.0.1:5090; proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for; client_max_body_size 300k; }
```

## Talking to it

One WebSocket at `/dsocial`, one JSON object per message. A question has `t` and a number `q`; the answer is `{"t":"re","q":…}` with
the same number, and `no` with a reason if it was refused. Items follow `dsocial/spec/DSOCIAL-1.md`. IDs are that page's.

| `t` | Sends | Answer |
| --- | --- | --- |
| `hello` | (the relay speaks first) | version, relay key, address, `nonce`, limits |
| `put` | `item` | `r`: `ok` or `have` |
| `get` | any of `authors`, `kinds`, `re`, `place`, `since`, `until`; `limit`, `before: {ts, id}`, `current`, `heads` | `items`, newest first, and `more` |
| `sub`, `unsub` | the same filter; `of` | then `{"t":"event","q":…,"item":…}` as they arrive |
| `records` | `ids` of identities | `items`: the approvals and removals of the wallet in control. `chain`: below. `left`: how many of the last `ids` didn't fit, to ask again |
| `past` | `id` | `items`: every approval and removal we have for it, also by earlier wallets. `last`: each device's newest event, without its body. For moving an identity or bringing it back |
| `peers` | | signed notices of other relays from the last 7 days |
| `auth` | `id`, `dev`, `ts`, `sig` over `DSOCIAL-AUTH:v1`, a newline, and canonical `{relay, nonce, ts, id, dev}` | `ok` |
| `box`* | `salt`, or with `shut: true` | the mailbox's name |
| `take`* | `live` | this device's waiting messages, oldest first |
| `done`* | `ids` | removes them, for good |
| `file`* | `cid`, `size`, `keep`: `post` or `message` | a `ticket`, good for one upload in 10 minutes |
| `unfile`* | `cid` | gives up your copy |
| `report`* | `about`, `reason`, `note` | kept for this relay's operator only |
| `since` | `after` | what came in after that position. With nothing new, the answer waits |
| `digest`, `ids`, `items` | `before`; `day`, `after`; `ids` | for comparing two relays |

\* only after `auth`.

- **Mailbox:** SHA-256 of `DSOCIAL-BOX:v1`, a newline, the device key, a newline, and the salt. An empty salt is the request box that
  strangers can work out. Any other salt is a pass, known only to the people it was given to.
- **Who is in control:** `chain` is `{at, entries: [{height, place, rec}]}`, the recovery records that count (rules page, section 4) and the
  block this relay has read up to. It is null when the relay has no ÐAWG, or ÐAWG gave no good answer for 30 minutes. Apps
  check every signature and believe only what two relays say alike.
- **For websites:** `GET /dsocial?records=<identity>` gives the same `items` and `chain`, so a site can check a device.
- **Files:** `GET /f/<cid>`, and `PUT /f/<cid>` with `Authorization: Bearer <ticket>`. At most 256 KB each. Private files must be
  encrypted before upload: anyone who knows a file's ID can fetch it.
- **In bodies**, a relay reads only `re` (the event this one answers, reacts to or deletes) and `place` (a community or game).

Reasons: those of the rules page, and `device` (not approved), `removed` (for good: approve a new key), `expired` (the approval's time is up), `owner` (signed by another wallet), `secret`
(contains a private key), `moved` (another wallet controls this identity now), `chain` (only Dogecoin can say, and this relay doesn't read it, or takes it only from there), `box`, `blocked`, `limit`, `full`, `slow`, `auth`, `report`.

## What it keeps

| | |
| --- | --- |
| Device approvals and removals | always |
| Posts | until deleted or the operator removes them. A deleted post leaves its signed header, without the words |
| Stories | 24 hours |
| Encrypted messages | until the device has them, or their end date, at most 30 days |
| Files in messages | 30 days |

Messages and files are not copied between relays. The app leaves them with each relay the person uses.

## Limits known today

- Names, recovery wallets and changed wallets count only as Dogecoin says. This relay doesn't read the chain yet and refuses
  those records with `chain`.
- An operator sees visitors' internet addresses, which mailbox gets something, when, and how large it is.
- A relay can stay silent about a post. Apps must compare at least two operators' relays.
- A thief with a device can delete posts until it is removed. Deleted words don't come back.
- Identities are free, so the limits for each one only slow a flood down. The storage limit is what protects the computer.
