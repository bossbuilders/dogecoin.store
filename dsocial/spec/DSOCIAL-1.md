# ÐSocial rules, version 1

What a relay, an app or a site must check before it believes anything on the ÐSocial network. Nobody has to be asked:
every item can be checked from the item itself, the identity's own records and the Dogecoin chain.

**State:** rules, checkers and a relay (`dsocial/relay/`), which ÐNode can run and which is off by default. Nothing in
Dogecoin.Store or the wallets uses them yet.

| Part | Where |
| --- | --- |
| Checkers, written separately | `dsocial/rules/rules.mjs` (JavaScript), `dsocial_rules.py` (Python), `rust/` (Rust) |
| Questions with the one right answer | `dsocial/spec/vectors.jsonl`, written by `make_vectors.mjs` |
| Random questions put to all three | `dsocial/spec/fuzz.mjs` |

To change a rule, change this page, all three checkers and the vectors in one pull request. Once the network is open,
a change that alters any answer needs version 2.

## 1. Text

Items are JSON, read strictly, as in the ÐAWG Protocol. Refused: a repeated key, a fraction or exponent, a number outside
±(2^53 − 1), broken Unicode, a raw control character, a value nested more than 32 deep, anything after the value.

Keys match `^[a-z][a-z0-9_]{0,31}$`, everywhere, bodies included. People's words go in values.

**Canonical form:** keys sorted, no spaces, strings escaped as `JSON.stringify` does. Signatures and hashes cover this.

Hashes are SHA-256 in lower-case hex. `b64url` is base64url without padding. Every base64 value has one accepted
spelling: unused bits must be zero. Times are Unix seconds, at least 1.

## 2. Identity

`ds1` + the first 40 hex characters of SHA-256 of `DSOCIAL-ID:v1`, a newline, and:

- `addr:<address>` for a person (D…) or a shared wallet (9… or A…)
- `card:<inscription ID>` for a DOGExecutive

An address is public for good, so a wallet offers a fresh one that holds no coins. Its private key is HMAC-SHA256 with the
wallet's 32-byte private key as the key and `DSOCIAL-KEY:v1` as the message (compressed public key, D… address). The
wallet's backup restores it, every wallet makes the same one, and nobody without the wallet's key can connect the two.
Check: a wallet key of 32 bytes of `07` gives `DGyFSNwPoir6gWPHnAToQybYkYL45pPBAf`.

## 3. Checking one item

An item is an **event** if it has `head`, a **record** if it has `action`, otherwise a **drop**. It has exactly the fields
listed, no others. Checks run in this order and the first failure is the answer:

`json` (section 1) → `size` (canonical form over 32,768 bytes) → `shape` (fields) → `time` → `body` → `signature`

`time` is skipped when no clock is given, as for records read from the chain. An item may be dated at most 600 seconds
ahead.

### Records, signed by a wallet

Every record has `v` (1), `action`, `id`, `ts`, and:

| `action` | Fields | |
| --- | --- | --- |
| `social.device.add` | `dev`, `msg`, `exp` | `exp` is after `ts`, by at most 31,536,000 seconds |
| `social.device.revoke` | `dev`, `last` | `last`: the device's last genuine event, or null for none |
| `social.name.bind` | `name` | a-z, 0-9 and inner hyphens, up to 63, then `.doge` or `.dogecoin`. Signed by the name's holder |
| `social.id.recovery` | `seq`, `prev`, `addresses`, `need` | up to 15 ordinary addresses, sorted; `need` from 1 to their number. None and 0 to clear |
| `social.id.rotate` | `seq`, `prev`, `to`, `keep` | `keep`: up to 16 `{dev, last}`, sorted by `dev` |
| `social.id.recover` | `seq`, `prev`, `to`, `keep` | signed by recovery wallets |

`dev` is an uncompressed P-256 point, `msg` a 32-byte Curve25519 key, both b64url. `seq` is 1 with `prev` null, or higher
with `prev` the ID of a record.

The signed text is `DOGE-ACTION:v1`, a newline, and the canonical record without `sig` or `sigs`, signed as a Dogecoin
message. Its SHA-256 is the record's ID. Proof is one of:

- ordinary wallet: `by` and `sig`
- shared wallet: `by`, `redeem` and `sigs`, a list of `{pub, sig}` sorted by `pub`. At least M members, all valid. Scripts as in
  `docs/protocol/SHARED-WALLETS.md`; a backup key does not count
- `social.id.recover`: `sigs`, a list of `{by, sig}` sorted by `by`, and no `by` of its own

### Events, signed by a device

`{head, body, sig}`. `head` is `{v, id, dev, seq, prev, kind, ts, body_hash}`. `body` is an object with `r`, 16 random bytes in
b64url; without it, a deleted event's text could be guessed from its hash. A deleted event has no `body`.

