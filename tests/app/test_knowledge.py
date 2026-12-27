"""The help articles DogeAI may use, and the search over them."""
import json
from pathlib import Path

import pytest

from store import knowledge, settings

ROOT = Path(__file__).parents[2]
OPEN = ("wallet_enabled", "market_enabled", "tokens_enabled", "network_enabled")


@pytest.fixture
def values(monkeypatch):
    v = {k: d[1] for k, d in settings.DEFAULTS.items()} | {k: True for k in OPEN}
    monkeypatch.setattr(settings, "get", lambda key: v[key])
    return v


def load(name):
    return json.loads((ROOT / "tests/knowledge" / name).read_text(encoding="utf-8"))


def score(rows):
    """How often the right article is among the first three; how often a question we can't answer still finds something."""
    hits = [r["article"] in [a["id"] for a in knowledge.search(r["question"])] for r in rows if r["article"]]
    noise = [bool(knowledge.search(r["question"])) for r in rows if not r["article"]]
    return sum(hits) / len(hits), sum(noise) / len(noise)


def test_articles_are_complete_and_name_their_source(values):
    arts = knowledge.articles()
    assert len({a["id"] for a in arts}) == len(arts) > 50
    for a in arts:
        assert a["text"] and (ROOT / a["source"]).is_file(), a["id"]
        assert "{" not in knowledge.read(a)["text"], a["id"]


def test_numbers_follow_the_store_settings(values):
    values.update(wallet_daily_send_doge=777, market_fee_bps=125)
    assert "777 DOGE a day" in knowledge.search("What's the most I can send in one day?")[0]["text"]
    assert "1.25%" in knowledge.search("marketplace fee")[0]["text"]


def test_closed_features_say_so(values):
    values["market_enabled"] = False
    a = knowledge.search("How do I sell my Doginal?")[0]
    assert a["id"] == "market-sell" and not a["open"] and a["text"] == "The Doginals marketplace isn't open yet."


def test_no_server_or_admin_details_in_the_articles():
    text = " ".join(a["text"] + a["also"] for a in knowledge.articles()).lower()
    for word in ("35.231", "sudo", "gcloud", "ssh", "secret", "admin", "webhook", "api key", "sqlite", "gunicorn"):
        assert word not in text, word


def test_test_questions_are_well_formed():
    rows, ids = load("questions.json"), {a["id"] for a in knowledge.articles()}
    assert [r["n"] for r in rows] == list(range(1, 101))
    assert all(r["answer"] and (r["article"] is None or r["article"] in ids) for r in rows)
    assert sum(r["article"] is None for r in rows) >= 10
    assert {r["article"] for r in rows if r["article"]} == ids           # every article is tested


def test_search_finds_the_right_article(values):
    hit, noise = score(load("questions.json"))
    assert hit >= 0.95 and noise <= 0.1
    hit, noise = score(load("fresh.json"))                               # never tuned on: don't edit articles to fit these
    assert hit >= 0.85 and noise <= 0.2


@pytest.mark.parametrize("q", ["", None, "???", "the a of", "x" * 100_000, "'; DROP TABLE users; --"])
def test_odd_input_is_harmless(values, q):
    assert isinstance(knowledge.search(q), list)
