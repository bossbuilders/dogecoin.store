"""Dogecoin.Store application tests: pricing, checkout, non-custodial payments, auth, RBAC, admin, security."""
import io
import json
import re
import time

import pytest
from conftest import csrf, first_variant, order_state, pay_to, place_order, post, set_conf
from signer import address as addr_of
from signer import sign

from store import money
from store.doge import is_address, is_p2pkh, payment_uri


# ---------------- money & addresses ----------------
def test_money_is_integer_exact():
    assert money.parse_doge("12.5") == 1_250_000_000
    assert money.parse_doge("0.00000001") == 1
    with pytest.raises(ValueError):
        money.parse_doge("0.000000001")
    assert money.doge_exact(100_000_001) == "1.00000001"
    assert money.fiat_to_koinu(100, 250_000) == 400_000_000          # $1.00 at 0.25 $/DOGE = 4 DOGE
    assert money.fiat_to_koinu(1, 3_000_000) == 333_334             # rounds up: customer never underpays
    assert money.apply_bp(1_000_000_000, 975) == 97_500_000


def test_address_validation_and_uri():
    a = addr_of(12345)
    assert is_address(a) and is_p2pkh(a)
    assert not is_address(a[:-1] + ("1" if a[-1] != "1" else "2"))
    assert not is_address("1BoatSLRHtKNngkdXEeobR76b53LETtpyT")  # bitcoin address
    assert payment_uri(a, 150_000_123, "Dogecoin.Store", "Order DS-1") == \
        f"dogecoin:{a}?amount=1.50000123&label=Dogecoin.Store&message=Order%20DS-1"


# ---------------- storefront ----------------
def test_storefront_pages_render(client):
    for url in ("/", "/shop", "/shop?q=hoodie", "/new", "/featured", "/category/hoodies", "/collections", "/sellers",
                "/product/bossos-hoodie", "/bag", "/about", "/dogecoin-payments", "/shipping-returns", "/support",
                "/design-your-own", "/track", "/account/login", "/api/v1/products", "/healthz"):
        r = client.get(url)
        assert r.status_code == 200, url
    assert client.get("/product/does-not-exist").status_code == 404


def test_security_headers(client):
    r = client.get("/")
    assert "script-src 'self'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["X-Content-Type-Options"] == "nosniff"


def test_csrf_required_on_posts(client, app):
    vid = first_variant(app, "d-cap")
    assert client.post("/bag/add", data={"variant_id": vid}).status_code == 400
    assert post(client, "/bag/add", {"variant_id": vid}).status_code == 302


# ---------------- pricing ----------------
def test_quote_itemizes_fee_and_converts_cad(app):
    with app.app_context():
        from store import catalog, pricing, settings
        cap = catalog.variants(catalog.product(slug="d-cap")["id"])[0]["id"]
        hoodie = catalog.variants(catalog.product(slug="bossos-hoodie")["id"])[0]["id"]
        q = pricing.quote([{"variant_id": cap, "quantity": 2}, {"variant_id": hoodie, "quantity": 1}], "CA", "QC")
        # Cap 0 DOGE; hoodie CA$79.00 at dev rate 0.25 CAD/DOGE = 316 DOGE; 1 DOGE ecosystem fee
        assert q.subtotal_koinu == 316 * money.KOINU
        assert q.fee_koinu == 1 * money.KOINU
        assert q.total_koinu == q.subtotal_koinu + q.shipping_koinu + q.tax_koinu + q.fee_koinu
        assert q.fx["currency"] == "CAD" and q.fx["source"].startswith("dev-sample")
        settings.set_value("ecosystem_fee_koinu", 0)
        assert pricing.quote([{"variant_id": cap, "quantity": 1}], "CA").fee_koinu == 0


def test_tax_applies_by_region(app):
    with app.app_context():
        from store import catalog, pricing
        from store.db import execute
        execute("INSERT INTO tax_rates(country, region, name, rate_bp) VALUES ('CA','QC','QST',975)")
        hoodie = catalog.variants(catalog.product(slug="bossos-hoodie")["id"])[0]["id"]
        qc = pricing.quote([{"variant_id": hoodie, "quantity": 1}], "CA", "QC")
        on = pricing.quote([{"variant_id": hoodie, "quantity": 1}], "CA", "ON")
        assert qc.tax_koinu == money.apply_bp(qc.subtotal_koinu + qc.shipping_koinu, 975) and on.tax_koinu == 0


def test_stale_or_missing_rate_blocks_fiat_items(app):
    with app.app_context():
        from store import catalog, pricing
        from store.db import execute
        execute("DELETE FROM fx_rates")
        hoodie = catalog.variants(catalog.product(slug="bossos-hoodie")["id"])[0]["id"]
        with pytest.raises(pricing.PricingError):
            pricing.quote([{"variant_id": hoodie, "quantity": 1}])


def test_no_shipping_rate_for_country(app):
    with app.app_context():
        from store import catalog, pricing
        from store.db import execute
        execute("DELETE FROM shipping_zones WHERE countries='*'")
        cap = catalog.variants(catalog.product(slug="d-cap")["id"])[0]["id"]
        with pytest.raises(pricing.PricingError):
            pricing.quote([{"variant_id": cap, "quantity": 1}], "JP")


def test_client_cannot_set_prices(client, app):
    """Extra form fields like price/total are ignored; totals come from the database."""
    vid = first_variant(app, "d-cap")
    post(client, "/bag/add", {"variant_id": vid, "quantity": 1, "price": "0", "total_koinu": "1"})
    r = post(client, "/checkout", {"place": "1", "email": "a@b.co", "name": "A", "line1": "1", "city": "X", "country": "CA",
                                   "total_koinu": "1", "ecosystem_fee_koinu": "0"})
    o, pr = order_state(app, r.headers["Location"].rsplit("/", 1)[-1])
    assert o["ecosystem_fee_koinu"] == money.KOINU and o["total_koinu"] == money.KOINU


