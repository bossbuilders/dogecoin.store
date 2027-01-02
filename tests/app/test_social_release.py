"""Signed releases of the ÐSocial app: made by dsocial/release/release.py, and opened by a ÐNode only when the right people signed."""
import base64
import importlib.util
import json
import re
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "dsocial" / "release" / "release.py"
PASS = "five random words go here"
RELAYS = ["wss://a.example/dsocial", "wss://b.example/dsocial"]


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


T = _load(TOOL, "release_tool")
SEEDS = [bytes([i]) * 32 for i in range(1, 6)]
PUBS = [T.ed_public(s).hex() for s in SEEDS]


def put(label, text, who):
    return {PUBS[i]: base64.b64encode(T.ed_sign(SEEDS[i], f"{label}\n{text}".encode())).decode() for i in who}


def signers(n, keys, need, by):
    text = T.dump({"v": 1, "n": n, "need": need, "keys": sorted(PUBS[i] for i in keys)})
    return {"text": text, "sigs": put("DSOCIAL-SIGNERS:v1", text, by)}


FIRST = signers(1, (0, 1, 2), 2, (0, 1))
FP = T.text_print(FIRST["text"])


def release(version="0.1.0", by=(0, 1), chain=(FIRST,), files=None, change=lambda box: None, **more):
    files = {"index.html": b"<main data-config=\"{{config}}\"></main>{{version}} {{print}}", "app/app.mjs": b"// " + version.encode(), **(files or {})}
    m = {"v": 1, "app": "dsocial", "version": version, "source": "0" * 40, "config": {"relays": [], "og": "https://og.example", "dw": "https://dw.example"},
         "files": {k: T.hashlib.sha256(v).hexdigest() for k, v in files.items()}, **more}
    text = T.dump(m)
    box = {"release": text, "sigs": put("DSOCIAL-RELEASE:v1", text, by), "signers": list(chain), "files": {k: base64.b64encode(v).decode() for k, v in files.items()}}
    change(box)
    return T.dump(box).encode()


def test_everyone_checks_releases_the_same_way():
    cut = lambda p, name: (ROOT / p).read_text().split(f"# --- {name}")[1].split(f"# --- end {name}")[0]
    assert cut("dsocial/release/release.py", "app release") == cut("deploy/node/dnode.py", "app release")
    assert cut("dsocial/release/release.py", "ed25519") == cut("store/ed25519.py", "ed25519")


def test_only_enough_of_the_right_signers():
    assert T.read_release(release(), root=FP)["version"] == "0.1.0"
    swap = lambda box: box["files"].update({"app/app.mjs": base64.b64encode(b"steal()").decode()})
    extra = lambda box: box["files"].update({"evil.js": ""})
    edit = lambda box: box.update(release=box["release"].replace("0.1.0", "0.2.0"))
    for why, raw in {
        "one signature": release(by=(0,)), "none": release(by=()), "a stranger": release(by=(0, 3)), "changed file": release(change=swap), "added file": release(change=extra),
        "changed text": release(change=edit), "no signers": release(chain=()), "another app": release(app="dwallet"),
        "the same signature under two names": release(by=(0,), change=lambda b: b["sigs"].update({PUBS[1]: b["sigs"][PUBS[0]]})),
        "signers made by a thief": release(by=(3, 4), chain=(signers(1, (3, 4), 2, (3, 4)),)),
        "a signature for something else": release(change=lambda b: b.update(sigs=put("DSOCIAL-SIGNERS:v1", b["release"], (0, 1)))),
        "a bad relay": release(config={"relays": ["wss://x/;script-src *"], "og": "https://a", "dw": "https://a"}),
        "odd shapes": b"[]", "not json": b"x", "nothing": b"", "deep": b"[" * 100000, "list of sigs": release(change=lambda b: b.update(sigs=[PUBS[0], PUBS[1]])),
        "null": release(change=lambda b: b.update(signers=None)), "bad base64": release(change=lambda b: b["files"].update({"app/app.mjs": "***"})), "too big": b" " * (T.RELEASE_MAX + 1),
    }.items():
        with pytest.raises(ValueError):
            pytest.fail(f"took: {why} {T.read_release(raw, root=FP)}")
    for no in (None, "", "0" * 64):
        with pytest.raises(ValueError, match="other signers"):
            T.read_release(release(), root=no)


def test_never_an_older_or_a_second_version():
    r = T.read_release(release("0.10.0"), root=FP)
    have = {"version": r["version"], "print": r["print"]}
    assert T.read_release(release("0.10.0"), pin=r["pin"], have=have)["print"] == r["print"]
    assert T.read_release(release("0.11.0"), pin=r["pin"], have=have)["version"] == "0.11.0"
    with pytest.raises(ValueError, match="older"):
        T.read_release(release("0.9.0"), pin=r["pin"], have=have)
    with pytest.raises(ValueError, match="different"):
        T.read_release(release("0.10.0", files={"app/new.mjs": b"x"}), pin=r["pin"], have=have)


