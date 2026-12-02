"""ÐTag signatures made by BossOS OG Wallet (static/js/dogekey/signing.js, unchanged) must verify in CI,
and any tampering must be caught. Run: python3 tests/test_dtag.py"""
import copy
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
import validate_catalog as vc  # noqa: E402

tag = json.load(open(os.path.join(HERE, "fixtures", "dtag_signed_by_ogwallet.json"), encoding="utf-8"))
e, w, st = vc.check_tag(tag)
assert (e, w, st) == ([], [], {1: "active"}), (e, w, st)


def broken(mutate):
    t = copy.deepcopy(tag)
    mutate(t)
    return vc.check_tag(t)


assert broken(lambda t: t.update(price_doge="1"))[0]                                   # listing tampered
assert broken(lambda t: t["versions"][0]["allocations"][1].update(bps=3000))[2] == {1: "invalid"}
assert broken(lambda t: t["versions"][0]["accepts"].pop())[2] == {1: "pending"}       # consent missing
assert broken(lambda t: t.update(id="DSTAG-AAAAAAAA"))[0]
assert broken(lambda t: t["versions"][0].update(effective_from=t["versions"][0]["signature"]["timestamp"] - 1))[2] == {1: "invalid"}
print("dtag: all tests passed")
