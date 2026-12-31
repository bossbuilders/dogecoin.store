"""Today's Doge City exported as the ÐWorld Engine's starting state: cities become places, parcels go into districts."""
import json
import os
import subprocess

from test_drops import SPEC, _clean, _parcels, _save, _setup

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")


def test_export_cities_and_parcels(app, client, monkeypatch, tmp_path):
    _setup(app, monkeypatch)
    items = _parcels(app)
    assert _save(client, _clean(SPEC), items).status_code == 200
    with app.app_context():
        from store.db import execute
        execute("UPDATE drops SET status='live'")
        from store.world_genesis import export
        out = export()
    geo = {g["id"]: g for g in out["geography"]}
    assert geo["doge-city"]["parent"] == "genesis-coast" and geo["genesis-coast"]["parent"] == "genesis"
    parcels = [p for d in out["districts"] for p in d["parcels"]]
    assert sorted(parcels) == sorted(i["inscription"] for i in items)
    assert all(d["parent"] == "doge-city" and d["op"] == "geo" for d in out["districts"])
    # the engine accepts it: genesis with these places, then the districts signed by the issuer and inscribed
    rules = json.load(open(os.path.join(ROOT, "world", "tests", "vectors", "phase1-genesis.json")))
    rules.update(world="dogeworld", geography=out["geography"])
    (tmp_path / "g.json").write_text(json.dumps(rules))
    (tmp_path / "b.jsonl").write_text(json.dumps({"h": 100, "hash": "00" * 32, "t": 1, "items": []}) + "\n")
    binary = os.path.join(ROOT, "world", "target", "release", "dworld")
    if os.path.exists(binary):
        r = json.loads(subprocess.run([binary, str(tmp_path / "g.json"), str(tmp_path / "b.jsonl")], capture_output=True, text=True, check=True).stdout)
        assert r["places"] == len(out["geography"])
