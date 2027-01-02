"""Inscribing: one price by size, the warning, and the record of it. The chains are built by ÐWallet's own code (needs Node)."""
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import csrf

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
NOTICE = {"version": "2026-12-30", "lang": "fr"}
BUILD = """
import * as W from '%s/store/static/wallet/core.js';
const key = async (n) => W.keyFromWIF(await W.wifEncode(Uint8Array.from({ length: 32 }, (_, i) => i + n), true));
const [me, vault, store] = [await key(1), await key(50), await key(90)];
const out = { own: [me.address, vault.address], store: store.address, made: [] };
for (const j of JSON.parse(process.argv[1])) {
  const data = j.text != null ? new TextEncoder().encode(j.text) : new Uint8Array(j.size).fill(65);
  const utxos = Array.from({ length: j.coins || 1 }, (_, i) => ({ txid: (i + 1).toString(16).padStart(64, '0'), vout: 0, koinu: String(BigInt(j.each || 100e8)), inscriptions: false }));
  const storeFee = j.flat ? { address: store.address, flat: BigInt(j.flat) } : j.fee ? { address: store.address, koinu: BigInt(j.fee) } : null;
  const r = await W.buildInscription({ key: me, utxos, to: vault.address, contentType: j.type || 'image/png', data, storeFee });
  out.made.push({ hexes: r.hexes, id: r.id, total: Number(r.total), store: Number(r.platformFee) });
}
console.log(JSON.stringify(out));
""" % ROOT