# ---------------- payments ----------------
def test_full_payment_flow_confirms_order(client, app):
    token = place_order(app, client)
    o, pr = order_state(app, token)
    assert o["status"] == "pending_payment" and pr["status"] == "awaiting"
    assert 1 <= pr["match_code_koinu"] <= 99_999 and pr["amount_koinu"] == o["total_koinu"] + pr["match_code_koinu"]
    assert pr["op_return_text"].startswith("BUY|H:") and len(pr["op_return_text"]) == 70
    assert client.get(f"/pay/{token}").status_code == 200

    pay_to(app, pr["address"], pr["amount_koinu"], conf=0, seen_at=int(time.time()))
    d = post(client, f"/pay/{token}/check").get_json()
    assert d["payment_status"] == "seen" and d["order_status"] == "pending_payment"

    set_conf(app, pr["address"], "ab" * 32, 6)
    d = post(client, f"/pay/{token}/check").get_json()
    assert d["payment_status"] == "confirmed" and d["order_status"] == "paid"
    assert client.get(f"/orders/{token}").status_code == 200


def test_wrong_amount_does_not_pay(client, app):
    token = place_order(app, client)
    o, pr = order_state(app, token)
    pay_to(app, pr["address"], pr["amount_koinu"] - 1, conf=10, seen_at=int(time.time()))
    d = post(client, f"/pay/{token}/check").get_json()
    assert d["payment_status"] == "awaiting" and d["order_status"] == "pending_payment"


def test_our_own_change_does_not_pay_an_order(client, app):
    token = place_order(app, client)
    o, pr = order_state(app, token)
    app.config.setdefault("FAKE_CHAIN", {}).setdefault(pr["address"], []).append(
        dict(txid="ce" * 32, vout=1, value_koinu=pr["amount_koinu"], confirmations=10, seen_at=int(time.time()), from_self=True))
    d = post(client, f"/pay/{token}/check").get_json()
    assert d["payment_status"] == "awaiting" and d["order_status"] == "pending_payment"
    pay_to(app, pr["address"], pr["amount_koinu"], conf=10, seen_at=int(time.time()))      # the customer's own still does
    assert post(client, f"/pay/{token}/check").get_json()["payment_status"] == "confirmed"


def test_one_output_can_never_pay_two_orders(client, app):
    t1 = place_order(app, client)
    _, pr1 = order_state(app, t1)
    t2 = place_order(app, client)
    _, pr2 = order_state(app, t2)
    assert pr1["amount_koinu"] != pr2["amount_koinu"]           # unique open amounts per address
    pay_to(app, pr1["address"], pr1["amount_koinu"], txid="cd" * 32, conf=10, seen_at=int(time.time()))
    with app.app_context():
        from store import payments
        from store.chain import Output
        payments.check(pr1["id"])
        # Even if an attacker crafts outputs claiming the same txid:vout for order 2, it's rejected.
        fake = [Output("cd" * 32, 0, pr2["amount_koinu"], 10, int(time.time()))]
        r = payments.check(pr2["id"], outputs=fake, source="test")
        assert r["status"] == "awaiting"


def test_expiry_then_late_payment_goes_to_review(client, app):
    token = place_order(app, client)
    o, pr = order_state(app, token)
    with app.app_context():
        from store.db import execute
        execute("UPDATE payment_requests SET expires_at=?, created_at=? WHERE id=?", (int(time.time()) - 5, int(time.time()) - 1300, pr["id"]))
        from store import catalog
        v_before = catalog.variant(first_variant(app, "d-cap"))["inventory"]
    d = post(client, f"/pay/{token}/check").get_json()
    assert d["payment_status"] == "expired" and d["order_status"] == "expired"
    with app.app_context():
        from store import catalog
        assert catalog.variant(first_variant(app, "d-cap"))["inventory"] == v_before + 1   # stock released
    pay_to(app, pr["address"], pr["amount_koinu"], conf=3, seen_at=int(time.time()))
    d = post(client, f"/pay/{token}/check").get_json()
    assert d["payment_status"] == "late" and d["order_status"] == "needs_review"


def test_chain_outage_is_reported_not_guessed(client, app):
    token = place_order(app, client)
    app.config["FAKE_CHAIN_DOWN"] = True
    d = post(client, f"/pay/{token}/check").get_json()
    assert d["chain_ok"] is False and d["payment_status"] == "awaiting"


def test_inventory_reserved_and_sold_out(client, app):
    with app.app_context():
        from store.db import execute
        execute("UPDATE product_variants SET inventory=1 WHERE id=?", (first_variant(app, "d-cap"),))
    place_order(app, client)
    vid = first_variant(app, "d-cap")
    post(client, "/bag/add", {"variant_id": vid, "quantity": 1})
    r = post(client, "/checkout", {"place": "1", "email": "x@y.co", "name": "X", "line1": "1", "city": "C", "country": "CA"})
    assert r.status_code == 200 and b"sold" in r.data.lower() or b"left" in r.data.lower()


def test_checkout_blocked_without_receiving_address(client, app):
    with app.app_context():
        from store import settings
        settings.set_value("receiving_address", "")
    vid = first_variant(app, "d-cap")
    post(client, "/bag/add", {"variant_id": vid})
    r = post(client, "/checkout", {"place": "1", "email": "x@y.co", "name": "X", "line1": "1", "city": "C", "country": "CA"})
    assert r.status_code == 200 and b"payments aren" in r.data.lower()


def test_guest_tracking(client, app):
    token = place_order(app, client)
    o, _ = order_state(app, token)
    r = post(client, "/track", {"number": o["number"], "email": "buyer@example.com"})
    assert r.status_code == 302 and token in r.headers["Location"]
    assert post(client, "/track", {"number": o["number"], "email": "other@example.com"}).status_code == 200


def test_api_order_status(client, app):
    token = place_order(app, client)
    d = client.get(f"/api/v1/orders/{token}").get_json()
    assert d["status"] == "pending_payment" and d["payment"]["proof"].startswith("BUY|H:")
    assert client.get("/api/v1/orders/not-a-token").status_code == 404


