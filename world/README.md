# ÐWorld Engine

The deterministic DogeWorld simulation. Every Ðnode runs it on the ÐAWG Protocol inscriptions found on Dogecoin
(`docs/protocol/DAWG-1.md`) and reaches the same state, so no server or database decides what is true.

Phase 1: places, DOGExecutives, DOGEnterprises and citizens, with fees and state roots. MIT licence.

```
cargo build --release
./target/release/dworld <genesis.json> <blocks.jsonl>              # summary and day roots
./target/release/dworld <genesis.json> <blocks.jsonl> get exec/000001   # one piece of state with its proof
./target/release/dworld <genesis.json> <blocks.jsonl> rejected     # what didn't count, and why
```

Checks:

- `cargo test --release`: unit tests and the phase 1 acceptance tests (vectors signed with ÐWallet's own code).
- `python3 tests/reference.py …`: a second implementation written from the protocol document; must give the same root.
- `python3 tests/fuzz.py 150`: random worlds (forged, replayed, unpaid and malformed records mixed in) run by both.
- `node tests/make_vectors.mjs`: remakes the vectors; they must not change.
- CI (`.github/workflows/world.yml`) runs the same world on Linux, macOS, Windows and the browser build (WebAssembly).

No outside packages: only Rust's standard library, so every node runs exactly the same code.
