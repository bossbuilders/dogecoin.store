"""Signing in with a ÐSocial device: who gets in, and who must not."""
import base64
import hashlib
import json

import pytest

from store import socialid
from store.db import execute, now, query
import signer
from conftest import csrf, post

R = socialid.rules
RELAYS = ["wss://a.example/dsocial", "wss://b.example/dsocial", "wss://c.example/dsocial"]


def b64u(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


class Phone:
    """A wallet and a device it approved. Fixed keys and a fixed k, which is fine for a test and for nothing else."""

    def __init__(self, wallet=7, device=11, days=30):
        self.d = device
        self.pub = R._mul(device, R._G)
        self.dev = b64u(b"\x04" + b"".join(c.to_bytes(32, "big") for c in self.pub))
        self.wallet, self.address = wallet, signer.address(wallet)
        self.id = R.identity(self.address)
        self.approval = self.record(action="social.device.add", dev=self.dev, msg=b64u(b"m" * 32), exp=now() + days * 86400)

    def record(self, **fields):
        r = {"v": 1, "id": self.id, "by": self.address, "ts": now() - 5, **fields}
        return {**r, "sig": signer.sign(self.wallet, R.record_text(r))}

    def removal(self):
        return self.record(action="social.device.revoke", dev=self.dev, last=None)

    def answer(self, nonce, site="localhost", **change):
        a = {"id": self.id, "dev": self.dev, "ts": now(), "approval": self.approval, **change}
        e = int.from_bytes(hashlib.sha256(socialid.site_text(site, nonce, a["ts"], a["id"], a["dev"]).encode()).digest(), "big")
        k = 12345 + e % 1000
        r = R._mul(k, R._G)[0] % R._N
        s = pow(k, -1, R._N) * (e + r * self.d) % R._N
        return json.dumps({**a, "sig": b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))})


@pytest.fixture
def social(app, monkeypatch):
    app.config["SOCIAL_RELAYS"] = ",".join(RELAYS)
    with app.app_context():
        from store import settings
        settings.set_value("social_enabled", "1")
    p = Phone()
    p.held = {u: [p.approval] for u in RELAYS}
    p.chain = dict.fromkeys(RELAYS, [])                # what each relay read on Dogecoin. None: it doesn't read it
    monkeypatch.setattr(socialid, "fetch", lambda u, i: u in p.held and {
        "items": p.held[u], "chain": None if p.chain[u] is None else {"at": 900, "entries": [{"height": h, "place": 1, "rec": r} for h, r in p.chain[u]]}} or None)
    return p


def begin(client, **q):
    r = client.get("/account/social", query_string=q)
    assert r.status_code == 302 and "/social/#signin=localhost&n=" in r.headers["Location"]
    return r.headers["Location"].rsplit("n=", 1)[1]


def finish(client, answer):
    return post(client, "/account/social/finish", {"answer": answer}, follow_redirects=True).get_data(as_text=True)


def uid(client):
    with client.session_transaction() as s:
        return s.get("uid")


def member(app, client, email="a@b.co"):
    post(client, "/account/register", {"email": email, "password": "much secure wow"})
    return uid(client)


def connected(app, client, p):
    me = member(app, client)
    assert "ÐSocial connected" in finish(client, p.answer(begin(client, do="link")))
    return me


def test_connect_then_sign_in_elsewhere(app, client, social):
    me, other = connected(app, client, social), app.test_client()
    n = begin(other, next="/account/earnings")
    r = post(other, "/account/social/finish", {"answer": social.answer(n)})
    assert r.headers["Location"] == "/account/earnings" and uid(other) == me
    third = app.test_client()
    begin(third)
    assert "doesn&#39;t match" in finish(third, social.answer(n)) and uid(third) is None      # an answer made for another browser


def test_answers_that_must_fail(app, client, social):
    connected(app, client, social)
    thief = Phone(wallet=8, device=13)
    late = Phone(days=30)
    late.approval = {k: v for k, v in late.approval.items() if k != "sig"} | {"ts": now() - 9000, "exp": now() - 10}
    late.approval["sig"] = signer.sign(7, R.record_text(late.approval))
    signed_by_thief = {k: v for k, v in social.approval.items() if k != "sig"} | {"dev": thief.dev, "by": thief.address}
    signed_by_thief["sig"] = signer.sign(8, R.record_text(signed_by_thief))
    cases = {
        "another site": lambda n: social.answer(n, site="evil.example"),
        "another number": lambda n: social.answer("0" * 32),
        "old": lambda n: social.answer(n, ts=now() - 400),
        "thief's device, your approval": lambda n: thief.answer(n, id=social.id, approval=social.approval),
        "approval signed by the thief": lambda n: thief.answer(n, id=social.id, approval=signed_by_thief),
        "approval ended": lambda n: late.answer(n),
        "approval changed": lambda n: social.answer(n, approval={**social.approval, "exp": social.approval["exp"] + 1}),
        "a removal passed off as an approval": lambda n: social.answer(n, approval=social.removal()),
        "not an answer": lambda n: "[]", "nonsense": lambda n: "{", "too deep": lambda n: "[" * 5000, "nothing": lambda n: "",
    }
    for name, make in cases.items():
        c = app.test_client()
        app.config["RATE_LIMITS"] = {**app.config["RATE_LIMITS"], "login": (1000, 300), "social_signin": (1000, 300)}
        finish(c, make(begin(c)))
        assert uid(c) is None, name
    c = app.test_client()
    n = begin(c)
    finish(c, "{}")
    finish(c, social.answer(n))
    assert uid(c) is None                                                                       # one number, one try


