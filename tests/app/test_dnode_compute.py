"""Ðnode phases 3, 4 and 7: jobs, checked results, accounts kept apart, and money that adds up."""
import base64
import hashlib
import json

import pytest
from conftest import csrf, pay_to, post, set_conf
from signer import address
from test_dnode_identity import call, enroll
from test_network import _on

V1 = "/network/api/v1"
IMG = "registry.example/tool@sha256:" + "ab" * 32
DOGE = 100_000_000
FULL = {"hardware": {"cpu": 8, "ram_mb": 16000, "gpus": []}, "offer": {"cpu": 4, "ram_mb": 8000, "kinds": ["all"]}}


@pytest.fixture
def net(app, client, monkeypatch):
    """Compute open, one runner with a test job, and helpers. The clock is ours."""
    import store.cloud as K
    import store.compute as C
    _on(app)
    app.config["RATE_LIMITS"] = {**app.config["RATE_LIMITS"], "dnode_api": (10**6, 600), "network_pair": (10**6, 600), "network_claim": (10**6, 600)}

    class N:
        t = 5_000_000
        n = 0

        def node(self, priv, trusted=False, offer=FULL, proven=True):
            pid, seed = enroll(app, client, priv, hashlib.sha256(b"n%d-%d" % (priv, N.n)).digest())
            N.n += 1
            assert call(client, pid, seed, f"{V1}/offer", offer).status_code == 200
            if trusted:
                self.sql("UPDATE network_nodes SET trusted=1 WHERE public_id=?", (pid,))
            me = (pid, seed)
            if proven:
                j = self.lease(me)
                assert j["input"] == base64.b64encode(b"2+2").decode()                # its first job is always a test
                assert self.done(me, j, b"4").status_code == 200
            return me

        def lease(self, me):
            r = call(client, *me, f"{V1}/jobs/lease")
            assert r.status_code == 200
            return r.json["job"]

        def done(self, me, j, out, status="done"):
            return call(client, *me, f"{V1}/jobs/result", {"lease": j["lease"], "status": status, "output": base64.b64encode(out).decode(), "seconds": 1})

        def sql(self, q, a=()):
            with app.app_context():
                from store.db import execute
                return execute(q, a).fetchall()

        def tenant(self, name, status="active"):
            with app.app_context():
                from store.db import execute, query
                uid = execute("INSERT INTO users(email, created_at) VALUES (?,1)", (name + "@x.co",)).lastrowid
                t = K.open_account(query("SELECT * FROM users WHERE id=?", (uid,), one=True), name)
                execute("UPDATE dnode_tenants SET status=? WHERE id=?", (status, t["id"]))
                t = query("SELECT * FROM dnode_tenants WHERE id=?", (t["id"],), one=True)
                return t, (K.new_key(t, "k", K.SCOPES) if status == "active" else None)

        def api(self, key, path, body=None):
            h = {"Authorization": f"Bearer {key}"}
            return client.get(V1 + "/services" + path, headers=h) if body is None else client.post(V1 + "/services" + path, json=body, headers=h)

        def submit(self, key, text, **kw):
            r = self.api(key, "/jobs", {"runner": "sum", "input": text, **kw})
            assert r.status_code == 200, r.json
            return r.json["id"]
    net = N()
    for m in (C, K):
        monkeypatch.setattr(m, "now", lambda: N.t)
    monkeypatch.setattr(C.secrets, "randbelow", lambda n: 1)                          # no surprise tests unless a test asks for them
    with app.app_context():
        from store import settings
        settings.set_value("dnode_compute_enabled", "1")
        settings.set_value("dnode_billing_address", address(0xB1111))
        rid = C.add_runner("sum", "compute", IMG, ["sum"], 1, 256, 60, 2 * DOGE, 60_000_000, 2)
        C.add_test(rid, b"2+2", b"4")
    return net


