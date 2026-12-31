# ÐAWG Protocol, version 1 (draft, phase 1)

The ÐAWG Protocol is the public rulebook for DogeWorld on Dogecoin: what an asset, a place or an action inscription
must contain, and how anyone checks it. It is **not a token**: it has no supply, no price and nothing to buy. The
ÐWorld Engine (`world/`) is its reference implementation; `world/tests/reference.py` is a second, independent one.
Anyone can write a third from this document and must reach the same state roots.

Phase 1 covers identities and registries: places, DOGExecutives, DOGEnterprises and citizens, with fees. Later phases
add actions (jobs, production, trade, elections, laws) to the same format.

## 1. Inscriptions

- Content type `application/json` or `text/plain` (parameters such as `; charset=utf-8` are ignored), UTF-8, at most
  30,000 bytes.
- The JSON object has `"p":"dawg"` and `"v":1`. Inscriptions with another `p` are ignored. Another `v` is refused.
- **Strict JSON.** Refused: numbers with a fraction or exponent, integers beyond ±(2^53 − 1), a key that appears twice,
  lone surrogates (`\ud800` without its pair), control characters inside strings, nesting deeper than 32. A refused
  inscription changes nothing.
- An inscription id is `<txid>i<n>`, txid in lower-case hex.
- The same inscription id is only read once.

## 2. Canonical form and signatures

The canonical form of a JSON value is the one ÐWallet's `canon()` writes: object keys sorted by UTF-16 code units,
no spaces, strings escaped as JavaScript's `JSON.stringify` escapes them (`\"`, `\\`, `\b`, `\f`, `\n`, `\r`, `\t`,
other characters below U+0020 as `\u00xx`, everything else as itself), integers in plain decimal.

Signatures are standard Dogecoin signed messages (Dogecoin Core `signmessage`, OG Wallet, ÐWallet): a 65-byte compact
signature, base64, header byte 27–34.

| Record | Signed by | Message |
| --- | --- | --- |
| Issuer records (`geo`, `col`, `ent`, `key`) | The world's current issuer address | `DAWG-1\n` + canonical record without `sig` |
| Actions (inside `act`) | The address in the action's `by` | `DOGE-ACTION:v1\n` + canonical action without `sig` |

## 3. Genesis

A world starts from one genesis record (`"op":"genesis"`), inscribed by the operator in phase 5 and read from a file
until then (`world/genesis/`; during the beta the store publishes it at `/network/world/genesis.json`). It fixes, for good:

| Field | Meaning |
| --- | --- |
| `world` | The world's id (lower-case letters, digits and `-`) |
| `issuer` | The address that signs issuer records (changeable only with `op: key`) |
| `fee_address` | Where action fees are paid |
| `start_height` | The first Dogecoin block the world reads |
| `day_blocks` | Blocks per game day (1,440 on mainnet, about one day) |
| `fees` | Fee in koinu per action name, and `default` for any other |
| `industries` | The industry registry: `code` and `name` (ÐFood, ÐTech, …), each unique |
| `geography` | Places that exist from the start (same fields as `geo`) |

The genesis hash (SHA-256 of its canonical form) is part of every state root, so two worlds with different rules can
never share a root.

## 4. Issuer records

Every issuer record carries `"world"` (must match the genesis) and `"sig"`.

**`geo`: a place.** `level` is `world`, `nation`, `region`, `city` or `district`; `id` (lower-case letters, digits
and `-`, up to 40, unique); `name` (1 to 60 characters); `parent` (an existing place one level up; none for the
world). Districts may list `parcels`: land inscription ids, each in one district only.

**`col`: a collection list of DOGExecutives** (`"kind":"exec"`). `items` lists `{ "n": number 1–99,999, "id": card
inscription id, … }`. Anything else in an item (traits, base stats, rarity, CharacterDNA, picture hash) becomes that
executive's permanent record. An item counts only if the card was inscribed **before** the list, and neither its
number nor its card is registered already. Holding the card means holding the executive; a copy of the picture is a
different inscription and isn't one.

**`ent`: an enterprise charter.** `n` (unique number from 1), `industry` (a code in the registry), `name` (1 to 60
characters), optional `founders` (registered executive card ids), optional `plot` (a parcel of a district), and any
other fields for the record. The charter inscription's id is the enterprise's id; its holder owns it.

**`key`: a new issuer.** `new` is the address that signs from the next record on.

## 5. Actions