# ---------------- accounts & wallet sign-in ----------------
def test_register_login_logout(client):
    r = post(client, "/account/register", {"email": "new@example.com", "password": "correct horse battery", "name": "New"})
    assert r.status_code == 302
    assert client.get("/account/").status_code == 200
    post(client, "/account/logout")
    assert client.get("/account/").status_code == 302
    assert post(client, "/account/login", {"email": "new@example.com", "password": "wrong password!"}).status_code == 200
    assert post(client, "/account/login", {"email": "new@example.com", "password": "correct horse battery"}).status_code == 302


def test_short_password_rejected(client):
    r = post(client, "/account/register", {"email": "s@example.com", "password": "short"})
    assert r.status_code == 200 and b"10 characters" in r.data


def _wallet_login(client, priv):
    a = addr_of(priv)
    r = post(client, "/account/wallet/challenge", {"address": a, "purpose": "login"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/account/wallet/pending")
    html = client.get("/account/wallet/pending").data.decode()
    import html as h
    import re
    msg = h.unescape(re.search(r'<pre class="msg" id="msg">(.*?)</pre>', html, re.S).group(1))
    nonce = re.search(r'name="nonce" value="([0-9a-f]+)"', html).group(1)
    return a, msg, nonce


def approve_request(html):
    """What the page's "Approve in OG Wallet" link hands to OG Wallet."""
    import base64
    import json
    import re
    url, raw = re.search(r'href="(https://bossbuilders\.ca/wallet/approve)#r=([\w-]+)"', html).groups()
    return json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))


def test_wallet_sign_in_with_real_signature(client):
    a, msg, nonce = _wallet_login(client, 0xC0FFEE)
    assert msg.startswith("DOGE-ACTION:v1\n") and '"action":"store.auth.login"' in msg
    bad = post(client, "/account/wallet/verify", {"nonce": nonce, "signature": sign(0xBEEF, msg)})
    assert bad.status_code == 200 and b"doesn" in bad.data
    ok = post(client, "/account/wallet/verify", {"nonce": nonce, "signature": sign(0xC0FFEE, msg)})
    assert ok.status_code == 302
    page = client.get("/account/").data.decode()
    assert a in page and "Connected" in page
    # Replay of the same challenge is refused.
    post(client, "/account/logout")
    replay = post(client, "/account/wallet/verify", {"nonce": nonce, "signature": sign(0xC0FFEE, msg)})
    assert replay.status_code == 302 and client.get("/account/").status_code == 302


def test_og_wallet_gets_the_message_and_the_way_back(client):
    a, msg, nonce = _wallet_login(client, 0xFACE)
    page = client.get("/account/wallet/pending").data.decode()
    assert approve_request(page) == {"message": msg, "return_url": "http://localhost/account/wallet/pending"}
    assert "js/wallet.js" in page and 'id="ogw-note"' in page


def test_og_wallet_return_page_is_https_in_production(app):
    app.config["SESSION_COOKIE_SECURE"] = True
    with app.test_request_context("/"):
        from store import ogwallet
        assert ogwallet.return_page("account.wallet_pending") == "https://localhost/account/wallet/pending"


def test_wallet_challenge_bound_to_browser_session(app, client):
    a, msg, nonce = _wallet_login(client, 0xFACE)
    other = app.test_client()
    assert post(other, "/account/wallet/verify", {"nonce": nonce, "signature": sign(0xFACE, msg)}).status_code == 302
    assert other.get("/account/").status_code == 302  # someone else's browser is not signed in


def test_open_redirect_blocked(client):
    post(client, "/account/register", {"email": "r@example.com", "password": "correct horse battery"})
    post(client, "/account/logout")
    r = post(client, "/account/login", {"email": "r@example.com", "password": "correct horse battery", "next": "//evil.example/x"})
    assert "evil" not in r.headers["Location"]


def test_login_rate_limited(client):
    codes = [post(client, "/account/login", {"email": "x@example.com", "password": "nope nope nope"}).status_code for _ in range(12)]
    assert 429 in codes


# ---------------- admin & RBAC ----------------
def _make_user(app, email, role):
    with app.app_context():
        from store.db import execute, now
        from store.security import hash_password
        execute("INSERT INTO users(email, password_hash, role, created_at) VALUES (?,?,?,?)",
                (email, hash_password("correct horse battery"), role, now()))


def _login(client, email):
    return post(client, "/account/login", {"email": email, "password": "correct horse battery"})


def test_rbac(client, app):
    _make_user(app, "cust@example.com", "customer")
    _make_user(app, "staff@example.com", "staff")
    _make_user(app, "boss@example.com", "admin")
    _login(client, "cust@example.com")
    assert client.get("/admin/").status_code == 403
    post(client, "/account/logout")
    _login(client, "staff@example.com")
    assert client.get("/admin/").status_code == 200 and client.get("/admin/orders").status_code == 200
    assert client.get("/admin/settings").status_code == 403
    post(client, "/account/logout")
    _login(client, "boss@example.com")
    for url in ("/admin/", "/admin/products", "/admin/products/new", "/admin/categories", "/admin/collections", "/admin/orders",
                "/admin/settings", "/admin/shipping", "/admin/taxes", "/admin/rates", "/admin/users", "/admin/sellers", "/admin/audit"):
        assert client.get(url).status_code == 200, url


def test_admin_settings_validated_and_audited(client, app):
    _make_user(app, "boss@example.com", "admin")
    _login(client, "boss@example.com")
    r = post(client, "/admin/settings", {"receiving_address": "not-an-address"}, follow_redirects=True)
    assert b"isn" in r.data
    good = addr_of(777)
    post(client, "/admin/settings", {"receiving_address": good, "ecosystem_fee_koinu": "2.5", "payment_window_minutes": "30",
                                     "checkout_enabled": "1"})
    with app.app_context():
        from store import settings
        from store.db import query
        assert settings.get("receiving_address") == good and settings.get("ecosystem_fee_koinu") == 250_000_000
        log = query("SELECT * FROM audit_log WHERE action='settings.update' ORDER BY id DESC", one=True)
        assert "ecosystem_fee_koinu" in log["detail"]