def build(*jobs):
    r = subprocess.run(["node", "--input-type=module", "-e", BUILD, json.dumps(jobs)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@pytest.fixture
def shop(app, client):
    from store import settings

    class Shop:
        def set(self, **kw):
            with app.app_context():
                for k, v in kw.items():
                    settings.set_value(k, v)

        def send(self, made, own, **kw):
            body = {"hexes": made["hexes"], "own": own, "notice": NOTICE, **kw}
            return client.post("/wallet/api/inscribe", json={k: v for k, v in body.items() if v is not None}, headers={"X-CSRF-Token": csrf(client)})

        def rows(self):
            from store.db import query
            with app.app_context():
                return [dict(r) for r in query("SELECT * FROM inscriptions ORDER BY rowid")]
    s = Shop()
    s.set(wallet_enabled="1")
    return s


def test_every_size_is_accepted_at_its_price_and_refused_below_it(app, shop):
    prices = [(1, 150), (30_000, 150), (30_001, 250), (100_000, 250), (100_001, 500), (250_000, 500), (250_001, 800), (500_000, 800)]
    b = build(*[{"size": n, "flat": p * 10**6} for n, p in prices], *[{"size": n, "flat": (p - 80 if n < 250_001 else p - 90) * 10**6} for n, p in prices])
    shop.set(fee_address=b["store"])
    good, bad = b["made"][:len(prices)], b["made"][len(prices):]
    for (n, p), m in zip(prices, good):
        assert m["total"] == p * 10**6, n                            # to the last koinu
        assert m["store"] >= 110 * 10**6, n                          # what the owner was told he keeps at least
        assert shop.send(m, b["own"]).status_code == 200, n
    for (n, p), m in zip(prices, bad):
        r = shop.send(m, b["own"])
        assert r.status_code == 400 and r.json["refused"], n
    assert [(r["bytes"], r["fee_koinu"]) for r in shop.rows()] == [(n, m["store"]) for (n, _), m in zip(prices, good)]


def test_a_wallet_full_of_small_coins_is_never_refused(app, shop):
    b = build({"size": 30_000, "flat": 150 * 10**6, "coins": 200, "each": 2_000_000},       # 200 coins of 0.02: the network takes much more
              {"size": 100, "flat": 150 * 10**6, "coins": 400, "each": 1_100_000})
    shop.set(fee_address=b["store"])
    for m in b["made"]:
        assert shop.send(m, b["own"]).status_code == 200
    assert b["made"][0]["total"] == 150 * 10**6 and b["made"][0]["store"] < 110 * 10**6


def test_a_new_price_counts_at_once_and_zero_means_only_the_network(app, shop):
    b = build({"size": 5000, "flat": 150 * 10**6}, {"size": 5001}, {"size": 5002, "flat": 300 * 10**6})
    shop.set(fee_address=b["store"], inscribe_30_doge="3")
    assert shop.send(b["made"][0], b["own"]).status_code == 400
    assert shop.send(b["made"][2], b["own"]).status_code == 200
    shop.set(inscribe_30_doge="0")
    assert shop.send(b["made"][1], b["own"]).status_code == 200


def test_no_fee_address_no_fee(app, shop, client):
    b = build({"size": 5000})
    assert shop.send(b["made"][0], b["own"]).status_code == 200
    assert 'data-ins-prices="[]"' in client.get("/wallet/").data.decode()


def test_parts_of_bigger_files_pay_per_part(app, shop):
    manifest = json.dumps({"p": "dnode", "op": "asset", "v": 1})
    b = build({"size": 400_000, "type": "application/octet-stream", "fee": 10**8}, {"text": manifest, "type": "application/json", "fee": 10**8},
              {"size": 399_999, "type": "application/octet-stream"}, {"size": 399_999, "type": "image/png", "fee": 10**8})
    shop.set(fee_address=b["store"])
    assert [shop.send(m, b["own"]).status_code for m in b["made"]] == [200, 200, 400, 400]


def test_nothing_is_inscribed_without_the_warning(app, shop):
    b = build({"size": 900, "flat": 150 * 10**6}, {"text": '{"p":"drc-20","op":"transfer","tick":"dogi","amt":"5"}', "type": "text/plain;charset=utf-8", "flat": 150 * 10**6},
              {"text": '{"p":"drc-20","op":"mint"}', "type": "text/plain", "flat": 150 * 10**6})
    shop.set(fee_address=b["store"])
    image, transfer, mint = b["made"]
    for n in (None, {}, "yes", {"version": "2025-01-01", "lang": "en"}, {"version": NOTICE["version"]}, {"version": NOTICE["version"], "lang": "xx"}):
        r = shop.send(image, b["own"], notice=n)
        assert r.status_code == 400 and "warning" in r.json["error"]
    assert app.config.get("FAKE_BROADCASTS", []) == [] and shop.rows() == []
    assert shop.send(transfer, b["own"], notice=None).status_code == 200      # sending a token isn't publishing something
    assert shop.send(mint, b["own"], notice=None).status_code == 400
    assert shop.send(image, b["own"]).status_code == 200
    t, i = shop.rows()
    assert (t["notice"], i["notice"], i["notice_lang"], i["id"], i["address"], i["content_type"]) == ("", NOTICE["version"], "fr", image["id"], b["own"][0], "image/png")
    assert i["sent_at"] and i["created_at"]


def test_one_that_stopped_half_way_always_finishes(app, shop):
    b = build({"size": 5000, "flat": 150 * 10**6})
    shop.set(fee_address=b["store"])
    app.config["FAKE_CHAIN_DOWN"] = True
    assert shop.send(b["made"][0], b["own"]).status_code == 502
    assert shop.rows()[0]["sent_at"] is None
    app.config["FAKE_CHAIN_DOWN"] = False
    shop.set(inscribe_30_doge="50")                                  # the owner raises the price meanwhile
    assert shop.send(b["made"][0], b["own"], start=2, notice=None).status_code == 200
    assert len(shop.rows()) == 1 and shop.rows()[0]["sent_at"]


def test_a_chain_that_carries_something_else_is_refused(app, shop):
    from store.views import wallet as WV
    b = build({"size": 5000, "flat": 150 * 10**6}, {"size": 3000, "flat": 150 * 10**6})
    shop.set(fee_address=b["store"])
    cut = {"hexes": b["made"][0]["hexes"][:-1]}                      # its last step is missing
    assert shop.send(cut, b["own"]).status_code == 400
    assert WV.MAX_INSCRIBE_TXS >= 350


def test_every_step_pays_what_nodes_ask(app):
    """Dogecoin Core 1.14.6+, GetDogecoinMinRelayFee: 0.001 DOGE per kB, plus 0.01 for every output under 0.01."""
    from store import wallet as WL
    b = build(*[{"size": n, "flat": 800 * 10**6} for n in (1, 200, 1500, 5000, 30_000, 77_777)], {"size": 10}, {"size": 10, "flat": 150 * 10**6, "coins": 90, "each": 2_000_000})
    for m in b["made"]:
        change = None
        for h in m["hexes"]:
            tx, size = WL.parse_tx(bytes.fromhex(h)), len(h) // 2
            out = sum(o["value"] for o in tx["vout"])
            inn = change + 100_000 if change is not None else sum(100 * 10**8 if len(tx["vin"]) == 1 else 2_000_000 for _ in tx["vin"])
            small = sum(o["value"] < 1_000_000 for o in tx["vout"])
            assert small == 1 and inn - out >= size * 100 + 1_000_000 * small
            change = tx["vout"][1]["value"]


def test_changing_the_warning_needs_a_new_version(app, client):
    from store import actionfees
    text = (ROOT / "store/templates/wallet/_inscribe_notice.html").read_text()
    words = re.sub(r"\s+", " ", re.sub(r"<[^>]+>|\{#.*?#\}", " ", text, flags=re.S)).strip() + "".join(re.findall(r'data-(?:fr|en)="([^"]+)"', text))
    assert (actionfees.INSCRIBE_NOTICE, hashlib.sha256(words.encode()).hexdigest()[:16]) == ("2026-12-30", "f58903e255801442"), \
        "The warning changed: give INSCRIBE_NOTICE a new version and put the new fingerprint here."
    for w in ("permanent", "public", "refundable", "resale value", "remboursables", "pas même nous"):
        assert w in words


def test_admin_shows_the_record_and_refuses_a_mistyped_price(app, shop, client):
    from store import settings
    for bad in ("1,5", "free", "-1", "1.123456789"):
        with pytest.raises(ValueError):
            shop.set(inscribe_30_doge=bad)
    with app.app_context():
        assert settings.get("inscribe_30_doge") == "1.5"


def test_social_recovery_records_pay_only_the_network(app, shop):
    from store import actionfees
    sig, who, to = "A" * 87 + "=", "D" + "a" * 33, "D" + "b" * 33
    base = {"v": 1, "action": "social.id.recovery", "id": "ds1" + "0" * 40, "ts": 1, "seq": 1, "prev": None, "by": who, "sig": sig}
    good = {**base, "addresses": [to], "need": 1}
    text = lambda rec, **more: json.dumps({"p": "dsocial", "rec": rec, **more}, separators=(",", ":"))
    made = build({"text": text(good), "type": "application/json"}, {"text": text({**good, "addresses": ["buy my coin, it is great"]}), "type": "application/json"})
    shop.set(fee_address=made["store"], inscribe_30_doge="1.5")
    r = shop.send(made["made"][0], made["own"], notice=None)
    assert r.status_code == 200, r.json
    r = shop.send(made["made"][1], made["own"], notice=None)                     # someone's own words pay like everything else
    assert r.status_code == 400 and r.json["refused"]
    free = lambda rec, **more: actionfees.is_social_record("application/json", text(rec, **more).encode())
    assert free(good) and free({k: v for k, v in {**good, "action": "social.id.rotate", "to": to, "keep": [{"dev": "x" * 87, "last": "a" * 64}]}.items() if k not in ("addresses", "need")})
    for bad in ({**good, "note": "x"}, {**good, "action": "store.sale"}, {**good, "action": ["x"]}, {**good, "addresses": ["x" * 91]}, {**good, "addresses": [[["x"]]]}, {**good, "addresses": [to] * 17}, []):
        assert not free(bad)
    assert not free(good, x=1) and not actionfees.is_social_record("text/plain", text(good).encode())
