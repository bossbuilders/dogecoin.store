"""Each seller's own shipping and taxes, and shops linked to a ShopBuilder business."""
import pytest
from conftest import first_variant, post
from test_store import _approve_in_wallet, _make_admin, _wallet_client

from store.money import KOINU, apply_bp

BIZ = "de_" + "ab" * 16
OWNER, OTHER = 0x5E11, 0x5E12


def _business(app, address, eid=BIZ, **kw):
    app.config["SHOPBUILDER_FAKE"][address] = [dict(
        {"enterprise_id": eid, "name": "Boss Bites", "industry": "Food", "status": "DRAFT", "version": 2,
         "dogenterprise_nft_id": "nft_1"}, **kw)]


def _row(app, sql, *args):
    with app.app_context():
        from store.db import query
        return query(sql, args, one=True)


def _run(app, sql, *args):
    with app.app_context():
        from store.db import execute
        return execute(sql, args).lastrowid


def _open_shop(app, priv, name, **extra):
    """A seller whose application was signed and approved."""
    c, addr = _wallet_client(app, priv)
    _approve_in_wallet(c, post(c, "/sell/apply", dict({"business": name}, **extra)), priv)
    sid = _row(app, "SELECT id FROM sellers WHERE name=?", name)["id"]
    admin, _ = _make_admin(app, 0xAD)
    _approve_in_wallet(admin, post(admin, "/admin/approvals/decide", {"target": "seller", "id": sid, "decision": "approve"}), 0xAD)
    return c, sid


def _product(app, sid, slug, price=50, ships=1):
    pid = _run(app, "INSERT INTO products(slug, title, seller_id, price_currency, price_minor, requires_shipping, status, created_at,"
                    " updated_at) VALUES (?,?,?,'DOGE',?,?,'active',1,1)", slug, slug.title(), sid, price * KOINU, ships)
    _run(app, "INSERT INTO product_variants(product_id) VALUES (?)", pid)
    return first_variant(app, slug)


def _quote(app, *variants, country="CA", region="QC"):
    with app.app_context():
        from store import pricing
        return pricing.quote([{"variant_id": v, "quantity": 1} for v in variants], country, region)


@pytest.fixture
def house_tax(app):
    _run(app, "INSERT INTO tax_rates(country, region, name, rate_bp) VALUES ('CA','','HOUSE',500)")


# ---------------- shipping and taxes ----------------
def test_seller_order_uses_only_the_sellers_own_shipping_and_tax(app, house_tax):
    from store.pricing import PricingError
    c, sid = _open_shop(app, OWNER, "Shibe Roasters")
    v = _product(app, sid, "roast")
    with pytest.raises(PricingError, match="This seller doesn't ship"):      # the house's rates are never lent out
        _quote(app, v)
    assert b"Add your shipping prices" in c.get("/sell/").data

    post(c, "/sell/shipping", {"kind": "zone", "name": "Canada", "countries": "ca"})
    zone = _row(app, "SELECT * FROM shipping_zones WHERE seller_id=?", sid)
    assert zone["countries"] == "CA"
    post(c, "/sell/shipping", {"kind": "rate", "zone_id": zone["id"], "name": "Post", "price": "7.5", "currency": "DOGE"})
    post(c, "/sell/taxes", {"country": "CA", "region": "QC", "name": "QST", "rate_percent": "9.975", "applies_to_shipping": "1"})
    q = _quote(app, v)
    assert q.shipping_koinu == 7.5 * KOINU and [t["name"] for t in q.tax_lines] == ["QST"]
    assert q.tax_koinu == apply_bp(q.subtotal_koinu + q.shipping_koinu, 997.5) == round(57.5 * KOINU * 0.09975)
    assert b"9.975%" in c.get("/sell/taxes").data
    assert b"Add your shipping prices" not in c.get("/sell/").data
    with pytest.raises(PricingError):
        _quote(app, v, country="FR")

    house = _quote(app, first_variant(app, "d-cap"))                         # and the seller's never reach the house
    assert [t["name"] for t in house.tax_lines] == ["HOUSE"] and house.shipping_koinu == 0


def test_checkout_offers_the_sellers_rates(app, client):
    c, sid = _open_shop(app, OWNER, "Shibe Roasters")
    v = _product(app, sid, "roast")
    z = _run(app, "INSERT INTO shipping_zones(name, countries, seller_id) VALUES ('Canada','CA',?)", sid)
    _run(app, "INSERT INTO shipping_rates(zone_id, name, price_minor) VALUES (?,'Shibe Express',?)", z, 3 * KOINU)
    post(client, "/bag/add", {"variant_id": v, "quantity": 1})
    page = client.get("/checkout").data.decode()
    assert "Shibe Express" in page and "DEV SAMPLE" not in page
    post(client, "/bag/add", {"variant_id": first_variant(app, "d-cap"), "quantity": 1})
    assert "need separate orders" in client.get("/checkout").data.decode()
    assert client.get("/bag").status_code == 200
    assert "Canada" in client.get("/shipping-returns").data.decode()


