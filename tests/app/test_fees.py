"""The store fee always reaches the store's wallet, whoever made the sale."""
import pytest
from conftest import order_state, pay_to, place_order, post, set_conf

from store.dogecrypto import b58check
from store.money import KOINU

SELLER = b58check(b"\x1e" + b"\x07" * 20)


@pytest.fixture
def shop(app):
    """An approved outside seller with one 50 DOGE product."""
    with app.app_context():
        from store.db import execute, now
        t = now()
        sid = execute("INSERT INTO sellers(slug, name, receiving_address, status, created_at) VALUES ('roasters','Shibe Roasters',?,'approved',?)",
                      (SELLER, t)).lastrowid
        pid = execute("INSERT INTO products(slug, title, seller_id, price_currency, price_minor, status, created_at, updated_at)"
                      " VALUES ('doge-roast','Doge Roast',?,'DOGE',?,'active',?,?)", (sid, 50 * KOINU, t, t)).lastrowid
        execute("INSERT INTO product_variants(product_id, inventory) VALUES (?, 5)", (pid,))
        zid = execute("INSERT INTO shipping_zones(name, countries, seller_id) VALUES ('Everywhere','*',?)", (sid,)).lastrowid
        execute("INSERT INTO shipping_rates(zone_id, name, price_minor) VALUES (?,'Free',0)", (zid,))
    return {"seller": sid, "product": pid}


def fee_part(app, token):
    with app.app_context():
        from store import orders, payments
        return payments.fee_for_order(orders.by_token(token)["id"])


def store_wallet(app):
    with app.app_context():
        from store import settings
        return settings.get("receiving_address")


def expire(app):
    with app.app_context():
        from store.db import execute
        execute("UPDATE payment_requests SET expires_at = expires_at - 7200, created_at = created_at - 7200")


def admin(app):
    c = app.test_client()
    with app.app_context():
        from store.db import execute, now
        uid = execute("INSERT INTO users(email, role, created_at) VALUES ('boss@example.com','admin',?)", (now(),)).lastrowid
    with c.session_transaction() as s:
        s["uid"] = uid
    return c


def test_seller_order_pays_seller_and_store_separately(app, client, shop):
    token = place_order(app, client, "doge-roast")
    o, pr = order_state(app, token)
    fee = fee_part(app, token)
    assert pr["address"] == SELLER and fee["address"] == store_wallet(app)
    assert pr["amount_koinu"] - pr["match_code_koinu"] == o["total_koinu"] - o["ecosystem_fee_koinu"]
    assert fee["amount_koinu"] - fee["match_code_koinu"] == o["ecosystem_fee_koinu"] == KOINU
    page = client.get(f"/pay/{token}").data.decode()
    assert "Two payments" in page and SELLER in page and fee["address"] in page

    pay_to(app, SELLER, pr["amount_koinu"], txid="aa" * 32, conf=6)
    j = post(client, f"/pay/{token}/check").get_json()
    assert j["order_status"] == "pending_payment" and [p["status"] for p in j["parts"]] == ["confirmed", "awaiting"]
    page = client.get(f"/pay/{token}").data.decode()       # only the fee is left to pay
    assert "Received" in page and SELLER not in page and fee["address"] in page

    pay_to(app, fee["address"], fee["amount_koinu"], txid="bb" * 32, conf=1)
    assert post(client, f"/pay/{token}/check").get_json()["order_status"] == "pending_payment"
    set_conf(app, fee["address"], "bb" * 32, 6)
    assert post(client, f"/pay/{token}/check").get_json()["order_status"] == "paid"
    assert client.get(f"/orders/{token}").status_code == 200
    j = client.get(f"/api/v1/orders/{token}").get_json()
    assert j["payment"]["status"] == j["fee_payment"]["status"] == "confirmed"


def test_one_transaction_can_pay_both(app, client, shop):
    token = place_order(app, client, "doge-roast")
    _, pr = order_state(app, token)
    fee = fee_part(app, token)
    pay_to(app, SELLER, pr["amount_koinu"], txid="cc" * 32, vout=0, conf=6)
    pay_to(app, fee["address"], fee["amount_koinu"], txid="cc" * 32, vout=1, conf=6)
    assert post(client, f"/pay/{token}/check").get_json()["order_status"] == "paid"


