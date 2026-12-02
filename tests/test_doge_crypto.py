"""Regression tests: signatures made by BossOS OG Wallet (static/js/dogekey/signing.js,
unchanged) must verify with Dogecoin.Store's CI verifier. Run: python3 tests/test_doge_crypto.py"""
import copy
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
import doge_crypto as dc  # noqa: E402

vec = json.load(open(os.path.join(HERE, "vector_ogwallet_listing.json"), encoding="utf-8"))
m = vec["merchant"]

assert dc.listing_message(m, m["signature"]) == vec["message"], "canonical message drifted from DOGE-ACTION:v1"
assert dc.check_merchant_signature(m) == ("signed", None)

for field, value in (("address", "9sng9tBeSGkL85uSLbAZGXtkknutKWFB6K"), ("name", "Evil Doge")):
    t = copy.deepcopy(m)
    t[field] = value
    assert dc.check_merchant_signature(t)[0] == "invalid", field
t = copy.deepcopy(m)
t["listings"][0]["price_doge"] = "0.01"
assert dc.check_merchant_signature(t)[0] == "invalid"
t = copy.deepcopy(m)
t["controller_address"] = "DUHKD4LD52d2XSPhim25RdizBUSgB7TVDa"
assert dc.check_merchant_signature(t)[0] == "invalid"
assert dc._ripemd160_pure(b"abc").hex() == "8eb208f7e05d987a9b044a8e98c6b087f15a0bfc"
print("doge_crypto: all tests passed")