def test_sellers_cannot_touch_anyone_elses_delivery(app, house_tax):
    a, sa = _open_shop(app, OWNER, "Shop A")
    b, sb = _open_shop(app, OTHER, "Shop B")
    post(a, "/sell/shipping", {"kind": "zone", "name": "A-zone", "countries": "CA"})
    za = _row(app, "SELECT id FROM shipping_zones WHERE seller_id=?", sa)["id"]
    post(a, "/sell/shipping", {"kind": "rate", "zone_id": za, "name": "A-rate", "price": "1", "currency": "DOGE"})
    ra = _row(app, "SELECT id FROM shipping_rates WHERE zone_id=?", za)["id"]
    zh = _row(app, "SELECT id FROM shipping_zones WHERE seller_id IS NULL")["id"]
    th = _row(app, "SELECT id FROM tax_rates WHERE seller_id IS NULL")["id"]
    assert b"A-zone" not in b.get("/sell/shipping").data and b"HOUSE" not in b.get("/sell/taxes").data
    before = _row(app, "SELECT COUNT(*) n FROM shipping_rates")["n"]
    for zone in (za, zh):
        post(b, "/sell/shipping", {"kind": "rate", "zone_id": zone, "name": "x", "price": "0", "currency": "DOGE"})
        post(b, "/sell/shipping", {"kind": "delete_zone", "id": zone})
    post(b, "/sell/shipping", {"kind": "toggle_rate", "id": ra})
    post(b, "/sell/taxes", {"kind": "toggle", "id": th})
    assert _row(app, "SELECT COUNT(*) n FROM shipping_rates")["n"] == before
    assert _row(app, "SELECT COUNT(*) n FROM shipping_zones WHERE id IN (?,?)", za, zh)["n"] == 2
    assert _row(app, "SELECT is_active FROM shipping_rates WHERE id=?", ra)["is_active"] == 1
    assert _row(app, "SELECT is_active FROM tax_rates WHERE id=?", th)["is_active"] == 1
    cust, _ = _wallet_client(app, 0xC057)
    assert cust.get("/sell/shipping").status_code == 403 and cust.get("/sell/taxes").status_code == 403


@pytest.mark.parametrize("form", [
    {"kind": "rate", "price": "abc"}, {"kind": "rate", "price": "-1"}, {"kind": "rate", "price": "inf"}, {"kind": "rate", "price": "nan"},
    {"kind": "rate", "price": "9" * 30}, {"kind": "zone", "countries": "Canada"}, {"kind": "zone", "countries": "CA,*"}, {"kind": "x"}])
def test_bad_shipping_input_is_refused(app, form):
    c, sid = _open_shop(app, OWNER, "Shop A")
    post(c, "/sell/shipping", {"kind": "zone", "name": "Z", "countries": "CA"})
    zid = _row(app, "SELECT id FROM shipping_zones WHERE seller_id=?", sid)["id"]
    assert post(c, "/sell/shipping", dict({"zone_id": zid, "name": "r", "currency": "DOGE"}, **form)).status_code == 302
    assert not _row(app, "SELECT 1 FROM shipping_rates WHERE zone_id=?", zid)
    assert _row(app, "SELECT COUNT(*) n FROM shipping_zones WHERE seller_id=?", sid)["n"] == 1


@pytest.mark.parametrize("pct", ["abc", "-1", "101", "nan", "inf", ""])
def test_bad_tax_is_refused(app, pct):
    c, sid = _open_shop(app, OWNER, "Shop A")
    assert post(c, "/sell/taxes", {"country": "CA", "name": "T", "rate_percent": pct}).status_code == 302
    assert not _row(app, "SELECT 1 FROM tax_rates WHERE seller_id=?", sid)