def test_a_job_is_done_only_when_different_owners_agree(app, client, net):
    a, b, c = net.node(0x101), net.node(0x102), net.node(0x103)
    a2 = net.node(0x101)                                                              # the same owner's second computer
    _, key = net.tenant("Acme")
    jid = net.submit(key, "1+1")
    st = lambda: net.api(key, f"/jobs/{jid}").json["job"]
    j = net.lease(a)
    assert j["runner"]["image"] == IMG and net.lease(a) is None                       # one at a time
    assert net.done(a, j, b"2").status_code == 200 and st()["status"] == "running" and not st()["has_output"]
    assert net.lease(a2) is None                                                      # one owner can't confirm themselves
    jc = net.lease(c)
    net.done(c, jc, b"3")                                                             # a wrong or dishonest answer
    assert st()["status"] == "running"
    net.done(b, net.lease(b), b"2")
    s = st()
    assert s["status"] == "done" and base64.b64decode(s["output_base64"]) == b"2" and s["price_koinu"] == str(2 * DOGE)
    owed = {r["owner_address"]: r["koinu"] for r in net.sql("SELECT * FROM dnode_usage")}
    assert owed == {address(0x101): 60_000_000, address(0x102): 60_000_000}           # nothing for the wrong answer, or for test jobs
    assert net.sql("SELECT checks_bad FROM network_nodes WHERE public_id=?", (c[0],))[0][0] == 1
    assert net.done(b, {"lease": "nope"}, b"2").status_code == 400
    assert net.done(c, jc, b"2").status_code == 400                                   # a lease works once


def test_new_nodes_must_pass_a_test_and_a_wrong_answer_ends_it(app, client, net):
    _, key = net.tenant("Acme")
    net.submit(key, "1+1")
    cheat = net.node(0x201, proven=False)
    j = net.lease(cheat)
    assert j["input"] == base64.b64encode(b"2+2").decode() and "test" not in json.dumps(j)     # nothing gives a test away
    net.done(cheat, j, b"5")
    assert net.lease(cheat) is None
    assert net.lease(net.node(0x202, proven=False))["input"] == base64.b64encode(b"2+2").decode()


def test_surprise_tests_catch_a_node_that_turns_bad(app, client, net, monkeypatch):
    import store.compute as C
    n = net.node(0x211)
    monkeypatch.setattr(C.secrets, "randbelow", lambda k: 0)
    net.done(n, net.lease(n), b"whatever")
    monkeypatch.setattr(C.secrets, "randbelow", lambda k: 1)
    _, key = net.tenant("Acme")
    net.submit(key, "1+1")
    assert net.lease(n) is None


def test_owner_limits_pause_and_opt_in(app, client, net):
    _, key = net.tenant("Acme")
    net.submit(key, "1+1")
    small = {"hardware": FULL["hardware"], "offer": {"cpu": 1, "ram_mb": 100, "kinds": ["all"]}}
    none = {"hardware": FULL["hardware"], "offer": {"cpu": 4, "ram_mb": 8000}}
    other = {"hardware": FULL["hardware"], "offer": {"cpu": 4, "ram_mb": 8000, "kinds": ["render"]}}
    for k, o in enumerate((small, none, other)):
        assert net.lease(net.node(0x300 + k, offer=o, proven=False)) is None
    n = net.node(0x310)
    with app.app_context():
        from store import network
        network.sync({n[0]: {"height": 1, "paused": True}})
    assert net.lease(n) is None


def test_lost_computers_dont_lose_jobs(app, client, net):
    a, b, c = net.node(0x401), net.node(0x402), net.node(0x403)
    _, key = net.tenant("Acme")
    jid = net.submit(key, "1+1")
    j = net.lease(a)                                                                  # and then its power goes out
    type(net).t += 1000
    net.done(b, net.lease(b), b"2")
    assert net.done(a, j, b"2").status_code == 400                                    # too late
    s = net.lease(c)
    net.done(c, s, b"", "stopped")                                                    # its owner paused it: no harm done
    net.done(c, net.lease(c), b"2")
    assert net.api(key, f"/jobs/{jid}").json["job"]["status"] == "done"
    # nobody at all: it fails after a day and costs nothing
    j2 = net.submit(key, "3+3")
    type(net).t += 2 * 86400
    with app.app_context():
        import store.compute as C
        C.tidy()
    s = net.api(key, f"/jobs/{j2}").json["job"]
    assert s["status"] == "failed" and s["price_koinu"] == "0"


