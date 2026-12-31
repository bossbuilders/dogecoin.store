# Shared wallets (ÐWallet and OG Wallet)

One standard for every wallet that several people control: a business, a DAO, a DOGExecutive, a deal (escrow). Both
wallets make, read and sign the same scripts, so members can use either. The store relays public data only: keys,
unsigned transactions and signatures. No private key and no coin ever passes through it.

## Scripts (legacy P2SH)

| Kind | Redeem script | People |
| --- | --- | --- |
| Plain | `OP_m <keys> OP_n OP_CHECKMULTISIG` | 1 to 15 |
| With a backup key | `OP_IF OP_m <keys> OP_n OP_CHECKMULTISIG OP_ELSE <after> OP_CHECKLOCKTIMEVERIFY OP_DROP <backup key> OP_CHECKSIG OP_ENDIF` | 1 to 13 |

- Keys are compressed (33 bytes) and sorted (BIP67), so the same people and rule always give the same address.
- `after` is a minimal script number: a block height below 500,000,000, otherwise a Unix time. The backup key can
  move the coins alone once that has passed; until then it can do nothing.
- The backup key must not be a member's key. 13 is the limit with a backup key because a P2SH script is at most
  520 bytes.
- Older OG Wallet treasuries whose keys weren't sorted are read and spent as they are (`legacy`); new ones are
  always sorted.

Spending:

- Members: `OP_0 <sig>… [OP_1 if there is a backup key] <redeem>`, signatures in the script's key order, SIGHASH_ALL.
- Backup key: `<sig> OP_0 <redeem>`; the transaction's lock time must be at least `after` (same kind: height or time)
  and every input's sequence below `0xffffffff`.

## Making one: invites

1. The creator signs `DOGE-ACTION:v1` `{action: "treasury.invite", name, purpose, m, n, edit_m, recovery, parent}`.
   That signature is also the creator's join.
2. Each person opens the invite link in their own wallet and signs `{action: "treasury.join", invite, pub}` with the
   key they join with. This proves the key is real and theirs. Nobody, the creator included, sees anyone else's
   private key.
3. When `n` people have joined, any of them signs `{action: "treasury.finish", invite, address}`. Every wallet
   rebuilds the script and address from the joined keys and refuses to go on if the store's differ.

`purpose` is one of `shared`, `dao`, `business`, `executive`, `escrow`. Invites last 14 days.

## Changing one: edits by agreement

A script can't change, so a change makes a new shared wallet and moves everything to it.

1. A member makes an invite with `parent` = the current wallet. Everyone in the new form joins it, people who stay
   included.
2. A member proposes a move (`kind: "move"`): one transaction that may only pay the new address.
   - Coins that hold, or may hold, a Doginal or Dunes come first, each paid to an output of exactly its own size, so
     every Doginal lands on its own coin at the new address. Dunes go to the first output, which is the new address too.
   - Plain DOGE pays the network fee; the rest is the last output.
3. It needs `edit_m` signatures from the current members (`m` if none was set). ÐWallet, OG Wallet, the store and
   DogeWorld check `edit_m`; Dogecoin itself only checks `m`, so a stricter `edit_m` decides which form the wallets and
   DogeWorld recognise, not who can move the money.
4. Once sent, the old form is marked `moved_to` the new one. Wallets follow the link; coins still sent to the old
   address can be moved by its old members.

DRC-20 balances belong to an address and don't move with coins: send them to the new address before moving, or they
stay at the old one (still controlled by its members).

## Coins that are never spent by accident

Every payment from a shared wallet uses only coins an indexer said hold no Doginal and no Dunes. When an indexer can't
tell, only coins of 1 DOGE or more are used. This is the same rule as personal wallets (`spendable()` in ÐWallet,
`coinIsSpendable` in OG Wallet).
