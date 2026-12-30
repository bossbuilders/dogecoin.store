import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from store.app import create_app  # noqa: E402
from store.chain import Output  # noqa: E402


@pytest.fixture
def app(tmp_path):
    os.environ.pop("STORE_ENV", None)
    a = create_app("testing", {"DATA_DIR": tmp_path, "DATABASE": None, "UPLOAD_DIR": None, "FAKE_CHAIN": {}, "SHOPBUILDER_FAKE": {}})
    with a.app_context():
        from store.seed import seed
        seed()
        from store import settings
        settings.set_value("announcement", "")
    return a


@pytest.fixture
def client(app):
    return app.test_client()


def csrf(client):
    with client.session_transaction() as s:
        s.setdefault("_csrf", "test-csrf-token")
        return s["_csrf"]


def post(client, url, data=None, **kw):
    data = dict(data or {})
    if url in ("/checkout", "/account/register", "/account/wallet/challenge"):
        data.setdefault("agree", "1")        # the terms box; tests about it pass agree=""
    data["_csrf"] = csrf(client)
    return client.post(url, data=data, **kw)


def pay_to(app, address, value, txid="ab" * 32, vout=0, conf=0, seen_at=0):
    app.config["FAKE_CHAIN"].setdefault(address, []).append(
        dict(txid=txid, vout=vout, value_koinu=value, confirmations=conf, seen_at=seen_at))


def set_conf(app, address, txid, conf):
    for o in app.config["FAKE_CHAIN"][address]:
        if o["txid"] == txid:
            o["confirmations"] = conf


def first_variant(app, slug):
    with app.app_context():
        from store import catalog
        return catalog.variants(catalog.product(slug=slug)["id"])[0]["id"]


def place_order(app, client, slug="d-cap", qty=1, country="CA"):
    vid = first_variant(app, slug)
    post(client, "/bag/add", {"variant_id": vid, "quantity": qty})
    r = post(client, "/checkout", {"place": "1", "email": "buyer@example.com", "name": "Test Buyer", "line1": "1 Rue Test",
                                   "city": "Montréal", "region": "QC", "postal_code": "H2X 1Y4", "country": country})
    assert r.status_code == 302, r.data[:2000]
    token = r.headers["Location"].rsplit("/", 1)[-1]
    return token


def order_state(app, token):
    with app.app_context():
        from store import orders, payments
        o = orders.by_token(token)
        return o, payments.for_order(o["id"])