def test_disagreement_and_crashing_programs_end(app, client, net):
    nodes = [net.node(0x500 + i) for i in range(9)]
    _, key = net.tenant("Acme")
    jid = net.submit(key, "1+1")
    for i, n in enumerate(nodes[:8]):
        net.done(n, net.lease(n), b"%d" % i)
    s = net.api(key, f"/jobs/{jid}").json["job"]
    assert s["status"] == "failed" and "agree" in s["detail"]
    jid = net.submit(key, "bad")
    for n in nodes[:3]:
        net.done(n, net.lease(n), b"", "failed")
    assert net.api(key, f"/jobs/{jid}").json["job"]["status"] == "failed"
    assert net.sql("SELECT COUNT(*) FROM dnode_usage")[0][0] == 0


def test_cancel_and_retry_safely(app, client, net):
    a = net.node(0x601)
    _, key = net.tenant("Acme")
    x = net.submit(key, "1+1", request_key="order-7")
    assert net.submit(key, "1+1", request_key="order-7") == x
    assert net.api(key, "/jobs", {"runner": "sum", "input": "9", "request_key": "order-7"}).status_code == 400
    j = net.lease(a)
    assert call(client, *a, f"{V1}/jobs/progress", {"lease": j["lease"], "percent": 40}).json["go_on"] is True
    assert net.api(key, f"/jobs/{x}/cancel", {}).json["ok"]
    assert call(client, *a, f"{V1}/jobs/progress", {"lease": j["lease"], "percent": 50}).json["go_on"] is False
    net.done(a, j, b"2")
    assert net.api(key, f"/jobs/{x}").json["job"]["status"] == "cancelled" and net.sql("SELECT COUNT(*) FROM dnode_usage")[0][0] == 0


def test_private_jobs_only_go_to_trusted_nodes(app, client, net):
    stranger, mine = net.node(0x701), net.node(0x702, trusted=True)
    _, key = net.tenant("Acme")
    jid = net.submit(key, "secret", private=True)
    assert net.lease(stranger) is None
    net.done(mine, net.lease(mine), b"ok")
    assert net.api(key, f"/jobs/{jid}").json["job"]["status"] == "done"


def test_accounts_cannot_see_or_touch_each_other(app, client, net):
    a, b = net.node(0x801), net.node(0x802)
    ta, ka = net.tenant("Acme")
    tb, kb = net.tenant("Bravo")
    jid = net.submit(ka, "private numbers")
    net.done(a, net.lease(a), b"r"); net.done(b, net.lease(b), b"r")
    assert net.api(kb, f"/jobs/{jid}").status_code == 404
    assert net.api(kb, f"/jobs/{jid}").data == net.api(kb, "/jobs/jdoesnotexist").data  # not even whether it exists
    assert net.api(kb, f"/jobs/{jid}/cancel", {}).json["ok"] is False
    assert net.api(kb, f"/jobs/{jid}/dispute", {"reason": "not mine at all"}).status_code == 400
    d = net.api(ka, "/datasets", {"name": "sales", "version": "1", "sha256": "11" * 32}).json["id"]
    assert net.api(kb, f"/datasets/{d}/consent", {"training": True}).status_code == 400
    with app.app_context():
        import store.cloud as K
        kid = net.sql("SELECT id FROM dnode_service_keys WHERE tenant_id=?", (ta["id"],))[0][0]
        assert not K.revoke_key(tb, kid)
        assert K.revoke_key(ta, kid)
    assert net.api(ka, f"/jobs/{jid}").status_code == 401
    # request keys are separate too
    _, kc = net.tenant("Charlie")
    x = net.submit(kb, "1", request_key="same")
    assert net.submit(kc, "2", request_key="same") != x


def test_keys_scopes_and_limits(app, client, net):
    import store.cloud as K
    t, key = net.tenant("Acme")
    for bad in ("", "Bearer x", key[:-1] + ("A" if key[-1] != "A" else "B"), "dk_" + "0" * 12 + "_" + "a" * 43):
        assert net.api(bad, "/jobs/x").status_code == 401
    assert key.split("_", 2)[2] not in str([tuple(r) for r in net.sql("SELECT * FROM dnode_service_keys")])
    with app.app_context():
        ro = K.new_key(t, "read", ["jobs:read"])
        with pytest.raises(K.CloudError):
            K.new_key(net.tenant("New", "pending")[0], "x", ["ai"])
    assert net.api(ro, "/jobs", {"runner": "sum", "input": "1"}).status_code == 401
    net.sql("UPDATE dnode_tenants SET credit_koinu=? WHERE id=?", (5 * DOGE, t["id"]))
    net.submit(key, "1"); net.submit(key, "2")
    assert "Credit limit" in net.api(key, "/jobs", {"runner": "sum", "input": "3"}).json["error"]
    net.sql("UPDATE dnode_tenants SET credit_koinu=?, daily_jobs=2 WHERE id=?", (500 * DOGE, t["id"]))
    assert "Daily" in net.api(key, "/jobs", {"runner": "sum", "input": "3"}).json["error"]
    net.sql("UPDATE dnode_tenants SET status='suspended'")
    assert net.api(key, "/jobs/x").status_code == 401