# ---------------- ShopBuilder ----------------
def test_open_my_shop_from_shopbuilder(app, client):
    link = f"/sell/?enterprise={BIZ}"
    page = client.get(link).data.decode()                                    # signed out: sign in, then come back here
    assert f"next=/sell/?enterprise%3D{BIZ}" in page or f"next=/sell/?enterprise={BIZ}" in page
    c, addr = _wallet_client(app, OWNER)
    _business(app, addr)
    page = c.get(link).data.decode()
    assert "Open a shop for Boss Bites" in page and 'value="Boss Bites"' in page
    message = _approve_in_wallet(c, post(c, "/sell/apply", {"business": "Boss Bites", "enterprise": BIZ}), OWNER)
    assert BIZ in message and '"shopbuilder_business":"Boss Bites"' in message
    s = _row(app, "SELECT * FROM sellers WHERE name='Boss Bites'")
    assert s["enterprise_id"] == BIZ and s["status"] == "pending"
    assert client.get(f"/api/v1/shops/{BIZ}").get_json() == {"shop": {"enterprise_id": BIZ, "status": "pending"}}

    admin, _ = _make_admin(app, 0xAD)
    assert BIZ in admin.get("/admin/approvals").data.decode()
    _approve_in_wallet(admin, post(admin, "/admin/approvals/decide", {"target": "seller", "id": s["id"], "decision": "approve"}), 0xAD)
    _product(app, s["id"], "poutine")
    shop = client.get(f"/api/v1/shops/{BIZ}").get_json()["shop"]
    assert shop["status"] == "approved" and shop["url"].endswith("/sellers/boss-bites")
    assert [(p["slug"], p["price_text"]) for p in shop["products"]] == [("poutine", "Ð 50")]
    assert shop["products"][0]["image"].startswith("http://localhost/static/")
    assert [p["slug"] for p in client.get("/api/v1/products?seller=boss-bites").get_json()["products"]] == ["poutine"]
    assert client.get("/api/v1/products?seller=nope").status_code == 404
    assert client.get("/api/v1/shops/de_" + "00" * 16).status_code == 404


@pytest.mark.parametrize("setup,words", [
    (lambda app, a: None, "doesn&#39;t control"),
    (lambda app, a: _business(app, a, status="ARCHIVED"), "doesn&#39;t control"),
    (lambda app, a: _business(app, a, dogenterprise_nft_id=None), "Mint the DogEnterprise NFT"),
    (lambda app, a: app.config["SHOPBUILDER_FAKE"].update(down=True), "can&#39;t be reached")])
def test_business_must_be_controlled_and_minted(app, setup, words):
    c, addr = _wallet_client(app, OWNER)
    setup(app, addr)
    assert words in c.get(f"/sell/?enterprise={BIZ}").data.decode()
    r = post(c, "/sell/apply", {"business": "Boss Bites", "enterprise": BIZ})
    assert r.headers["Location"] == "/sell/" and not _row(app, "SELECT 1 FROM wallet_actions")


def test_business_is_checked_again_when_signed_and_has_one_shop(app):
    c, addr = _wallet_client(app, OWNER)
    _business(app, addr)
    r = post(c, "/sell/apply", {"business": "Boss Bites", "enterprise": BIZ})
    app.config["SHOPBUILDER_FAKE"].clear()
    _approve_in_wallet(c, r, OWNER, ok=False)
    assert not _row(app, "SELECT 1 FROM sellers WHERE name='Boss Bites'")

    _business(app, addr)
    _approve_in_wallet(c, post(c, "/sell/apply", {"business": "Boss Bites", "enterprise": BIZ}), OWNER)
    d, other = _wallet_client(app, OTHER)
    _business(app, other)
    _approve_in_wallet(d, post(d, "/sell/apply", {"business": "Copycat", "enterprise": BIZ}), OTHER, ok=False)
    assert not _row(app, "SELECT 1 FROM sellers WHERE name='Copycat'")


def test_open_shop_can_be_connected_later(app, client):
    c, sid = _open_shop(app, OWNER, "Shibe Roasters")
    from test_store import addr_of
    _business(app, addr_of(OWNER))
    assert "Connect this shop to Boss Bites" in c.get(f"/sell/?enterprise={BIZ}").data.decode()
    _approve_in_wallet(c, post(c, "/sell/link", {"enterprise": BIZ}), OWNER)
    assert _row(app, "SELECT enterprise_id e FROM sellers WHERE id=?", sid)["e"] == BIZ
    assert "Connect this shop" not in c.get(f"/sell/?enterprise={BIZ}").data.decode()
    assert client.get(f"/api/v1/shops/{BIZ}").get_json()["shop"]["name"] == "Shibe Roasters"


def test_shopbuilder_lookup_handles_bad_answers(app, monkeypatch):
    from store import shopbuilder
    app.config["SHOPBUILDER_FAKE"] = None

    class R:
        status_code = 200
        body = None

        def json(self):
            if self.body is None:
                raise ValueError("not json")
            return self.body
    r = R()
    monkeypatch.setattr(shopbuilder.requests, "get", lambda *a, **k: r)
    with app.app_context():
        for body in (None, {}, [], {"enterprises": "x"}):
            r.body = body
            with pytest.raises(shopbuilder.ShopBuilderError, match="can't be reached"):
                shopbuilder.business(BIZ, "D123")
        r.body = {"enterprises": [{"enterprise_id": BIZ, "name": "B", "status": "DRAFT", "dogenterprise_nft_id": "n"}]}
        assert shopbuilder.business(BIZ, "D123")["name"] == "B"
        with pytest.raises(shopbuilder.ShopBuilderError, match="isn't valid"):
            shopbuilder.business("../x", "D123")