def test_admin_creates_category_and_product_without_code_changes(client, app):
    _make_user(app, "boss@example.com", "admin")
    _login(client, "boss@example.com")
    post(client, "/admin/categories", {"name": "Pet accessories"})
    with app.app_context():
        from store.db import query
        cid = query("SELECT id FROM categories WHERE slug='pet-accessories'", one=True)["id"]
    r = post(client, "/admin/products/new", {"title": "Ð Dog Collar", "price": "42", "price_currency": "DOGE",
                                             "category_id": cid, "status": "active", "requires_shipping": "1"})
    pid = int(r.headers["Location"].rsplit("/", 1)[-1])
    post(client, f"/admin/products/{pid}/variants", {"new_sizes": "S, M"})
    assert client.get("/category/pet-accessories").status_code == 200
    assert b"Dog Collar" in client.get("/product/d-dog-collar").data


def test_image_upload_is_sanitized(client, app):
    from PIL import Image
    _make_user(app, "boss@example.com", "admin")
    _login(client, "boss@example.com")
    pid = 1
    buf = io.BytesIO(); Image.new("RGB", (40, 30), "gold").save(buf, "PNG"); buf.seek(0)
    post(client, f"/admin/products/{pid}/images", {"image": (buf, "x.png"), "alt": "gold"}, content_type="multipart/form-data")
    with app.app_context():
        from store.db import query
        img = query("SELECT path FROM product_images WHERE product_id=? ORDER BY id DESC", (pid,), one=True)["path"]
    assert img.startswith("upload:") and img.endswith(".webp")
    assert client.get("/media/" + img.split(":", 1)[1]).status_code == 200
    bad = io.BytesIO(b"<?php echo 1; ?>")
    r = post(client, f"/admin/products/{pid}/images", {"image": (bad, "x.png")}, content_type="multipart/form-data", follow_redirects=True)
    assert b"isn" in r.data


def test_refund_flow_verified_on_chain(client, app):
    token = place_order(app, client)
    o, pr = order_state(app, token)
    pay_to(app, pr["address"], pr["amount_koinu"], conf=10, seen_at=int(time.time()))
    post(client, f"/pay/{token}/check")
    cust = addr_of(4242)
    post(client, f"/account/orders/{token}/refund", {"refund_address": cust, "reason": "Wrong size"})
    assert order_state(app, token)[0]["status"] == "refund_requested"
    _make_user(app, "boss@example.com", "admin")
    _login(client, "boss@example.com")
    with app.app_context():
        from store.db import query
        rid = query("SELECT id FROM refunds", one=True)["id"]
    post(client, f"/admin/refunds/{rid}", {"action": "approve", "amount": "1"})
    r = post(client, f"/admin/refunds/{rid}", {"action": "sent", "txid": "ef" * 32}, follow_redirects=True)
    assert b"doesn" in r.data                                        # not on chain yet → refused
    pay_to(app, cust, money.KOINU, txid="ef" * 32, conf=1)
    post(client, f"/admin/refunds/{rid}", {"action": "sent", "txid": "ef" * 32})
    assert order_state(app, token)[0]["status"] == "refunded"


def test_seed_refuses_production(app):
    from click.testing import CliRunner
    app.config["ENV"] = "production"
    res = CliRunner().invoke(app.cli, ["seed-dev"])
    assert res.exit_code != 0


def test_bag_survives_sign_in(client, app):
    post(client, "/account/register", {"email": "bag@example.com", "password": "correct horse battery"})
    post(client, "/account/logout")
    post(client, "/bag/add", {"variant_id": first_variant(app, "d-cap")})
    _login(client, "bag@example.com")
    with client.session_transaction() as s:
        assert s.get("cart") and s.get("uid")


# ---------------- wallet-first accounts (no email required) ----------------
def test_login_page_is_wallet_first(client):
    html = client.get("/account/login").data.decode()
    assert html.index("Continue with wallet") < html.index("Sign in with email")
    _wallet_login(client, 0xA11CE)
    page = client.get("/account/wallet/pending").data
    assert b"Approve in OG Wallet" in page and b"data-copy=" in page


def test_grant_admin_by_wallet_then_sign_in(app, client):
    a = addr_of(0xB055)
    res = app.test_cli_runner().invoke(args=["grant-admin", a])
    assert res.exit_code == 0, res.output
    a2, msg, nonce = _wallet_login(client, 0xB055)
    r = post(client, "/account/wallet/verify", {"nonce": nonce, "signature": sign(0xB055, msg)})
    assert r.status_code == 302 and "/admin" in r.headers["Location"]
    assert client.get("/admin/settings").status_code == 200
    with app.app_context():
        from store.db import query
        u = query("SELECT * FROM users WHERE wallet_address=?", (a,), one=True)
        assert u["email"] is None and u["password_hash"] is None and u["role"] == "admin"
    bad = app.test_cli_runner().invoke(args=["grant-admin", "nobody@example.com"])
    assert bad.exit_code != 0


def test_wallet_user_checks_out_without_email(app, client):
    _, msg, nonce = _wallet_login(client, 0xD06E)
    post(client, "/account/wallet/verify", {"nonce": nonce, "signature": sign(0xD06E, msg)})
    vid = first_variant(app, "d-cap")
    post(client, "/bag/add", {"variant_id": vid, "quantity": 1})
    r = post(client, "/checkout", {"place": "1", "email": "", "name": "Boss", "line1": "1 Rue", "city": "Montréal",
                                   "region": "QC", "postal_code": "H2X 1Y4", "country": "CA"})
    assert r.status_code == 302, r.data[:1500]


