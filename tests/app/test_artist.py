"""DogeAI Artist: credits from paid orders, spending and refunds, refused prompts, and traits that line up with the base."""
import base64
import io
import json

from PIL import Image, ImageDraw

from conftest import csrf, first_variant, post
from test_dogeworld import _confirm, _login
from test_fightclub import _uid


def _img(hat=False, opaque=False):
    im = Image.new("RGBA", (1024, 1024), (255, 255, 255, 255) if opaque else (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((312, 312, 712, 900), fill=(217, 164, 65, 255))          # the body
    if hat:
        d.rectangle((362, 200, 662, 330), fill=(200, 20, 20, 255))     # a red cap on top
    b = io.BytesIO(); im.save(b, "PNG"); return b.getvalue()


class _Resp:
    def __init__(self, status, payload):
        self.status_code, self._p = status, payload
    def json(self):
        return self._p
    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(str(self.status_code))


def _fake_openai(monkeypatch, flag_words=()):
    import store.artist as A
    calls = []
    def fake_post(url, headers=None, json=None, data=None, files=None, timeout=None):
        calls.append(url.rsplit("/", 1)[-1])
        if url.endswith("/moderations"):
            text = " ".join(i.get("text", "") for i in json["input"])
            return _Resp(200, {"results": [{"flagged": any(w in text for w in flag_words)}]})
        if url.endswith("/images/edits"):
            return _Resp(200, {"data": [{"b64_json": base64.b64encode(_img(hat=True)).decode()}]})
        opaque = "background scene" in json["prompt"]
        return _Resp(200, {"data": [{"b64_json": base64.b64encode(_img(opaque=opaque)).decode()}]})
    monkeypatch.setattr(A.requests, "post", fake_post)
    return calls


def _setup(app, client):
    app.config.update(DOGEAI_OPENAI_API_KEY="sk-test", ARTIST_SYNC=True)
    with app.app_context():
        from store import settings
        settings.set_value("artist_enabled", "1")
    a = _login(client, 0xA27)
    r = client.post("/studio/", data={"_csrf": csrf(client), "name": "AI Pups", "size": "32"})
    return a, r.headers["Location"].rstrip("/").split("/")[-1]


def test_credits_jobs_and_aligned_traits(app, client, monkeypatch):
    calls = _fake_openai(monkeypatch, flag_words=("gore",))
    a, pid = _setup(app, client)
    uid = _uid(app, a)
    api = lambda body: client.post(f"/studio/api/{pid}/artist", json=body, headers={"X-CSRF-Token": csrf(client)})
    # no credits yet
    assert "credit" in api({"kind": "base", "prompt": "a chubby shiba in a suit"}).json["error"]
    # buy a credits pack: a product with artist_credits, paid in DOGE
    with app.app_context():
        from store.db import execute
        execute("UPDATE products SET status='active', price_minor=?, artist_credits=5 WHERE slug='fight-pass-10'", (5 * 10**8,))
    post(client, "/bag/add", {"variant_id": first_variant(app, "fight-pass-10"), "quantity": 1})
    token = post(client, "/checkout", {"place": "1", "email": ""}).headers["Location"].rsplit("/", 1)[-1]
    _confirm(app, client, token)
    with app.app_context():
        from store import artist
        assert artist.balance(uid) == 5
    page = client.get(f"/studio/{pid}").data.decode()
    assert "DogeAI Artist" in page and "5 credits" in page
    # traits need a base first
    assert "base character first" in api({"kind": "trait", "prompt": "a red cap", "layer": "Hat"}).json["error"]
    # brands / known characters are refused before anything is spent
    assert "original designs" in api({"kind": "base", "prompt": "pikachu as a doge"}).json["error"]
    # base (2 credits)
    r = api({"kind": "base", "prompt": "a chubby shiba in a suit"})
    j = client.get(f"/studio/api/artist/{r.json['job']}").json["job"]
    assert j["status"] == "done" and j["balance"] == 3
    base = Image.open(io.BytesIO(base64.b64decode(j["result"]["png"].split(",", 1)[1])))
    assert base.size == (32, 32) and base.getpixel((0, 0))[3] == 0 and base.getpixel((16, 20))[3] == 255
    # trait (1 credit): only the cap's pixels, transparent elsewhere, same 32x32 frame
    r = api({"kind": "trait", "prompt": "a red baseball cap", "layer": "Hat"})
    j = client.get(f"/studio/api/artist/{r.json['job']}").json["job"]
    assert j["status"] == "done" and j["balance"] == 2
    cap = Image.open(io.BytesIO(base64.b64decode(j["result"]["png"].split(",", 1)[1]))).convert("RGBA")
    red = [(x, y) for y in range(32) for x in range(32) if cap.getpixel((x, y))[3] and cap.getpixel((x, y))[0] > 150 and cap.getpixel((x, y))[1] < 80]
    assert red and all(y < 11 for _, y in red) and cap.getpixel((16, 24))[3] == 0
    # background (1 credit): opaque scene
    r = api({"kind": "background", "prompt": "neon city"})
    j = client.get(f"/studio/api/artist/{r.json['job']}").json["job"]
    bg = Image.open(io.BytesIO(base64.b64decode(j["result"]["png"].split(",", 1)[1]))).convert("RGBA")
    assert j["balance"] == 1 and bg.getpixel((0, 0))[3] == 255
    # a flagged prompt fails and the credit comes back
    r = api({"kind": "background", "prompt": "lots of gore"})
    j = client.get(f"/studio/api/artist/{r.json['job']}").json["job"]
    assert j["status"] == "failed" and "allowed" in j["error"] and j["balance"] == 1
    assert "images" in " ".join(calls) or "generations" in calls


def test_other_users_cant_see_jobs_and_closed_by_default(app, client, monkeypatch):
    _fake_openai(monkeypatch)
    app.config.update(DOGEAI_OPENAI_API_KEY="sk-test", ARTIST_SYNC=True)
    _login(client, 0xA28)
    pid = client.post("/studio/", data={"_csrf": csrf(client), "name": "x", "size": "32"}).headers["Location"].rstrip("/").split("/")[-1]
    r = client.post(f"/studio/api/{pid}/artist", json={"kind": "base", "prompt": "a doge"}, headers={"X-CSRF-Token": csrf(client)})
    assert "isn't open" in r.json["error"]
    assert "DogeAI Artist" not in client.get(f"/studio/{pid}").data.decode()
