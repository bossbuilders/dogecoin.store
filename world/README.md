# ÐWorld Engine

The deterministic DogeWorld simulation. Every Ðnode runs it on the ÐAWG Protocol inscriptions found on Dogecoin
(`docs/protocol/DAWG-1.md`) and reaches the same state, so no server or database decides what is true.

Phase 1: places, DOGExecutives, DOGEnterprises and citizens, with fees and state roots. Running on the real chain
(beta) since 0.2.0. MIT licence.

```
cargo build --release
./target/release/dworld <genesis.json> <blocks.jsonl>              # summary and day roots
./target/release/dworld <genesis.json> <blocks.jsonl> get exec/000001   # one piece of state with its proof
./target/release/dworld <genesis.json> <blocks.jsonl> rejected     # what didn't count, and why
./target/release/dworld follow --genesis g.json --dawg http://127.0.0.1:8090 --data FOLDER [--port 8095]
```

`follow` runs the world on the real chain: it reads ÐAWG's DogeWorld feed (ÐAWG started with `--world-from` the
genesis start block), keeps a copy of every block in `FOLDER/blocks.jsonl`, and answers on 127.0.0.1 for the Ðnode
agent. When the network replaces a block it cuts its copy back and runs the world again from the start, so its state is
always exactly genesis plus the blocks the network has now. It answers only at ÐAWG's newest block (or one behind):

| Path | Answer |
| --- | --- |
| `/world/v1/status` | world, genesis fingerprint, start block, height, root, issuer, fee address, fees, counts, last day |
| `/world/v1/address/<a>` | citizen, nonce, executives and enterprises held (or naming it as their wallet) |
| `/world/v1/state/<key>` | one leaf with its Merkle proof against the root |
| `/world/v1/rejected/<inscription id>` | whether it was read, and why any of it didn't count |
| `/world/v1/days?from=N`, `/places`, `/enterprises` | day roots, places, enterprises |

The Ðnode installer sets it up with `--world yes` (see docs/DNODE.md).

Checks:

- `cargo test --release`: unit tests and the phase 1 acceptance tests (vectors signed with ÐWallet's own code).
- `python3 tests/reference.py …`: a second implementation written from the protocol document; must give the same root.
- `python3 tests/fuzz.py 150`: random worlds (forged, replayed, unpaid and malformed records mixed in) run by both.
- `node tests/make_vectors.mjs`: remakes the vectors; they must not change.
- CI (`.github/workflows/world.yml`) runs the same world on Linux, macOS, Windows and the browser build (WebAssembly).

No outside packages: only Rust's standard library, so every node runs exactly the same code.