def test_guest_still_needs_email(app, client):
    vid = first_variant(app, "d-cap")
    post(client, "/bag/add", {"variant_id": vid, "quantity": 1})
    r = post(client, "/checkout", {"place": "1", "email": "", "name": "Guest", "line1": "1 Rue", "city": "Montréal",
                                   "region": "QC", "postal_code": "H2X 1Y4", "country": "CA"})
    assert r.status_code == 200 and b"sign in with your wallet" in r.data


# ---------------- tip jar ----------------
TIP_ADDR = None


def _tip_setup(app):
    a = addr_of(0x7177)
    with app.app_context():
        from store import settings
        settings.set_value("tip_address", a)
    return a


def test_tip_jar_hidden_until_configured(client):
    assert b"opens soon" in client.get("/tip/").data
    assert post(client, "/tip/", {"amount": "10"}).status_code == 404


def test_named_tip_matches_and_shows_on_wall(app, client):
    a = _tip_setup(app)
    page = client.get("/tip/").data.decode()
    assert "Drop a coin in the jar" in page and a in page
    r = post(client, "/tip/", {"amount": "42", "name": "Shibe <b>", "note": "much wow"})
    assert r.status_code == 302
    token = r.headers["Location"].rsplit("/", 1)[-1]
    with app.app_context():
        from store import tips
        it = tips.intent(token)
    assert 42 * 10**8 < it["amount_koinu"] < 42 * 10**8 + 10**5
    pay = client.get(f"/tip/{token}").data.decode()
    assert "dogecoin:" + a in pay
    assert post(client, f"/tip/{token}/check").get_json()["state"] == "waiting"
    # The exact amount arrives -> named tip; a random amount -> anonymous; change from self -> ignored
    pay_to(app, a, it["amount_koinu"], txid="11" * 32, seen_at=it["created_at"] + 5)
    pay_to(app, a, 7 * 10**8, txid="22" * 32, seen_at=it["created_at"] + 6)
    app.config["FAKE_CHAIN"][a].append(dict(txid="33" * 32, vout=1, value_koinu=99 * 10**8, confirmations=3,
                                            seen_at=it["created_at"] + 7, from_self=True))
    with app.app_context():
        from store.db import execute
        execute("DELETE FROM tip_sync")
    j = post(client, f"/tip/{token}/check").get_json()
    assert j["state"] == "received" and j["txid"] == "11" * 32
    feed = client.get("/tip/feed.json").get_json()
    assert feed["count"] == 2 and feed["total"] == "49"
    names = {t["name"] for t in feed["tips"]}
    assert names == {"Shibe <b>", ""}
    assert len(feed["coins"]) == 2 and all(60 < c["x"] < 300 for c in feed["coins"])
    wall = client.get("/tip/").data.decode()
    assert "Shibe &lt;b&gt;" in wall and "Shibe <b>" not in wall and "much wow" in wall
    # Same tx twice never double counts
    with app.app_context():
        from store import tips
        from store.db import execute
        execute("DELETE FROM tip_sync")
        assert tips.sync() == 0


def test_tip_amount_limits(app, client):
    _tip_setup(app)
    assert post(client, "/tip/", {"amount": "0.5"}).status_code == 400
    assert post(client, "/tip/", {"amount": "abc"}).status_code == 400


def test_admin_can_hide_tip_and_tip_address_must_differ(app, client):
    a = _tip_setup(app)
    pay_to(app, a, 5 * 10**8, txid="44" * 32, seen_at=1)
    _make_user(app, "boss@example.com", "admin")
    _login(client, "boss@example.com")
    with app.app_context():
        from store import tips
        tips.sync(force=True)
        from store.db import execute, query
        execute("UPDATE tips SET name='rude', note='rude note'")
        tid = query("SELECT id FROM tips", one=True)["id"]
    assert client.get("/admin/tips").status_code == 200
    post(client, "/admin/tips", {"tip_id": tid, "hide": "1"})
    feed = client.get("/tip/feed.json").get_json()
    assert feed["tips"][0]["name"] == "" and feed["tips"][0]["note"] == "" and feed["count"] == 1
    with app.app_context():
        from store import settings
        settings.set_value("receiving_address", addr_of(0x1111))
    r = post(client, "/admin/settings", {"tip_address": addr_of(0x1111)}, follow_redirects=True)
    assert b"separate address for tips" in r.data


# ---------------- marketplace, approvals and ads (all signed through OG Wallet To Sign) ----------------
def _wallet_client(app, priv):
    c = app.test_client()
    a, msg, nonce = _wallet_login(c, priv)
    assert post(c, "/account/wallet/verify", {"nonce": nonce, "signature": sign(priv, msg)}).status_code == 302
    return c, a


def _approve_in_wallet(client, resp, priv, ok=True):
    """Follow a redirect to /act/<token>, sign what the page hands to OG Wallet, and come back. Returns the message."""
    assert resp.status_code == 302 and "/act/" in resp.headers["Location"], resp.headers.get("Location")
    url = resp.headers["Location"]
    req = approve_request(client.get(url).data.decode())
    assert req["return_url"].endswith(url)
    r = post(client, url + "/verify", {"signature": sign(priv, req["message"])})
    assert r.status_code == (302 if ok else 400), r.data[:3000]
    return req["message"]


def _png(w=1200, h=300, color=(245, 194, 66)):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (w, h), color).save(b, "PNG")
    b.seek(0)
    return b


def _make_admin(app, priv):
    a = addr_of(priv)
    assert app.test_cli_runner().invoke(args=["grant-admin", a]).exit_code == 0
    return _wallet_client(app, priv)