def test_runners_must_be_fixed_and_priced_right(app, net):
    import store.compute as C
    ok = dict(name="t2", kind="compute", image=IMG, command=[], cpu=1, ram_mb=128, seconds=10, price_koinu=10, pay_koinu=5, agree=2)
    with app.app_context():
        for bad in ({"image": "tool:latest"}, {"image": "tool"}, {"pay_koinu": 6}, {"kind": "shell"}, {"cpu": 0}, {"command": "rm"}, {"name": "sum"}, {"name": "../x"}, {"kind": "ai"}):
            with pytest.raises(C.JobError):
                C.add_runner(**{**ok, **bad})
        C.add_runner(**ok)


def _finish_one(net, key, a, b, text):
    jid = net.submit(key, text)
    net.done(a, net.lease(a), b"r"); net.done(b, net.lease(b), b"r")
    return jid


def test_money_adds_up_from_job_to_payout(app, client, net):
    import store.cloud as K
    a, b = net.node(0x901), net.node(0x902)
    t, key = net.tenant("Acme")
    good, bad = _finish_one(net, key, a, b, "one"), _finish_one(net, key, a, b, "two")
    bill = address(0xB1111)
    with app.app_context():
        from store.db import query
        inv = K.make_invoice(t)
        assert 4 * DOGE < inv["koinu"] < 4 * DOGE + 100_000
        with pytest.raises(K.CloudError):
            K.make_invoice(t)                                                          # one open invoice at a time
        status = lambda: query("SELECT status FROM dnode_invoices WHERE id=?", (inv["id"],), one=True)["status"]
        pay_to(app, bill, 4 * DOGE, "aa" * 32, conf=50)                                # not the exact amount
        assert K.check_invoices() == 0
        pay_to(app, bill, inv["koinu"], "bb" * 32, conf=1)                             # exact, but not confirmed enough
        assert K.check_invoices() == 0 and status() == "open"
        set_conf(app, bill, "bb" * 32, 6)
        assert K.check_invoices() == 1 and status() == "paid" and K.check_invoices() == 0

        # the second result was wrong: refunded as credit, and the work isn't paid
        K.dispute(t, bad, "the numbers are wrong")
        with pytest.raises(K.CloudError):
            K.dispute(t, bad, "again please")
        assert K.owed_to_owners() == []                                                # nobody is paid while customers can still object
        type(net).t += 8 * 86400
        assert {r["owner_address"]: r["koinu"] for r in K.owed_to_owners()} == {address(0x901): 60_000_000, address(0x902): 60_000_000}   # only the undisputed job
        d = query("SELECT id FROM dnode_disputes", one=True)["id"]
        K.resolve(d, True, "sorry")
        with pytest.raises(K.CloudError):
            K.resolve(d, True)
        with pytest.raises(K.CloudError):
            K.dispute(t, good, "too late for this one")

        sid = K.settle(address(0x901))
        with pytest.raises(K.CloudError):
            K.settle(address(0x901))                                                   # never twice
        with pytest.raises(K.CloudError):
            K.confirm_settlement(sid, "cc" * 32)                                       # no such payment
        pay_to(app, address(0x901), 59_999_999, "dd" * 32, conf=3)
        with pytest.raises(K.CloudError):
            K.confirm_settlement(sid, "dd" * 32)                                       # too little
        pay_to(app, address(0x901), 60_000_000, "ee" * 32, conf=3)
        K.confirm_settlement(sid, "ee" * 32)
        books = K.books()
        assert books["problems"] == [] and books["paid_owners"] == 60_000_000 and books["owed_owners"] == 60_000_000
        assert books["credits"] == 2 * DOGE and books["received"] == inv["koinu"]

    # the credit comes off the next invoice, and one payment can't settle two debts
    for x in ("three", "four"):
        _finish_one(net, key, a, b, x)
    type(net).t += 8 * 86400
    with app.app_context():
        inv2 = K.make_invoice(t)
        assert 2 * DOGE < inv2["koinu"] < 2 * DOGE + 100_000 and inv2["credit_koinu"] == 2 * DOGE
        s2 = K.settle(address(0x901))
        net.sql("UPDATE dnode_settlements SET koinu=60000000 WHERE id=?", (s2,))
        with pytest.raises(K.CloudError):
            K.confirm_settlement(s2, "ee" * 32)
        assert "settlements that don't match their work" in K.books()["problems"]       # and tampering shows


