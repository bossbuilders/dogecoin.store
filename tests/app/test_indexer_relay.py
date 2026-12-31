"""Coin checks for OG Wallet through the store's indexers and Ðnode: closed by default, read only, careful about
"don't know"."""


def test_indexer_relay(app, client, monkeypatch):
    out = "ab" * 32 + ":0"
    assert client.get(f"/network/api/v1/indexer/output/{out}").status_code == 404     # closed by default
    with app.app_context():
        from store import settings
        settings.set_value("indexer_relay_enabled", "1")
    import store.walletchain as wc
    answers = {}
    monkeypatch.setattr(wc, "_get_json", lambda path: answers.get(path, (None, None)))
    assert client.get("/network/api/v1/indexer/output/nothex:0").status_code == 400
    assert client.get(f"/network/api/v1/indexer/output/{out}").status_code == 503       # nobody answered: unknown, never "empty"
    answers[f"/output/{out}"] = ({"inscriptions": ["cd" * 32 + "i0"], "spent": False}, 200)
    r = client.get(f"/network/api/v1/indexer/output/{out}")
    assert r.status_code == 200 and r.json["inscriptions"] == ["cd" * 32 + "i0"] and r.headers["Cache-Control"] == "no-store"
    answers[f"/output/{out}"] = (None, 404)
    assert client.get(f"/network/api/v1/indexer/output/{out}").status_code == 404