def test_seller_apply_approve_and_scoped_products(app, client):
    seller_c, saddr = _wallet_client(app, 0x5E11)
    assert b"Sign application in OG Wallet" in seller_c.get("/sell/").data
    r = post(seller_c, "/sell/apply", {"business": "Shibe Roasters", "description": "Coffee paid in Ð", "website": "https://shibe.example"})
    message = _approve_in_wallet(seller_c, r, 0x5E11)
    assert '"action":"store.seller.apply"' in message and "Shibe Roasters" in message
    assert b"Application received" in seller_c.get("/sell/").data
    assert seller_c.get("/admin/products").status_code == 403  # not approved yet

    admin_c, _ = _make_admin(app, 0xAD)
    page = admin_c.get("/admin/approvals").data.decode()
    assert "Shibe Roasters" in page
    with app.app_context():
        from store.db import query
        sid = query("SELECT id FROM sellers WHERE name='Shibe Roasters'", one=True)["id"]
    r = post(admin_c, "/admin/approvals/decide", {"target": "seller", "id": sid, "decision": "approve", "note": "welcome"})
    message = _approve_in_wallet(admin_c, r, 0xAD)
    assert '"decision":"approve"' in message
    with app.app_context():
        from store.db import query
        assert query("SELECT status FROM sellers WHERE id=?", (sid,), one=True)["status"] == "approved"
        assert query("SELECT role FROM users WHERE wallet_address=?", (saddr,), one=True)["role"] == "merchant"

    # Merchant: own products only, can't self-publish or feature, no admin areas
    r = post(seller_c, "/admin/products/new", {"title": "Doge Roast", "price": "50", "price_currency": "DOGE",
                                               "status": "active", "is_featured": "1", "seller_id": "1"})
    assert r.status_code == 302
    with app.app_context():
        from store.db import query
        p = query("SELECT * FROM products WHERE title='Doge Roast'", one=True)
        house = query("SELECT id FROM products WHERE seller_id IS NULL OR seller_id!=? LIMIT 1", (sid,), one=True)["id"]
    assert p["seller_id"] == sid and p["status"] == "draft" and p["is_featured"] == 0
    assert seller_c.get(f"/admin/products/{house}").status_code == 404
    assert "Doge Roast" in seller_c.get("/admin/products").data.decode()
    assert seller_c.get("/admin/settings").status_code == 403 and seller_c.get("/admin/").status_code == 403
    post(seller_c, f"/admin/products/{p['id']}", {"title": "Doge Roast", "price": "50", "price_currency": "DOGE",
                                                  "status": "draft", "submit_review": "1"})
    r = post(admin_c, "/admin/approvals/decide", {"target": "product", "id": p["id"], "decision": "approve"})
    _approve_in_wallet(admin_c, r, 0xAD)
    with app.app_context():
        from store.db import query
        assert query("SELECT status FROM products WHERE id=?", (p["id"],), one=True)["status"] == "active"
    # Customers can't decide anything
    cust_c, _ = _wallet_client(app, 0xC057)
    assert post(cust_c, "/admin/approvals/decide", {"target": "seller", "id": sid, "decision": "approve"}).status_code == 403


def test_action_needs_matching_signature_and_owner(app, client):
    c, a = _wallet_client(app, 0x5E12)
    r = post(c, "/sell/apply", {"business": "Wow Co"})
    token = r.headers["Location"].rsplit("/", 1)[-1]
    message = approve_request(c.get(f"/act/{token}").data.decode())["message"]
    assert post(c, f"/act/{token}/verify", {"signature": sign(0xBAD, message)}).status_code == 400
    other, _ = _wallet_client(app, 0x5E13)
    assert other.get(f"/act/{token}").status_code == 404
    with app.app_context():
        from store.db import query
        assert not query("SELECT 1 FROM sellers WHERE name='Wow Co'", one=True)


def test_ad_booking_payment_approval_and_creative_update(app, client):
    with app.app_context():
        from store import settings
        settings.set_value("ads_address", addr_of(0xAD5))
    assert b"Your ad here" in client.get("/").data
    adv_c, adv = _wallet_client(app, 0xADE)
    r = adv_c.post("/advertise/", data={"_csrf": csrf(adv_c), "slot_id": "1", "weeks": "2", "title": "Much Coffee",
                                        "link": "https://shibe.example", "alt": "Gold coffee banner",
                                        "image": (_png(), "banner.png")}, content_type="multipart/form-data")
    message = _approve_in_wallet(adv_c, r, 0xADE)
    assert '"action":"store.ad.book"' in message and "Much Coffee" in message
    with app.app_context():
        from store.db import query
        ad = query("SELECT * FROM ads", one=True)
    assert ad["status"] == "awaiting_payment" and 1000 * 10**8 < ad["pay_amount_koinu"] < 1000 * 10**8 + 10**5
    assert "dogecoin:" + addr_of(0xAD5) in adv_c.get(f"/advertise/{ad['id']}").data.decode()
    pay_to(app, addr_of(0xAD5), ad["pay_amount_koinu"], txid="aa" * 32, seen_at=ad["created_at"] + 30, conf=2)
    assert post(adv_c, f"/advertise/{ad['id']}/check").get_json()["state"] == "in_review"
    assert b"Much Coffee" not in client.get("/").data  # not live before approval

    admin_c, _ = _make_admin(app, 0xAD)
    r = post(admin_c, "/admin/approvals/decide", {"target": "ad", "id": ad["id"], "decision": "approve"})
    _approve_in_wallet(admin_c, r, 0xAD)
    home = client.get("/").data.decode()
    assert "Sponsored" in home and 'rel="sponsored noopener"' in home and "https://shibe.example" in home

    # New image: waits for approval while the old one stays live
    with app.app_context():
        from store.db import query
        old_img = query("SELECT image_path FROM ads WHERE id=?", (ad["id"],), one=True)["image_path"]
    r = adv_c.post(f"/advertise/{ad['id']}/creative", data={"_csrf": csrf(adv_c), "title": "More Coffee",
                   "link": "https://shibe.example/new", "alt": "New banner", "image": (_png(color=(10, 10, 10)), "b2.png")},
                   content_type="multipart/form-data")
    _approve_in_wallet(adv_c, r, 0xADE)
    assert "https://shibe.example/new" not in client.get("/").data.decode()
    r = post(admin_c, "/admin/approvals/decide", {"target": "ad_creative", "id": ad["id"], "decision": "approve"})
    _approve_in_wallet(admin_c, r, 0xAD)
    with app.app_context():
        from store.db import query
        row = query("SELECT * FROM ads WHERE id=?", (ad["id"],), one=True)
    assert row["image_path"] != old_img and row["pending_image_path"] is None
    assert "https://shibe.example/new" in client.get("/").data.decode()
    # Another wallet can't see or change it
    other, _ = _wallet_client(app, 0x0123)
    assert other.get(f"/advertise/{ad['id']}").status_code == 404