# ---------- AI ----------
def test_models_need_provenance_evaluation_and_approval(app, client, net):
    import store.aimodels as M
    import store.compute as C
    n1, n2 = net.node(0xA01), net.node(0xA02)
    _, key = net.tenant("Acme")
    with app.app_context():
        with pytest.raises(M.ModelError):
            M.register("doge-helper", "1.0", "aa" * 32, source="", license="MIT")
        mid = M.register("doge-helper", "1.0", "aa" * 32, "store", "example.org", "MIT")
        with pytest.raises(M.ModelError):
            M.register("doge-helper", "1.0", "bb" * 32, "store", "example.org", "MIT")   # versions never change
        with pytest.raises(M.ModelError):
            M.approve(mid, 1)                                                          # not evaluated
        M.set_evaluation(mid, {"accuracy": 0.9})
        run = dict(name="helper-run", kind="ai", image=IMG, command=[], cpu=2, ram_mb=1024, seconds=60, price_koinu=DOGE, pay_koinu=DOGE // 2, model_id=mid)
        with pytest.raises(C.JobError):
            C.add_runner(**run)                                                        # not approved
        M.approve(mid, 1)
        C.add_test(C.add_runner(**run), b"hi", b"wow")
        with pytest.raises(M.ModelError):
            M.set_evaluation(mid, {"accuracy": 1})
        net.sql("UPDATE dnode_runners SET active=0 WHERE name='sum'")
    assert net.api(key, "/models").json["models"][0]["name"] == "doge-helper"
    for n in (n1, n2):
        net.done(n, net.lease(n), b"wow")                                              # each runner has its own test
    jid = net.api(key, "/ai", {"model": "doge-helper", "prompt": "much question"}).json["id"]
    for n in (n1, n2):
        net.done(n, net.lease(n), b"such answer")
    assert base64.b64decode(net.api(key, f"/jobs/{jid}").json["job"]["output_base64"]) == b"such answer"
    tiny = net.node(0xA03, offer={"hardware": FULL["hardware"], "offer": {"cpu": 1, "ram_mb": 512, "kinds": ["all"]}}, proven=False)
    net.api(key, "/ai", {"model": "doge-helper@1.0", "prompt": "again"})
    assert net.lease(tiny) is None                                                     # not enough memory for this model
    with app.app_context():
        M.retire(mid)
    assert net.lease(n1) is None and net.api(key, "/ai", {"model": "doge-helper", "prompt": "x"}).status_code == 400


def test_nothing_trains_on_data_without_its_owners_consent(app, client, net):
    import store.aimodels as M
    import store.compute as C
    stranger, mine = net.node(0xB01), net.node(0xB02, trusted=True)
    ta, ka = net.tenant("Acme")
    _, kb = net.tenant("Bravo")
    data = b"our customers"
    sha = hashlib.sha256(data).hexdigest()
    with app.app_context():
        C.add_test(C.add_runner("tuner", "train", IMG, [], 1, 256, 600, DOGE, DOGE // 2, 1), b"t", b"T")
        net.sql("UPDATE dnode_runners SET active=0 WHERE name='sum'")
    net.done(mine, net.lease(mine), b"T"); net.done(stranger, net.lease(stranger), b"T")
    d = net.api(ka, "/datasets", {"name": "customers", "version": "1", "sha256": sha, "keep_days": 30}).json["id"]
    go = lambda key, text=data.decode(): net.api(key, "/train", {"runner": "tuner", "dataset": d, "input": text})
    assert go(ka).status_code == 400                                                   # off until the owner says yes
    net.api(ka, f"/datasets/{d}/consent", {"training": True})
    assert go(kb).status_code == 400                                                   # someone else's data
    assert go(ka, "other data").status_code == 400                                     # not the registered version
    assert net.api(ka, "/jobs", {"runner": "tuner", "input": "x"}).status_code == 400  # no way around the rules
    jid = go(ka).json["id"]
    assert net.lease(stranger) is None
    net.done(mine, net.lease(mine), b"weights")
    mid = net.api(ka, "/models", {"job": jid, "name": "acme-model", "version": "1", "license": "private"}).json["id"]
    m = net.sql("SELECT * FROM dnode_models WHERE id=?", (mid,))[0]
    assert m["status"] == "draft" and m["sha256"] == hashlib.sha256(b"weights").hexdigest() and json.loads(m["datasets"]) == [d]
    assert json.loads(m["training"])["input_sha256"] == sha
    assert net.api(kb, "/models", {"job": jid, "name": "stolen", "version": "1", "license": "x"}).status_code == 400
    with app.app_context():
        with pytest.raises(M.ModelError):
            M.may_train(None, [d], public=True)                                        # a public model needs its own permission
        M.set_consent(ta, d, True, True)
        M.may_train(None, [d], public=True)
        M.set_consent(ta, d, False, True)                                              # taking consent back takes both back
        with pytest.raises(M.ModelError):
            M.may_train(None, [d], public=True)
        import store.aimodels
        store.aimodels.now, keep = (lambda: 10**11), store.aimodels.now
        try:
            M.set_consent(ta, d, True, False)
            with pytest.raises(M.ModelError):
                M.may_train(ta, [d], public=False)                                     # past its keep-until date
        finally:
            store.aimodels.now = keep
    # this account's private model isn't offered to others
    with app.app_context():
        M.set_evaluation(mid, {"ok": 1}); M.approve(mid, 1)
        C.add_runner("acme-run", "ai", IMG, [], 1, 256, 60, DOGE, 1, 1, model_id=mid)
    assert [x["name"] for x in net.api(ka, "/models").json["models"]] == ["acme-model"] and net.api(kb, "/models").json["models"] == []
    assert net.api(kb, "/ai", {"model": "acme-model", "prompt": "x"}).status_code == 400


# ---------- pages ----------
def test_pages(app, client, net):
    from test_dogeworld import _login
    assert client.get("/infrastructure").status_code == 302 and client.get("/admin/dnode-services").status_code == 302
    a = _login(client, 0x6A9)
    post(client, "/infrastructure", {"action": "open", "name": "Much <b>Biz</b>"})
    assert b"reviewing your account" in client.get("/infrastructure").data and client.get("/admin/dnode-services").status_code == 403
    net.sql("UPDATE users SET role='admin' WHERE wallet_address=?", (a,))
    tid = net.sql("SELECT id FROM dnode_tenants")[0][0]
    post(client, "/admin/dnode-services", {"action": "tenant", "id": tid, "status": "active", "daily": "10", "credit": "25"})
    page = post(client, "/infrastructure", {"action": "key", "label": "srv", "scopes": ["jobs:write", "jobs:read"]}).data.decode()
    key = page.split("<code>dk_")[1].split("</code>")[0]
    assert "dk_" + key not in client.get("/infrastructure").data.decode()              # shown once
    n1, n2 = net.node(0xC01), net.node(0xC02)
    jid = _finish_one(net, "dk_" + key, n1, n2, "x")
    post(client, "/infrastructure", {"action": "invoice"})
    post(client, "/infrastructure", {"action": "dispute", "job": jid, "reason": "wrong answer"})
    page = client.get("/infrastructure").data.decode()
    assert jid in page and "DN-" in page and "dispute open" in page
    admin = client.get("/admin/dnode-services").data.decode()
    assert "wrong answer" in admin and "matches finished, checked work" in admin
    for d in ({"action": "runner", "name": "r2", "kind": "compute", "image": IMG, "command": '["x"]', "cpu": "1", "ram": "128", "seconds": "5", "price": "1", "pay": "0.4", "agree": "2"},
              {"action": "model", "name": "m1", "version": "1", "sha256": "ab" * 32, "family": "store", "source": "s", "license": "MIT", "evaluation": '{"a":1}'},
              {"action": "dispute", "id": "1", "refund": "0"}, {"action": "runner", "name": "broken"}):
        assert post(client, "/admin/dnode-services", d).status_code == 302
    admin = client.get("/admin/dnode-services").data.decode()
    assert "r2" in admin and "m1" in admin and "upheld" in admin and "needs a test" in admin