The signed text is `DSOCIAL-EVENT:v1`, a newline, and the canonical `head`. Its SHA-256 is the event's ID. `sig` is ECDSA
with SHA-256, r and s, 64 bytes in b64url. An unknown `kind` is fine. `seq` counts the device's events from 1, and `prev` is the
one before.

A `profile` body may hold `name` (40 characters), `about` (280), `link` (an https address), `tips` (a Dogecoin address) and
`pic` (a JPEG of at most 12,000 bytes in b64url, so a profile needs no other file). Apps leave out what doesn't fit, keep
fields they don't know when they write a new one, and never show a name without the identity it belongs to.

### Drops, encrypted

`{v, to, exp, ct}`: a mailbox (64 hex characters), an end time at most 30 days away, and b64url ciphertext. The ID is the
SHA-256 of `DSOCIAL-DROP:v1`, a newline, and the canonical drop.

## 4. Who controls an identity

**On the chain** a record is a Doginal whose whole content is `{"p":"dsocial","rec":` + the canonical record + `}`, in one part
or several. The first part holds at least `{"p":"dsocial","rec":{`, every part is in block 6,580,000 or later, and the
transaction that completes it gives the record its place: block height, then place in the block. The miner's own
transaction doesn't count. Who holds the Doginal doesn't matter. ÐAWG collects them (`/api/v1/social/records`) without
checking signatures.

Read `social.id.*` records for the identity from Dogecoin, in chain order. A record that doesn't count is passed over and
changes nothing. At first the address the ID came from is in control.

- `recovery` and `rotate` count when signed by the wallet in control, `prev` is the last counted record and `seq` is one more.
- The first recovery list holds at once. Any later list, or clearing it, takes effect **10,080 blocks** later (about a week). A
  thief with the wallet therefore can't shut the recovery wallets out straight away.
- `recover` counts when at least `need` of the recovery wallets in force signed it and nobody else did. Its `prev` may be any
  earlier counted record, back to the last recovery, so a thief can't block it by adding records. Everything after `prev`
  stops counting for `keep`, and a waiting list is cancelled.
- After a recovery, one signed against an older `prev` no longer counts.

Apps and websites don't read the chain themselves. They compare relays: a record is believed when two relays give the same one at
the same height and place. Relays serve at most 1,000,000 characters of counted records for one identity; later ones are left out.

The recovery list stays in force after a move. Someone who takes over an identity from another person should set a new
list first and wait for it.

**Asking a helper.** The owner sends the unsigned `recover` record. Before signing, the helper types a code that the owner reads to them
by voice: PBKDF2-HMAC-SHA256 over the text that gets signed, salt `DSOCIAL-HELP:v1`, 600,000 rounds, 8 bytes, as a big-endian number
modulo 10^12, twelve digits. A changed request has another code. It is long and slow to compute so that nobody can search for a
changed request with the same code. The request never carries it, and the helper's screen never shows it. It shows that both
see the same request, not who is calling.

An app should start a recovery at the earliest `prev` allowed and ask about every device since, because anything later may be a thief's.

**Before a move** the new wallet signs `DSOCIAL-MOVE:v1\n` + the canonical `{id, to, ts}`, and the old wallet refuses a move without it
(at most a day old). It never goes on the chain. It keeps a mistyped address from losing an identity.

Executive cards follow whoever holds the card. Their rules come with step 8 of the build plan.

## 5. Which events count

An event counts for an identity when:

1. a `social.device.add` by the wallet now in control covers its `dev` and `ts` (from 600 seconds before the approval's `ts`, up to
   `exp`), **or** it is in the chain of a kept `{dev, last}`; and
2. for every `social.device.revoke` of that device by the wallet in control, it is in the chain of `last`.

The chain of `last` is that event, its `prev`, and so on back, while the device is the same and `seq` goes down by one. A missing
event stops the chain until it arrives. That is how a stolen device is kept from adding back-dated posts.

A removed device never comes back: approve a new key instead.

For `profile`, `relays` and `follow` only the newest counted event per identity is current, and for `keys` and `relay` the newest per device.
At the same second, the lower event ID wins.

**Known limit:** an approval that simply runs out does not stop whoever holds that device's key from back-dating. Apps should
sign a removal when an approval ends.

## Running the checks

```
node --test tests/js/dsocial_rules.test.mjs
python3 -m pytest tests/app/test_dsocial_rules.py
cargo test --release --manifest-path dsocial/rules/rust/Cargo.toml
cargo build --release --manifest-path dsocial/rules/rust/Cargo.toml && node dsocial/spec/fuzz.mjs 1000
```