def test_ads_address_must_be_separate(app, client):
    admin_c, _ = _make_admin(app, 0xAD)
    with app.app_context():
        from store import settings
        settings.set_value("receiving_address", addr_of(0x1111))
    r = post(admin_c, "/admin/settings", {"ads_address": addr_of(0x1111)}, follow_redirects=True)
    assert b"separate from the order and tip" in r.data


# ---------------- ÐTag v2: % groups, share links, earnings, payouts ----------------
def _mark_paid(app, token):
    with app.app_context():
        from store import orders
        from store.db import get_db, transaction
        o = orders.by_token(token)
        con = get_db()
        with transaction(con):
            orders.set_status(o["id"], "paid", "test", con=con, force=True)
        return o


def _product_id(app, slug, price_doge=100):
    with app.app_context():
        from store.db import execute, query
        execute("UPDATE products SET price_minor=? WHERE slug=?", (price_doge * 10**8, slug))
        return query("SELECT id FROM products WHERE slug=?", (slug,), one=True)["id"]


def test_dtag_groups_share_links_earnings_and_payouts(app, client):
    admin_c, _ = _make_admin(app, 0xAD)
    pid = _product_id(app, "d-cap")
    member = addr_of(0xA111)
    # Groups without any addresses up front: a printer team (15%), open sharers (10%), invite-only ambassadors (20%)
    for g in ({"name": "Printer", "pct": "15", "kind": "team"}, {"name": "Anyone who shares", "pct": "10", "kind": "sharers"},
              {"name": "Ambassadors", "pct": "20", "kind": "sharers"}):
        post(admin_c, f"/admin/products/{pid}/splits", dict(g, action="add_group"))
    with app.app_context():
        from store import splits
        gs = {g["name"]: g for g in splits.groups(pid)}
    post(admin_c, f"/admin/products/{pid}/splits", {"action": "add_member", "group_id": gs["Ambassadors"]["id"], "address": member})
    assert b"add up to more than 100%" in post(admin_c, f"/admin/products/{pid}/splits",
        {"action": "add_group", "name": "Too much", "pct": "60", "kind": "team"}, follow_redirects=True).data

    # A regular sharer gets a link worth 10%; an ambassador's link is worth 20%
    sharer_c, sharer = _wallet_client(app, 0x5A1)
    page = sharer_c.get("/product/d-cap").data.decode()
    assert "Share it, earn 10%" in page
    link = re.search(r'data-copy="(http[^"]+ref=[^"]+)"', page).group(1)
    amb_c, _ = _wallet_client(app, 0xA111)
    assert "Share it, earn 20%" in amb_c.get("/product/d-cap").data.decode()
    assert "Sign in with OG Wallet to get your link" in client.get("/product/d-cap").data.decode()

    # A buyer arrives through the sharer's link and buys
    buyer = app.test_client()
    buyer.get("/product/d-cap?" + link.split("?", 1)[1])
    token = place_order(app, buyer)
    o = _mark_paid(app, token)
    with app.app_context():
        from store.db import query
        line = query("SELECT line_koinu FROM order_items WHERE order_id=?", (o["id"],), one=True)["line_koinu"]
        allocs = {a["group_name"]: a for a in query("SELECT * FROM split_allocations WHERE order_id=?", (o["id"],))}
    assert set(allocs) == {"Printer", "Anyone who shares"}  # ambassadors' 20% stays with the seller
    assert allocs["Anyone who shares"]["address"] == sharer and allocs["Anyone who shares"]["amount_koinu"] == line * 1000 // 10000
    assert allocs["Printer"]["address"] is None

    # Sharer sees it; printer share is held until someone is added
    earn = sharer_c.get("/account/earnings").data.decode()
    assert "Anyone who shares" in earn
    pay = admin_c.get("/admin/payouts").data.decode()
    assert "Waiting for members: Printer" in pay
    printer = addr_of(0x9817)
    post(admin_c, f"/admin/products/{pid}/splits", {"action": "add_member", "group_id": gs["Printer"]["id"], "address": printer, "label": "Print shop"})
    with app.app_context():
        from store import splits
        owed = {r["address"]: r["owed"] for r in splits.ledger(None)[0]}
    assert owed[printer] == line * 1500 // 10000 and owed[sharer] == line * 1000 // 10000

    # Payout: one transaction paying both, verified on chain
    pay_to(app, printer, owed[printer], txid="cd" * 32, conf=1)
    pay_to(app, sharer, owed[sharer], txid="cd" * 32, vout=1, conf=1)
    r = post(admin_c, "/admin/payouts", {"txid": "cd" * 32}, follow_redirects=True)
    assert b"Payout recorded for 2 address(es)" in r.data
    assert b"already recorded" in post(admin_c, "/admin/payouts", {"txid": "cd" * 32}, follow_redirects=True).data
    with app.app_context():
        from store import splits
        assert all(r["owed"] == 0 for r in splits.ledger(None)[0])

    # An ambassador's own sale through their link earns the ambassador rate
    amb_link = re.search(r'data-copy="(http[^"]+ref=[^"]+)"', amb_c.get("/product/d-cap").data.decode()).group(1)
    b2 = app.test_client()
    b2.get("/product/d-cap?" + amb_link.split("?", 1)[1])
    o2 = _mark_paid(app, place_order(app, b2))
    with app.app_context():
        from store.db import query
        names = {a["group_name"]: a["address"] for a in query("SELECT * FROM split_allocations WHERE order_id=?", (o2["id"],))}
    assert names == {"Printer": None, "Ambassadors": member}

    # Refunds void the split
    with app.app_context():
        from store import orders
        from store.db import get_db, query, transaction
        con = get_db()
        with transaction(con):
            orders.set_status(o2["id"], "refunded", "test", con=con, force=True)
        assert {a["status"] for a in query("SELECT status FROM split_allocations WHERE order_id=?", (o2["id"],))} == {"void"}


