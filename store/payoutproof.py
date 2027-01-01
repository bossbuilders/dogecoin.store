"""Who sent a transaction, proven by the transaction itself.

A Dogecoin transaction carries the public key that signed for each coin it spends, and its id is the hash of its bytes. So
whoever hands us the bytes (our own node, an Ðnode, or an explorer) can't change who paid: we hash them and read the keys. (The network checked the signatures when
the transaction went into a block, and only those are recorded.)
The seller's side is proven too: these are addresses the seller has signed for, never ones they typed in.
"""
from . import chain, collections, treasury
from .db import query
from .onchain import _pushes
from .wallet import WalletError, address_of_script, parse_tx


def sender(script):
    """The address an input spent from, or None when it isn't an ordinary wallet or a shared wallet."""
    try:
        items = _pushes(script)
    except ValueError:
        return None
    if not items or not all(isinstance(i, bytes) for i in items):
        return None
    last = items[-1]
    if len(items) == 2 and 9 <= len(items[0]) <= 73 and items[0][0] == 0x30 and (
            len(last) == 33 and last[0] in (2, 3) or len(last) == 65 and last[0] == 4):
        return treasury._addr_of_pub(last.hex())
    try:
        treasury.read_shared(last.hex())
        return treasury.address_of(last.hex())
    except (treasury.TreasuryError, ValueError, IndexError):
        return None


def read(txid, nodes_only=False):
    """({address: koinu received}, {who paid, None for "can't tell"}, [(output number, address, koinu)]) for a transaction.
    Raises ChainError."""
    try:
        tx = parse_tx(chain.raw_tx(txid, nodes_only))
    except (WalletError, ValueError, IndexError):
        raise chain.ChainError("that transaction can't be read")
    outs = [(n, address_of_script(o["script"]), o["value"]) for n, o in enumerate(tx["vout"])]
    got = {}
    for _, a, v in outs:
        if a:
            got[a] = got.get(a, 0) + v
    return got, {sender(i["script"]) for i in tx["vin"]}, outs


def seller_addresses(seller):
    """Addresses this seller has proven are theirs by signing: the sign-in wallet, linked wallet addresses, and a shared wallet the
    shop is paid to when its owner is a member. For the store's own products: the administrators' wallets."""
    if seller["is_house"]:
        from .cities import admin_addresses
        mine = admin_addresses()
    else:
        u = query("SELECT * FROM users WHERE id=?", (seller["owner_user_id"],), one=True)
        mine = set(collections.addresses(u)) if u else set()
    shared = treasury.by_address(seller["receiving_address"]) if seller["receiving_address"] else None
    if shared and any(treasury._addr_of_pub(r["pub"]) in mine for r in
                      query("SELECT pub FROM treasury_members WHERE treasury_id=?", (shared["id"],))):
        mine.add(shared["address"])
    return mine
