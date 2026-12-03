"""OG Wallet "To Sign" client.

Dogecoin.Store puts a sign-in request into the user's OG Wallet To Sign queue through the
existing public BossOS API (no BossOS code changes):

  POST {BOSSOS_URL}/api/signed-actions/create   -> request_id
  GET  {BOSSOS_URL}/api/signed-actions/<id>     -> status, signed_address, signature

The user approves it inside OG Wallet (their key never leaves the wallet). We trust nothing
BossOS returns except the signature bytes: the store re-verifies the signature itself against
the exact message it generated, for the exact address, single use, bound to the browser session.
"""
import requests
from flask import current_app

APP_NAME = "Dogecoin.Store"


class OGWalletUnavailable(Exception):
    pass


def _base():
    return current_app.config.get("BOSSOS_URL", "https://bossbuilders.ca").rstrip("/")


def sign_page_url(request_id, address):
    from urllib.parse import quote
    return f"{_base()}/wallet/sign-action/{quote(request_id)}?address={quote(address)}"


def create_request(address, message, action, title, summary, minutes=5):
    fake = current_app.config.get("OG_WALLET_FAKE")
    if fake is not None:
        if fake.get("down"):
            raise OGWalletUnavailable("fake outage")
        rid = "sa_fake%04d" % (len(fake.setdefault("requests", {})) + 1)
        fake["requests"][rid] = {"request_id": rid, "status": "PENDING", "requested_address": address, "message": message,
                                 "action_type": action}
        return rid
    try:
        r = requests.post(_base() + "/api/signed-actions/create", timeout=current_app.config.get("CHAIN_TIMEOUT", 8), json={
            "app": APP_NAME, "action_type": action, "title": title, "summary": summary,
            "requested_address": address, "message": message, "risk_level": "low",
            "payload": {"site": APP_NAME}, "expires_minutes": minutes,
        })
        j = r.json()
    except (requests.RequestException, ValueError) as e:
        raise OGWalletUnavailable(str(e)) from e
    if not j.get("success") or not (j.get("request") or {}).get("request_id"):
        raise OGWalletUnavailable(j.get("error") or "create failed")
    return j["request"]["request_id"]


def fetch(request_id):
    """Return dict(status, signed_address, signature) or raise OGWalletUnavailable."""
    fake = current_app.config.get("OG_WALLET_FAKE")
    if fake is not None:
        if fake.get("down"):
            raise OGWalletUnavailable("fake outage")
        item = fake.get("requests", {}).get(request_id)
        if not item:
            raise OGWalletUnavailable("not found")
        return item
    try:
        r = requests.get(_base() + "/api/signed-actions/" + request_id, timeout=current_app.config.get("CHAIN_TIMEOUT", 8))
        j = r.json()
    except (requests.RequestException, ValueError) as e:
        raise OGWalletUnavailable(str(e)) from e
    if not j.get("success"):
        raise OGWalletUnavailable(j.get("error") or "lookup failed")
    return j["request"]