def test_no_referrer_means_seller_keeps_sharer_share_and_self_referral_ignored(app, client):
    admin_c, _ = _make_admin(app, 0xAD)
    pid = _product_id(app, "d-cap")
    post(admin_c, f"/admin/products/{pid}/splits", {"action": "add_group", "name": "Anyone who shares", "pct": "10", "kind": "sharers"})
    o = _mark_paid(app, place_order(app, app.test_client()))
    with app.app_context():
        from store.db import query
        assert not query("SELECT 1 FROM split_allocations WHERE order_id=?", (o["id"],), one=True)
    # Sharing your own link and buying yourself doesn't pay you
    me_c, _ = _wallet_client(app, 0x5E1F)
    link = re.search(r'data-copy="(http[^"]+ref=[^"]+)"', me_c.get("/product/d-cap").data.decode()).group(1)
    me_c.get("/product/d-cap?" + link.split("?", 1)[1])
    o2 = _mark_paid(app, place_order(app, me_c))
    with app.app_context():
        from store.db import query
        assert not query("SELECT 1 FROM split_allocations WHERE order_id=?", (o2["id"],), one=True)


def test_drip_launch_products_ship_as_drafts(app, client):
    with app.app_context():
        from store.db import query
        rows = {r["slug"]: r for r in query("SELECT * FROM products WHERE slug IN ('drip-launch-tee','drip-hoodie','drip-hat','drip-tuque')")}
        assert set(rows) == {"drip-launch-tee", "drip-hoodie", "drip-hat", "drip-tuque"}
        assert all(r["status"] == "draft" and r["price_currency"] == "CAD" and not r["is_sample"] for r in rows.values())
        n = query("SELECT COUNT(*) n FROM product_variants WHERE product_id=?", (rows["drip-launch-tee"]["id"],), one=True)["n"]
        assert n == 12
        assert query("SELECT bps FROM split_groups WHERE product_id=?", (rows["drip-hoodie"]["id"],), one=True)["bps"] == 1000
    assert client.get("/product/drip-hoodie").status_code == 404  # not public until published
    assert client.get("/static/img/products/drip/tuque-black.svg").status_code == 200


def test_admin_sets_platform_fees(client, app):
    _make_user(app, "boss@example.com", "admin")
    _login(client, "boss@example.com")
    page = client.get("/admin/settings").data.decode()
    assert "Platform fee address" in page and "Fees are off" in page and 'name="fee_city_doge" value="1"' in page
    assert b"must be a DOGE amount" in post(client, "/admin/settings", {"fee_city_doge": "lots"}, follow_redirects=True).data
    assert b"isn" in post(client, "/admin/settings", {"fee_address": "nope"}, follow_redirects=True).data
    post(client, "/admin/settings", {"fee_address": addr_of(778), "fee_city_doge": "2.5", "fee_place_doge": "0"})
    with app.app_context():
        from store import actionfees
        assert actionfees.required("city") == (250_000_000, addr_of(778))
        assert actionfees.required("place") is None and actionfees.required("build")[0] == 100_000_000
    assert addr_of(778) in client.get("/admin/settings").data.decode()


def test_legal_is_the_shared_bossbuilders_page(client):
    for path in ("/legal", "/terms", "/privacy"):
        r = client.get(path)
        assert r.status_code == 302 and r.headers["Location"] == "https://bossbuilders.ca/legal"
    assert b'href="/legal"' in client.get("/").data


def _terms_records(app, action):
    with app.app_context():
        from store.db import query
        return [json.loads(r["detail"]).get("terms") for r in query("SELECT detail FROM audit_log WHERE action=?", (action,))]


def test_checkout_needs_agreement_to_the_terms(app, client):
    post(client, "/bag/add", {"variant_id": first_variant(app, "d-cap"), "quantity": 1})
    form = {"place": "1", "email": "a@b.co", "name": "A", "line1": "1", "city": "X", "country": "CA"}
    r = post(client, "/checkout", dict(form, agree=""))
    assert r.status_code == 200 and b"Tick the box to agree" in r.data and b'/legal#fr' in r.data
    assert b"Tick the box" not in post(client, "/checkout", dict(form, agree="", place="0")).data    # Update totals
    assert _terms_records(app, "order.create") == []
    assert post(client, "/checkout", form).status_code == 302
    assert _terms_records(app, "order.create") == [True]


def test_sign_up_needs_agreement_to_the_terms(app, client):
    form = {"email": "t@example.com", "password": "correct horse battery"}
    assert b"Tick the box to agree" in post(client, "/account/register", dict(form, agree="")).data
    assert client.get("/account/").status_code == 302
    assert post(client, "/account/register", form).status_code == 302
    assert _terms_records(app, "auth.register") == [True]


def test_only_a_new_wallet_is_asked_to_agree(app, client):
    a = addr_of(0x7E55)
    ask = {"address": a, "purpose": "login", "agree": ""}
    r = post(client, "/account/wallet/challenge", ask)
    assert r.status_code == 200 and b"This wallet is new here" in r.data and a.encode() in r.data and b"Tick the box" not in r.data
    assert b"Tick the box" in post(client, "/account/wallet/challenge", dict(ask, asked="1")).data
    _, msg, nonce = _wallet_login(client, 0x7E55)
    assert post(client, "/account/wallet/verify", {"nonce": nonce, "signature": sign(0x7E55, msg)}).status_code == 302
    assert _terms_records(app, "auth.register") == [True]
    post(client, "/account/logout")
    assert post(client, "/account/wallet/challenge", ask).status_code == 302        # known wallet: straight to signing
