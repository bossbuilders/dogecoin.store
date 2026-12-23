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

## Needs

Dogecoin Core on the same computer with `server=1` and `txindex=1`, and Rust. Not pruned.

## Use

```bash
cargo build --release
./target/release/dawg run --conf /path/to/dogecoin.conf --data /path/to/folder
./target/release/dawg status
./target/release/dawg compare --data /path/to/folder        # against ord-dogecoin on port 8080
```

Blocks are read straight from Core's own files (`blocks/` next to `dogecoin.conf`, its `datadir`, or `--blocks FOLDER`),
which is much quicker than asking Core for each one. The files are never changed. If they can't be used, Core is asked.

It listens on 127.0.0.1:8090 only, reads its login from `dogecoin.conf`, holds no keys and can't send anything.
`--stop-at BLOCK` stops early, for a trial. Delete its data folder to start again; nothing else is touched.

Answers use ord-dogecoin's addresses: `/output/TXID:N`, `/inscription/ID`, `/content/ID`, `/block-count`, plus `/status`.
**503 means "not sure"**, never "no".

If the network replaces blocks, ÐAWG undoes up to 2,000 of them. After a power cut it carries on from its last saved point.

## Tests

```bash
python3 -m pytest tests -q                 # DAWG_SEEDS=150 for many more random chains
```