def test_signers_change_only_when_the_old_ones_agree():
    both = signers(2, (2, 3, 4), 2, (0, 1, 2, 3))                # the old (0, 1) and the new (2, 3) signed
    third = signers(3, (3, 4), 1, (2, 3))
    pin = T.read_release(release(), root=FP)["pin"]
    new = T.read_release(release("0.2.0", by=(2, 3), chain=(FIRST, both)), pin=pin)
    assert json.loads(new["pin"])["n"] == 2
    assert json.loads(T.read_release(release("0.3.0", by=(4,), chain=(FIRST, both, third)), pin=pin)["pin"])["n"] == 3     # a computer that missed one
    assert json.loads(T.read_release(release("0.3.0", by=(4,), chain=(FIRST, both, third)), root=FP)["pin"])["n"] == 3     # a new computer
    for chain in ((FIRST, signers(2, (3, 4), 2, (3, 4))), (FIRST, signers(2, (3, 4), 2, (0, 3, 4))), (FIRST, signers(2, (2, 3), 2, (0, 1))), (FIRST, third)):
        with pytest.raises(ValueError):
            T.read_release(release("0.2.0", by=(3, 4), chain=chain), pin=pin)
    with pytest.raises(ValueError, match="signed by enough"):    # a key that was replaced no longer counts
        T.read_release(release("0.4.0", by=(0, 1), chain=(FIRST,)), pin=new["pin"])


