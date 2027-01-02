# ÐAWG

A small Doginals indexer for Dogecoin.Store, ÐWallet and Ðnode. It answers one question safely: **which coin holds which Doginal?**
It also keeps DRC-20 and Dunes balances.

**Status: test version.** It agrees with an independent checker on simulated chains. It has **not** yet been checked against
the real Dogecoin chain. Don't connect it to ÐWallet until `dawg compare` agrees with ord-dogecoin over the whole chain.

It continues the DAWG started in BossOS (checking each block, undoing replaced ones). BossOS's own code is unchanged.

## What's different

| | ord-dogecoin | ÐAWG |
|---|---|---|
| Follows | every coin on the chain | only coins holding a Doginal |
| Contents | keeps a copy | reads them from your Dogecoin Core when asked |
| A coin it hasn't reached | "no Doginals, spent" | an error: "hasn't reached this coin's block yet" |
| Payments waiting for a block | not seen | counted as spent |
| Outside code | many packages | none: Rust's standard library and the system's SQLite |
| DRC-20 and Dunes | if switched on when it's set up | always |
| Balances while it's behind | old ones | refused, unless you ask with `?behind=ok` |
| TAP, explorer pages | yes | no |

The rules for what is a Doginal, its number and where it moves are copied from ord-dogecoin `94d0cc8`, odd cases included.
One known difference: when a transaction's coins are all worth zero, two Doginals can land on the same spot. ord-dogecoin
then loses track of the first one; ÐAWG follows both.

## Token rules

The same as ord-dogecoin `94d0cc8`:

- **DRC-20:** names are exactly 4 bytes, and capitals don't matter. Only Doginals made in one part count. The last mint gets
  what's left. A transfer Doginal moves its amount the first time it's sent; if it goes to a miner by mistake, the amount
  returns to the sender. Some other indexers count more name lengths from block 6,495,900; ÐAWG doesn't.
- **Dunes:** from block 5,084,000. A broken message burns the Dunes it was moving.

Token pages: `/api/v1/drc20/tokens`, `…/tokens/NAME`, `…/tokens/NAME/holders`, `/api/v1/drc20/addresses/ADDRESS`,
`/api/v1/drc20/transfers/ADDRESS`, `/api/v1/dunes/tokens`, `…/tokens/NAME-or-ID`, `/api/v1/dunes/addresses/ADDRESS`.
Long lists come in pages: pass `limit` (up to 1000) and the `next_cursor` you were given as `cursor`.
`/output/TXID:N` also shows the Dunes on a coin and any DRC-20 transfer waiting in it.

`dawg compare` checks tokens only if the other indexer was set up with `--index-drc20 --index-dunes`. Ðnode's installer
doesn't set those.

## Names

ÐAWG keeps every name ending in `.doge` and `.dogecoin`, whoever made it and with whatever tool, by the public rules those names
already follow (github.com/jonheaven/dns): the first one wins, whoever holds the Doginal holds the name, and only words signed by
the holder's own key can point it somewhere. When a name goes to another address, what the last holder said is forgotten.

- `/api/v1/names/maria.doge`: is it free, or who holds it, since when, and its `site`, `url` and pay-to `address`.
  `final` is false for the first 30 blocks, while someone who locked the same name in earlier could still come before it.
- `/api/v1/names/addresses/ADDRESS`: the names an address holds.
- Only names in a-z, 0-9 and `-` are kept. One in another alphabet is a different name, not this one.
- The list has to be read from the first Doginal on. A data folder begun with ÐAWG 0.4 or older goes on working, but answers
  "not known" about names; they need a new folder.
- Like token answers, names are refused while ÐAWG is behind: a name it calls free might have been taken since.

## Needs

Dogecoin Core on the same computer with `server=1` and `txindex=1`, and Rust. Not pruned.

## Use

```bash
cargo build --release
./target/release/dawg run --conf /path/to/dogecoin.conf --data /path/to/folder
./target/release/dawg status
./target/release/dawg compare --data /path/to/folder --conf /path/to/dogecoin.conf     # against ord-dogecoin on port 8080
```

Blocks are read straight from Core's own files (`blocks/` next to `dogecoin.conf`, its `datadir`, or `--blocks FOLDER`),
which is much quicker than asking Core for each one. The files are never changed. If they can't be used, Core is asked.

It listens on 127.0.0.1:8090 only, reads its login from `dogecoin.conf`, holds no keys and can't send anything.
`--stop-at BLOCK` stops early, for a trial. Delete its data folder to start again; nothing else is touched.

Answers use ord-dogecoin's addresses: `/output/TXID:N`, `/inscription/ID`, `/content/ID`, `/block-count`, plus `/status`.
**503 means "not sure"**, never "no".

## Notes about old coins

Sometimes ÐAWG needs to know how much was in an old coin. A busy Core can take a good part of a second to answer that. So ÐAWG
notes where every transaction is in Core's block files (`notes/` in its data folder, 16 bytes each) and reads the amount
itself. It makes the notes in the background the first time, and asks Core until they're ready. Each transaction found this
way must hash to the id asked for, so a wrong note can't change a result. `--notes no` switches them off; the folder can be
deleted at any time.

## Comparing places

`compare` checks the number, block, size and current place of random Doginals. Half are ones that have moved. The two indexers
needn't be at the same block: with `--conf`, when they give different places, Core says which block the move was in. It's a
mistake only if the one that has read less had already read that block. Tokens still need both at the same block.

If the network replaces blocks, ÐAWG undoes up to 2,000 of them. After a power cut it carries on from its last saved point.

## Tests

```bash
python3 -m pytest tests -q                 # DAWG_SEEDS=150 for many more random chains
```

## Address index (0.6.0, optional)

`dawg run … --addresses yes` also keeps every address's unspent coins and history, so wallets can ask this computer
for balances instead of a block explorer. It reads from block 0 into its own file (`addresses.sqlite`), apart from the
Doginal index, so turning it on never touches the Doginals already read. Expect a day or more to catch up and tens of
GB; `--address-history-from BLOCK` keeps history only from that block (unspent coins are always complete) and
`--address-memory MB` (default 1500) sets how much it keeps in memory between saves.

- `GET /api/v1/address-index`: how far it is, and whether Core's waiting transactions are being read.
- `GET /api/v1/address/<address>/utxos?limit=2000`: unspent coins, waiting ones included (height null).
- `GET /api/v1/address/<address>/history?limit=50`: what the address gained or lost in each transaction, newest first.

Both answer only when the index is at Core's newest block (or one behind) and Core's waiting transactions were read
in the last 30 seconds; `behind=ok` asks anyway. Old pay-to-public-key coins are shown under the key's D… address.

## DogeWorld feed (0.7.0, optional)

`--world-from BLOCK` keeps, from that block on, every Doginal made or moved, in order: what the DogeWorld engine reads
(docs/protocol/DAWG-1.md §7). ÐAWG Protocol records (JSON or text, up to 30,000 bytes) come with their content and the
outputs of their own transactions (for fees); other Doginals only with their holder.

- `/api/v1/world/status`: `{from, height, core_height}`.
- `/api/v1/world/block/<height>`: one block, in the engine's format, plus `prev` (the previous block's hash) so a
  follower notices when the network replaces blocks.

The start block can only be set for a block this folder hasn't read yet, and never changes afterwards; a replaced block
takes its feed with it. `tests/test_world_feed.py` checks the feed against the plain checker, through replaced blocks and
sudden stops; `tests/test_world_follow.py` runs it with the world engine on signed records end to end.