def test_removed_or_unsure_means_no(app, client, social):
    connected(app, client, social)
    a, b, c_ = RELAYS

    def tried(held):
        social.held, c = held, app.test_client()
        page = finish(c, social.answer(begin(c)))
        return uid(c) is not None, page
    yes = [social.approval]
    assert tried({a: yes, b: yes})[0]                                                           # one relay down is fine
    assert "Too few relays" in tried({a: yes})[1] and not tried({a: yes})[0]
    assert not tried({a: yes, b: [], c_: []})[0]                                                # relays that never heard of it don't count
    gone = tried({a: yes, b: yes, c_: yes + [social.removal()]})
    assert not gone[0] and "was removed" in gone[1]                                             # one true removal is enough
    fake = {**social.removal(), "sig": Phone(wallet=8).removal()["sig"]}
    assert tried({a: yes, b: yes, c_: yes + [fake, "x", {"dev": social.dev}]})[0]               # a forged one isn't


def test_an_identity_that_moved_to_another_wallet(app, client, social):
    connected(app, client, social)
    a, b, c_ = RELAYS
    new, yes = Phone(wallet=8, device=13), [social.approval]
    new.id, old_id = social.id, new.id
    new.approval = new.record(action="social.device.add", dev=new.dev, msg=b64u(b"m" * 32), exp=now() + 999)
    move = [(100, social.record(action="social.id.rotate", seq=1, prev=None, to=new.address, keep=[]))]
    forged = [(100, {**move[0][1], "sig": new.record(action="social.id.rotate", seq=1, prev=None, to=new.address, keep=[])["sig"]})]

    def tried(who, held, chain):
        social.held, social.chain, c = held, chain, app.test_client()
        app.config["RATE_LIMITS"] = {**app.config["RATE_LIMITS"], "login": (1000, 300), "social_signin": (1000, 300)}
        page = finish(c, who.answer(begin(c)))
        return uid(c) is not None, page
    both = [social.approval, new.approval]
    everywhere = dict.fromkeys(RELAYS, both)
    assert tried(social, everywhere, {a: [], b: [], c_: []})[0]
    assert not tried(new, everywhere, {a: [], b: [], c_: []})[0]                                # not moved: the other wallet is nobody
    assert tried(new, everywhere, {a: move, b: move, c_: []})[0]                                # one relay is behind
    assert not tried(new, everywhere, {a: move, b: [], c_: []})[0]                              # only one says so
    assert not tried(new, everywhere, {a: forged, b: forged, c_: forged})[0]
    old = tried(social, everywhere, {a: move, b: [], c_: []})
    assert not old[0] and "control this identity any more" in old[1]                            # for the old wallet, one is enough
    assert tried(social, everywhere, {a: forged, b: [], c_: []})[0]
    assert not tried(social, dict.fromkeys(RELAYS, yes), {a: [], b: None, c_: None})[0]         # two have to read Dogecoin
    gone = {**everywhere, c_: both + [new.removal()]}
    assert "was removed" in tried(new, gone, {a: move, b: move, c_: move})[1]
    assert tried(new, {**everywhere, c_: both + [{**social.removal(), "dev": new.dev}]}, {a: move, b: move, c_: move})[0]


def test_a_removed_device_is_signed_out(app, client, social, monkeypatch):
    connected(app, client, social)
    c, t = app.test_client(), now()
    finish(c, social.answer(begin(c)))
    social.held[RELAYS[0]].append(social.removal())
    assert c.get("/account/").status_code == 200                                                # asked a moment ago
    monkeypatch.setattr(socialid, "now", lambda: t + 1000)
    assert c.get("/account/").status_code == 302 and uid(c) is None


def test_relays_down_for_a_day_signs_out(app, client, social, monkeypatch):
    connected(app, client, social)
    c, t = app.test_client(), now()
    finish(c, social.answer(begin(c)))
    social.held = {}
    monkeypatch.setattr(socialid, "now", lambda: t + 3600)
    assert c.get("/account/").status_code == 200
    monkeypatch.setattr(socialid, "now", lambda: t + 90000)
    assert c.get("/account/").status_code == 302


def test_disconnecting_signs_its_devices_out(app, client, social):
    connected(app, client, social)
    c = app.test_client()
    finish(c, social.answer(begin(c)))
    post(client, "/account/social/disconnect")
    assert c.get("/account/").status_code == 302 and client.get("/account/").status_code == 200


def test_staff_and_wallet_linking_stay_out_of_reach(app, client, social):
    me, c = connected(app, client, social), app.test_client()
    finish(c, social.answer(begin(c)))
    post(c, "/account/wallet/challenge", {"purpose": "link", "address": social.address})
    with app.app_context():
        assert not query("SELECT 1 FROM wallet_challenges WHERE purpose='link'")
        execute("UPDATE users SET role='admin' WHERE id=?", (me,))
    assert c.get("/account/").status_code == 302                                                # promoted: the device session ends
    d = app.test_client()
    assert "Staff accounts" in finish(d, social.answer(begin(d))) and uid(d) is None


def test_a_new_identity_is_connected_after_signing_in_once(app, client, social):
    assert "isn&#39;t connected" in finish(client, social.answer(begin(client)))
    me = member(app, client)
    assert social.id in client.get("/account/").get_data(as_text=True)
    post(client, "/account/social/connect")
    with app.app_context():
        assert query("SELECT user_id FROM social_links WHERE social_id=?", (social.id,), one=True)["user_id"] == me
    other = app.test_client()                                                                   # and nobody else can take it
    member(app, other, "x@y.co")
    assert "another account" in finish(other, social.answer(begin(other, do="link")))


def test_closed_with_the_app(app, client):
    assert client.get("/account/social").status_code == 404
    csrf(client)
    assert "expired" in finish(client, "{}")
    assert "ÐSocial" not in client.get("/account/login").get_data(as_text=True)