def test_the_tool_from_key_to_checked_release(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(T, "LOCK_ROUNDS", 1000)
    answers = []
    monkeypatch.setattr(T.getpass, "getpass", lambda *_: PASS)
    monkeypatch.setattr("builtins.input", lambda *_: answers.pop(0))

    def run(*argv):
        monkeypatch.setattr("sys.argv", ["release.py", *map(str, argv)])
        T.main()
        return capsys.readouterr().out
    pubs = [run("key", "--out", tmp_path / f"{n}.dsocial-key").strip().splitlines()[-1] for n in "abc"]
    kept = json.loads((tmp_path / "a.dsocial-key").read_text())
    assert (tmp_path / "a.dsocial-key").stat().st_mode & 0o077 == 0 and T.ed_public(bytes.fromhex(kept["locked"])).hex() != kept["public"]
    with pytest.raises(SystemExit, match="Wrong passphrase"):
        T.open_key(tmp_path / "a.dsocial-key", "something else entirely")
    with pytest.raises(SystemExit, match="gets shared"):                      # never inside the code
        run("key", "--out", ROOT / "x.dsocial-key")
    who, out = tmp_path / "signers.json", tmp_path / "app.json"
    said = run("signers", *[x for p in pubs for x in ("--key", p)], "--need", 2, "--out", who)
    root = re.sub(r"\s", "", said.splitlines()[-1]).lower()
    for n in "ab":
        answers.append("yes")
        run("sign", who, "--key", tmp_path / f"{n}.dsocial-key")
    a, b = run("pack", "--signers", who, "--out", out), run("pack")
    assert a == b                                                             # anyone who builds the same commit gets the same
    mark = a.split("Fingerprint: ")[1].strip()
    answers.append("0000 0000 0000 0000")
    with pytest.raises(SystemExit, match="isn't this release"):
        run("sign", out, "--key", tmp_path / "a.dsocial-key")
    answers.append(mark[:19])
    assert "1 of the 2" in run("sign", out, "--key", tmp_path / "a.dsocial-key")
    with pytest.raises(SystemExit, match="NOT GENUINE"):
        run("check", out, "--root", root)
    answers.append(mark[:19])
    run("sign", out, "--key", tmp_path / "c.dsocial-key")
    assert "exactly the public code" in run("check", out, "--root", root, "--source")
    got = T.read_release(out.read_bytes(), root=root)["files"]
    from store.views.social import FILES
    assert {*FILES} <= {*got}, "a file the app needs isn't in the release: add it to PARTS in dsocial/release/release.py"


@pytest.fixture
def node(tmp_path, monkeypatch):
    monkeypatch.setenv("DNODE_HOME", str(tmp_path / "home"))
    mod = _load(ROOT / "deploy" / "node" / "dnode.py", "dnode_app")
    mod.save({"store": "https://dogecoin.store"})
    mod.web = {}                                                              # what each place serves
    monkeypatch.setattr(mod, "download", lambda url, most=0: mod.web.get("github" if "githubusercontent" in url else "store"))

    def run(*argv):
        monkeypatch.setattr("sys.argv", ["dnode.py", "app", *argv])
        mod.main()
    mod.cli = run
    return mod


def test_node_opens_only_signed_code_and_keeps_it(node, capsys):
    with pytest.raises(SystemExit, match="Nobody signs"):
        node.cli("--on")
    node.web = {"store": release(by=(0,))}
    with pytest.raises(SystemExit, match="can't be opened"):
        node.cli("--on", "--signers", FP)
    assert "REFUSED the release from the store" in capsys.readouterr().out and "app" not in node.load() and not Path(node.APP_FILE).exists()
    node.web = {"store": release("0.1.0"), "github": release("0.2.0")}
    node.cli("--on", "--signers", FP.upper(), "--relay", RELAYS[0], "--relay", RELAYS[1])
    assert "Installed: ÐSocial 0.2.0" in capsys.readouterr().out               # the newest of the two
    node.web = {"store": release("0.3.0", by=(3, 4), chain=(signers(1, (3, 4), 2, (3, 4)),)), "github": release("0.1.0")}
    with pytest.raises(SystemExit):
        node.cli("--update")                                                  # a store that was broken into changes nothing
    assert node.load()["app"]["have"]["version"] == "0.2.0" and node.app_open(node.load())["version"] == "0.2.0"
    with pytest.raises(SystemExit, match="already trusts other signers"):
        node.cli("--on", "--signers", "0" * 64)
    with pytest.raises(SystemExit, match="isn't a relay"):
        node.cli("--relay", "wss://x/;script-src")
    node.cli("--off")
    assert "app" not in node.load() and not Path(node.APP_FILE).exists()


def _get(path, host="127.0.0.1:5091"):
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(urllib.request.Request("http://127.0.0.1:5091" + path, headers={"Host": host}), timeout=5) as r:
            return r.status, r.headers, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, ""


def test_node_serves_the_signed_app_to_this_computer_only(node, monkeypatch):
    node.web = {"store": release()}
    node.cli("--on", "--signers", FP, "--relay", RELAYS[0], "--relay", RELAYS[1])
    role = node.AppRole()
    role.tick(node.load())
    try:
        assert role.server.server_address == ("127.0.0.1", 5091)
        st, h, page = _get("/")
        assert st == 200 and "0.1.0" in page and "{{" not in page and "&quot;https://dw.example&quot;" in page
        csp = h["Content-Security-Policy"]
        assert "script-src 'self';" in csp and "connect-src wss://a.example wss://b.example;" in csp and "frame-ancestors 'none'" in csp
        assert _get("/app/app.mjs")[2] == "// 0.1.0" and _get("/app/app.mjs")[1]["Content-Type"] == "text/javascript"
        assert [_get(p)[0] for p in ("/../config.json", "/config.json", "/%2e%2e/node.key", "/app/")] == [404] * 4
        assert _get("/", host="evil.example:5091")[0] == 421                  # another website's name pointed at this computer
        # someone changes the file on this computer: the app closes instead of opening it
        Path(node.APP_FILE).write_bytes(release(change=lambda b: b["files"].update({"app/app.mjs": ""})))
        role.tick(node.load())
        assert role.server is None and role.release is None
        # the daily look finds a newer one
        node.web = {"store": release("0.2.0")}
        role.asked = 0
        role.tick(node.load())
        assert _get("/app/app.mjs")[2] == "// 0.2.0"
        node.web, role.asked = {"store": release("0.3.0")}, 0
        node.cli("--auto", "no")
        role.tick(node.load())
        assert role.release["version"] == "0.2.0"
    finally:
        node.cli("--off")
        role.tick(node.load())
    assert role.server is None


def test_store_passes_on_the_signed_release(client):
    f = ROOT / "dsocial" / "release" / "dsocial-app.json"
    r = client.get("/network/dsocial-app.json")
    assert r.status_code == (200 if f.exists() else 404)
    if f.exists():                                                            # once there is one, it must be genuine
        mod = _load(ROOT / "deploy" / "node" / "dnode.py", "dnode_root")
        assert mod.APP_ROOT and T.read_release(r.data, root=mod.APP_ROOT)


def test_wallet_lets_a_nodes_copy_ask_about_devices_only(app, client):
    from store import settings
    page = lambda: client.get("/wallet/connect").get_data(as_text=True)
    assert 'data-node=""' in page()
    with app.app_context():
        settings.set_value("social_enabled", "1")
    assert 'data-node="http://127.0.0.1:5091"' in page()
    assert "127.0.0.1:5091" not in re.search(r"data-origins='([^']*)'", page())[1]
    js = (ROOT / "store/static/wallet/connect.js").read_text()
    assert "e.origin === node && a.kind === 'social'" in js
