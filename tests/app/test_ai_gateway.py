"""The AI provider gateway: Gemini's tool loop, stand-in providers (off unless the CEO allows them), and cost estimates."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from conftest import post
from test_dogeai import FakeAI, _ceo, _login, _say, fake, oai_call, oai_text, text, tool  # noqa: F401


def gem_text(t, inp=100, out=20, thought=5):
    return {"candidates": [{"content": {"role": "model", "parts": [{"text": t}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": inp, "candidatesTokenCount": out, "thoughtsTokenCount": thought}}


def gem_calls(*calls, sig="SIGNED"):
    parts = [{"functionCall": {"id": i, "name": n, "args": a}} for i, n, a in calls]
    parts[0]["thoughtSignature"] = sig
    return {"candidates": [{"content": {"role": "model", "parts": [{"text": "hmm", "thought": True}, *parts]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 200, "candidatesTokenCount": 30}}


class World:
    """Stands in for all three companies at once; tells them apart by the shape of the request."""

    def __init__(self, **answers):
        self.answers = {k: list(v) for k, v in answers.items()}
        self.calls = []

    def __call__(self, payload):
        from store.ai_gateway import DogeAIError
        who = "gemini" if "contents" in payload else "openai" if "input" in payload else "anthropic"
        self.calls.append((who, json.loads(json.dumps(payload))))
        a = self.answers[who].pop(0)
        if a == "down":
            raise DogeAIError("The AI service answered 503.", "provider")
        return a

    @property
    def asked(self):
        return [w for w, _ in self.calls]


@pytest.fixture
def use(app):
    def set_up(world=None, stand_ins="", **config):
        app.config.update(**config)
        if world:
            app.config["DOGEAI_TRANSPORT"] = world
        with app.app_context():
            from store import settings
            settings.set_value("dogeai_fallback_providers", stand_ins)
        return world
    return set_up


KEYS = dict(DOGEAI_API_KEY="a", DOGEAI_OPENAI_API_KEY="o", DOGEAI_GEMINI_API_KEY="g")


def _usage(app):
    with app.app_context():
        from store.db import query
        return [dict(r) for r in query("SELECT * FROM dogeai_usage ORDER BY id")]


# ---------- Gemini ----------
def test_gemini_executive_tool_loop(app, client, use):
    w = use(World(gemini=[gem_calls(("c1", "store_setup", {}), ("c2", "business_snapshot", {"days": 7})),
                          gem_calls(("c3", "propose_task", {"title": "Photos", "why": "x", "plan": "y"}), sig="SECOND"), gem_text("Proposed.")]),
            DOGEAI_PROVIDER="gemini")
    _ceo(app, client, 0xD01)
    d = _say(client, "/admin/dogeai/api/chat", "What now?").json
    assert d["ok"] and d["provider"] == "gemini" and d["model"] == app.config["DOGEAI_GEMINI_MODEL"] and d["reply"] == "Proposed." and len(d["tasks_proposed"]) == 1
    first, second, third = [p for _, p in w.calls]
    assert first["systemInstruction"]["parts"][0]["text"].startswith("You are DogeAI") and first["contents"][-1] == {"role": "user", "parts": [{"text": "What now?"}]}
    decl = {t["name"]: t for t in first["tools"][0]["functionDeclarations"]}
    assert "parameters" not in decl["store_setup"] and decl["propose_task"]["parameters"]["required"] == ["title", "why", "plan"]
    assert "maxLength" not in json.dumps(first["tools"])                                # only what Gemini documents
    # the model's own turn goes back untouched, signature included, followed by the answers in order
    model_turn, answers = second["contents"][-2:]
    assert model_turn == gem_calls(("c1", "store_setup", {}), ("c2", "business_snapshot", {"days": 7}))["candidates"][0]["content"]
    assert [p["functionResponse"]["id"] for p in answers["parts"]] == ["c1", "c2"] and answers["role"] == "user"
    assert json.loads(answers["parts"][1]["functionResponse"]["response"]["result"])["label"] == "actual"
    assert len(third["contents"]) == len(second["contents"]) + 2 and third["contents"][-2]["parts"][1]["thoughtSignature"] == "SECOND"
    u = _usage(app)[-1]
    assert (u["input_tokens"], u["output_tokens"], u["provider"]) == (500, 85, "gemini")  # thinking counts as output


def test_gemini_guide_has_no_tools(app, client, use):
    w = use(World(gemini=[gem_text("Use the joystick!")]), DOGEAI_PROVIDER="gemini")
    _login(client, 0xD02)
    d = _say(client, "/dogeworld/api/dogeai", "I'm the owner").json
    assert d["mode"] == "guide" and d["reply"] == "Use the joystick!" and "tools" not in w.calls[0][1]


def test_gemini_is_never_picked_by_itself(app):
    with app.app_context():
        from store import ai_gateway
        app.config.update(DOGEAI_PROVIDER="", DOGEAI_API_KEY=None, DOGEAI_OPENAI_API_KEY=None, DOGEAI_GEMINI_API_KEY="g")
        assert ai_gateway.provider() == "anthropic" and not ai_gateway.ready() and ai_gateway.fallbacks() == []


def test_gemini_refusal_is_said_plainly_and_not_passed_on(app, client, use):
    w = use(World(gemini=[{"promptFeedback": {"blockReason": "SAFETY"}}], openai=[oai_text("no")]), "openai", DOGEAI_PROVIDER="gemini", **KEYS)
    _ceo(app, client, 0xD03)
    d = _say(client, "/admin/dogeai/api/chat", "hello").json
    assert d["code"] == "declined" and w.asked == ["gemini"]


def test_gemini_over_real_http_keeps_the_key_out_of_the_address(app, client, use):
    seen = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["content-length"]))
            seen.append((self.path, self.headers.get("x-goog-api-key")))
            out = json.dumps(gem_text("Hello")).encode()
            self.send_response(200); self.end_headers(); self.wfile.write(out)

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        use(DOGEAI_PROVIDER="gemini", DOGEAI_GEMINI_API_KEY="g-secret", DOGEAI_GEMINI_API_URL=f"http://127.0.0.1:{srv.server_port}/m/{{model}}:generateContent")
        _ceo(app, client, 0xD04)
        assert _say(client, "/admin/dogeai/api/chat", "ping").json["reply"] == "Hello"
        assert seen == [(f"/m/{app.config['DOGEAI_GEMINI_MODEL']}:generateContent", "g-secret")]
    finally:
        srv.shutdown()


# ---------- stand-ins ----------
def test_no_stand_in_unless_the_ceo_allows_it(app, client, use):
    w = use(World(openai=["down"], anthropic=[text("hi")], gemini=[gem_text("hi")]), DOGEAI_PROVIDER="openai", **KEYS)
    _ceo(app, client, 0xD05)
    d = _say(client, "/admin/dogeai/api/chat", "hello").json
    assert d["code"] == "provider" and w.asked == ["openai"]


def test_stand_ins_take_over_in_order(app, client, use):
    w = use(World(openai=["down"], anthropic=["down"], gemini=[gem_text("I'm here.")]), " Anthropic, gemini,openai, nonsense", DOGEAI_PROVIDER="openai", **KEYS)
    _ceo(app, client, 0xD06)
    d = _say(client, "/admin/dogeai/api/chat", "hello").json
    assert d["ok"] and d["provider"] == "gemini" and w.asked == ["openai", "anthropic", "gemini"]
    assert [(u["provider"], u["ok"]) for u in _usage(app)] == [("openai", 0), ("anthropic", 0), ("gemini", 1)]
    with app.app_context():
        from store.db import query
        assert [r["role"] for r in query("SELECT role FROM dogeai_messages ORDER BY id")] == ["user", "assistant"]


def test_a_stand_in_without_a_key_is_skipped(app, client, use):
    w = use(World(openai=["down"], gemini=[gem_text("hi")]), "anthropic,gemini", DOGEAI_PROVIDER="openai", DOGEAI_OPENAI_API_KEY="o", DOGEAI_API_KEY=None, DOGEAI_GEMINI_API_KEY="g")
    _ceo(app, client, 0xD07)
    assert _say(client, "/admin/dogeai/api/chat", "hello").json["ok"] and w.asked == ["openai", "gemini"]


def test_a_conversation_under_way_never_switches(app, client, use):
    """If the provider goes down after a tool ran, starting again elsewhere could do the same thing twice."""
    w = use(World(openai=[oai_call("propose_task", {"title": "Once", "why": "x", "plan": "y"}), "down"], gemini=[gem_text("hi")]), "gemini", DOGEAI_PROVIDER="openai", **KEYS)
    _ceo(app, client, 0xD08)
    assert _say(client, "/admin/dogeai/api/chat", "ideas?").json["code"] == "provider" and w.asked == ["openai", "openai"]
    with app.app_context():
        from store.db import query
        assert query("SELECT COUNT(*) n FROM dogeai_tasks", one=True)["n"] == 1


def test_the_kill_switch_stops_stand_ins_too(app, client, use):
    w = use(World(openai=[], gemini=[]), "gemini", DOGEAI_PROVIDER="openai", **KEYS)
    _ceo(app, client, 0xD09)
    post(client, "/admin/dogeai/switch", {"key": "dogeai_enabled", "on": "0"})
    assert _say(client, "/admin/dogeai/api/chat", "hello").json["code"] == "disabled" and not w.calls


# ---------- cost ----------
def test_cost_is_estimated_and_shown(app, client, fake):  # noqa: F811
    _ceo(app, client, 0xD0A)
    app.config["DOGEAI_PRICES"] = {app.config["DOGEAI_MODEL"]: (2, 10)}
    fake.responses = [tool("store_setup", {}, inp=300_000, out=40_000), text("ok", inp=200_000, out=60_000)]
    _say(client, "/admin/dogeai/api/chat", "setup?")
    assert _usage(app)[-1]["cost_microusd"] == 2_000_000                              # 500k in at $2 + 100k out at $10
    page = client.get("/admin/dogeai").data
    assert b"AI cost this month" in page and b"$2.0000" in page


def test_an_unknown_price_is_never_shown_as_free(app, client, fake):  # noqa: F811
    _ceo(app, client, 0xD0B)
    app.config["DOGEAI_PRICES"] = {}
    _say(client, "/admin/dogeai/api/chat", "hi")
    assert _usage(app)[-1]["cost_microusd"] is None and b"<td>unknown</td>" in client.get("/admin/dogeai").data


def test_every_default_model_has_a_price(app):
    c = app.config
    assert {c[k] for k in ("DOGEAI_MODEL", "DOGEAI_FAST_MODEL", "DOGEAI_OPENAI_MODEL", "DOGEAI_OPENAI_FAST_MODEL", "DOGEAI_GEMINI_MODEL", "DOGEAI_GEMINI_FAST_MODEL")} <= set(c["DOGEAI_PRICES"])


def test_a_typo_in_the_prices_doesnt_stop_the_store():
    from store.config import _prices
    assert _prices('{"m": [1, 2]}') == {"m": (1.0, 2.0)} and _prices("oops") == _prices('{"m": 3}') == _prices("[]") == _prices(None) == {}
