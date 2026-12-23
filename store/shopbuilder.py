"""ShopBuilder businesses (BossOS), read-only.

A shop here can be linked to a business its owner registered on BossOS. The owner signs the link with
their wallet, and the store asks BossOS which businesses that same wallet controls. Everything BossOS
returns here is public registry data. It never approves a shop: a store admin still does that.
"""
import re

import requests
from flask import current_app

ENTERPRISE_ID = re.compile(r"^de_[0-9a-f]{32}$")


class ShopBuilderError(Exception):
    """The message is safe to show to the person."""


def _businesses(address):
    fake = current_app.config.get("SHOPBUILDER_FAKE")
    if fake is not None:
        if fake.get("down"):
            raise ShopBuilderError("ShopBuilder can't be reached right now. Try again in a few minutes.")
        return fake.get(address, [])
    try:
        r = requests.get(current_app.config["BOSSOS_URL"].rstrip("/") + "/api/shopbuilder/enterprises",
                         params={"address": address}, timeout=current_app.config["CHAIN_TIMEOUT"])
        rows = r.json()["enterprises"]
        if r.status_code != 200 or not isinstance(rows, list):
            raise ValueError("unexpected answer")
    except (requests.RequestException, ValueError, KeyError, TypeError) as e:
        raise ShopBuilderError("ShopBuilder can't be reached right now. Try again in a few minutes.") from e
    return rows


def business(enterprise_id, address):
    """The business, if this wallet controls it and it's ready for a shop. Raises ShopBuilderError otherwise."""
    if not ENTERPRISE_ID.match(enterprise_id or ""):
        raise ShopBuilderError("That business link isn't valid. Open it again from ShopBuilder.")
    b = next((b for b in _businesses(address) if b.get("enterprise_id") == enterprise_id), None)
    if not b or b.get("status") == "ARCHIVED":
        raise ShopBuilderError("This wallet doesn't control that business. Sign in with the wallet you registered it with.")
    if not b.get("dogenterprise_nft_id"):
        raise ShopBuilderError("Mint the DogEnterprise NFT for this business and link it in ShopBuilder first. Then its shop can open.")
    return b