@pytest.mark.parametrize("paid", ["order", "fee"])
def test_half_paid_order_goes_to_review(app, client, shop, paid):
    token = place_order(app, client, "doge-roast")
    _, pr = order_state(app, token)
    part = pr if paid == "order" else fee_part(app, token)
    pay_to(app, part["address"], part["amount_koinu"], conf=6)
    post(client, f"/pay/{token}/check")
    expire(app)
    assert post(client, f"/pay/{token}/check").get_json()["order_status"] == "needs_review"


def test_unpaid_seller_order_expires_and_releases_stock(app, client, shop):
    token = place_order(app, client, "doge-roast")
    expire(app)
    assert post(client, f"/pay/{token}/check").get_json()["order_status"] == "expired"
    with app.app_context():
        from store.db import query
        assert query("SELECT inventory FROM product_variants WHERE product_id=?", (shop["product"],), one=True)["inventory"] == 5


def test_house_order_and_zero_fee_stay_single_payment(app, client, shop):
    token = place_order(app, client)
    o, pr = order_state(app, token)
    assert fee_part(app, token) is None and pr["amount_koinu"] - pr["match_code_koinu"] == o["total_koinu"]
    with app.app_context():
        from store import settings
        settings.set_value("ecosystem_fee_koinu", 0)
    token = place_order(app, client, "doge-roast")
    assert fee_part(app, token) is None and order_state(app, token)[1]["address"] == SELLER


def test_free_seller_product_pays_only_the_fee_to_the_store(app, client, shop):
    with app.app_context():
        from store.db import execute
        execute("UPDATE products SET price_minor=0 WHERE id=?", (shop["product"],))
    token = place_order(app, client, "doge-roast")
    o, pr = order_state(app, token)
    assert o["total_koinu"] == KOINU and pr["address"] == store_wallet(app) and fee_part(app, token) is None


def test_no_store_wallet_means_no_seller_checkout(app, client, shop):
    with app.app_context():
        from store import settings
        settings.set_value("receiving_address", "")
    with pytest.raises(AssertionError):
        place_order(app, client, "doge-roast")


def test_admin_fees_page_reports_and_sets_the_fee(app, client, shop):
    token = place_order(app, client, "doge-roast")
    o, pr = order_state(app, token)
    fee = fee_part(app, token)
    a = admin(app)
    with app.app_context():
        from store import fees
        assert fees.totals()["waiting"] == KOINU and fees.totals()["received"] == 0
    pay_to(app, SELLER, pr["amount_koinu"], txid="aa" * 32, conf=6)
    pay_to(app, fee["address"], fee["amount_koinu"], txid="bb" * 32, conf=6)
    post(client, f"/pay/{token}/check")
    with app.app_context():
        assert fees.totals()["received"] == KOINU
    page = a.get("/admin/fees").data.decode()
    assert o["number"] in page and "Shibe Roasters" in page and store_wallet(app) in page
    assert "Store fees received" in a.get("/admin/").data.decode()
    assert fee["address"] in a.get(f"/admin/orders/{o['number']}").data.decode()

    post(a, "/admin/fees", {"amount": "2.5", "label": "Store fee"})
    with app.app_context():
        from store import settings
        assert settings.get("ecosystem_fee_koinu") == 250_000_000 and settings.get("ecosystem_fee_label") == "Store fee"
    post(a, "/admin/fees", {"amount": "0.001"})            # wallets can't send this
    with app.app_context():
        assert settings.get("ecosystem_fee_koinu") == 250_000_000
    assert client.get("/admin/fees").status_code in (302, 403)


def test_admin_can_attach_a_wrong_fee_payment(app, client, shop):
    token = place_order(app, client, "doge-roast")
    o, _ = order_state(app, token)
    fee = fee_part(app, token)
    pay_to(app, fee["address"], KOINU // 2, txid="dd" * 32, conf=6)
    post(admin(app), f"/admin/orders/{o['number']}/attach-payment", {"part": "fee", "txid": "dd" * 32, "vout": "0"})
    assert fee_part(app, token)["status"] == "underpaid"


def test_old_seller_orders_show_the_fee_went_to_the_seller(app, client, shop):
    token = place_order(app, client, "doge-roast")
    with app.app_context():
        from store import fees
        from store.db import execute
        execute("DELETE FROM payment_requests WHERE kind='fee'")
        execute("UPDATE orders SET status='paid' WHERE public_token=?", (token,))
        assert fees.totals()["seller"] == KOINU and fees.totals()["received"] == 0