An `act` inscription is a batch: `{"p":"dawg","v":1,"op":"act","acts":[ … ]}`. Each action has `action` (its name),
`by` (the signer's address), `nonce` (whole number from 1), `ts` (Unix time in seconds), its own fields and `sig`.

An action counts only if all of these hold, checked in this order:

1. The fields are present and well formed.
2. `ts` is between 3 days before and 2 hours after the block's time.
3. The signature recovers to `by`. When `by` is a shared wallet (a P2SH address, see below), its members sign
   instead.
4. `nonce` is higher than the last counted nonce of `by`.
5. Its fee is covered (section 6).
6. Its own rules allow it.

| Action | Fields | Rules |
| --- | --- | --- |
| `citizen.register` | `name` (optional, up to 40 characters) | `by` isn't a citizen yet. Creates the player citizen `cit/<address>` |
| `ent.register` | `charter` (inscription id) | A valid charter, not registered yet, held by `by` |
| `ent.wallet` | `charter`, `wallet` (an address) | A registered enterprise whose charter `by` holds. Names the enterprise's own wallet (usually a shared wallet); not the same as its current one |
| `exec.wallet` | `n` (executive number), `wallet` (an address) | The executive's card is held by `by`. Names the executive's own wallet; not the same as its current one |

**Actions by a shared wallet.** A business, a DAO or a DOGExecutive can act as itself. The action's `by` is the shared
wallet's P2SH address; it carries `redeem` (the wallet's script, lower-case hex) and `sigs` (an object: member public
key in lower-case hex → that member's Dogecoin signed message), and no `sig`. Each member signs
`DOGE-ACTION:v1\n` + canonical JSON of the action without `sigs` (so `redeem` is signed too). It counts when:

- `redeem` hashes to `by`, and is a shared-wallet script as ÐWallet and OG Wallet make them
  ([SHARED-WALLETS.md](SHARED-WALLETS.md)): compressed keys that are points on the curve, 1 to 15 members (13 with a
  backup key), a backup key that isn't a member, an unlock time from 1 to 2^32 − 1 in minimal form, and sorted keys
  when there is a backup key;
- every signature is from a member and checks out, and at least M different members signed.

The backup key never signs actions. A person's action (P2PKH `by`) must not carry `redeem` or `sigs`.

When a shared wallet changes (new people or rules), its assets move to the new address, so whatever it held (a charter,
a card) is held by the new form from then on, and the new form acts for it.

An action that doesn't count changes nothing, uses no fee and doesn't use up its nonce.

## 6. Fees

Every action pays its fee (genesis `fees`) in real DOGE to the `fee_address`, in the inscription's own transactions:
the transaction whose output the inscription's first part spends, and every transaction carrying a part. ÐWallet's
inscriber already pays the platform in the first of these. The fees paid are added up, and the actions are taken in order: each counts only if the fee still
unused covers it. One that doesn't fit doesn't count; a later, cheaper one can still fit.

## 7. What the engine reads from the indexer

Blocks in order, every one, starting at `start_height`, each as one JSON line:

```json
{"h":5100000,"hash":"<block hash>","t":1800000000,"items":[
  {"k":"ins","id":"<txid>i0","ct":"application/json","data":"<hex>","to":"<holder address>","outs":[["<address>",100000000]]},
  {"k":"mv","id":"<txid>i0","to":"<new holder address>"}]}
```

`ins` is a new inscription (`outs` are the outputs of its transactions, section 6); `mv` is an inscription changing
holder. Items are in the order of the block's transactions. A missing block stops the engine rather than guess.

ÐAWG 0.7 serves exactly this (`--world-from <start_height>`, `/api/v1/world/block/<height>`), following ord-dogecoin's
rules for what a Doginal is and where it sits. Items are in the order Doginals are placed: transaction by transaction,
and those sent to the miner after the rest, with the block's first transaction. A Doginal made and moved in the same
block is one `ins` (with its first holder) followed by an `mv`. `to` is the holder's address, or
`script-<hex>` for an unusual script, or empty when it went to a miner who didn't collect it. A record's `outs` are the
outputs of the transaction its first part spends, then of each part in order. Inscriptions with any other content type,
or over 30,000 bytes, come without content (`data` empty): only their holder matters to the world.

## 8. State and state roots

The state is a set of leaves (key → value), every value a canonical JSON text or a plain string:

| Key | Value |
| --- | --- |
| `meta/genesis`, `meta/issuer`, `meta/height`, `meta/fees` | Genesis hash, current issuer, last block, total fees counted |
| `meta/events` | Number of events and the hash chain of every event so far |
| `exec/<n, 6 digits>` | Number, card id, collection, record, history (registered, every move), current holder |
| `col/<id>` | Collection name, kind, block, number of executives added |
| `ent/<id>` | Number, charter, industry, name, record, block registered, history, current holder |
| `cit/<address>` | Player citizen |
| `geo/<id>` | Place: level, name, parent, parcels, block |
| `nonce/<address>` | Last counted nonce |

**Root:** leaves sorted by key; leaf hash = SHA-256(0x00 ‖ key ‖ 0x00 ‖ value); node = SHA-256(0x01 ‖ left ‖ right);
an odd node moves up unchanged; the root of nothing is SHA-256 of the empty string. Any leaf comes with a proof (its
path of sibling hashes), so a phone can check one executive or citizen against a root without the whole state.

**Days:** day = (height − start_height) ÷ day_blocks. The root after the last block of each day is that day's root.
From phase 5, validators sign each day's root and inscribe it.

**Events:** every change appends to a hash chain, starting from SHA-256 of the genesis hash: chain = SHA-256(chain ‖
canonical event).

## 9. Not yet in version 1 (later phases)

Gateways batching other people's actions (with a signed payment that can only be spent inside the batch), daily root
inscriptions and challenges, rules releases, the economy (jobs, production, trade, taxes), government, escrow, item and
building collections, record updates (`upd`), and player-founded places.
