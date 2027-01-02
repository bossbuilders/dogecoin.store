"""ÐSocial's page: closed until opened, on its own address in production, and able to reach only its relays."""
import json
import posixpath
import re

from store.views.social import FILES, ROOT, preview_code

RELAYS = "wss://a.example/dsocial, wss://b.example/dsocial,http://bad,wss://x/;script-src *"


def _open(app):
    app.config["SOCIAL_RELAYS"] = RELAYS
    with app.app_context():
        from store import settings
        settings.set_value("social_enabled", "1")


def test_closed_until_an_admin_opens_it(app, client):
    assert client.get("/social/").status_code == 404
    app.config["SOCIAL_RELAYS"] = RELAYS
    assert client.get("/social/").status_code == 404 and client.get("/social/js/app/app.mjs").status_code == 404
    with app.app_context():
        code = preview_code()
    assert client.get("/social/?preview=wrong").status_code == 404
    assert client.get("/social/?preview=" + code).status_code == 200
    assert app.test_client().get("/social/").status_code == 404          # the link opens it for that browser only


def test_page_reaches_its_relays_and_nothing_else(app, client):
    _open(app)
    r = client.get("/social/")
    csp = r.headers["Content-Security-Policy"]
    assert "connect-src wss://a.example wss://b.example;" in csp and "script-src 'self';" in csp and "frame-ancestors 'none'" in csp
    config = json.loads(re.search(r'data-config="([^"]*)"', r.get_data(as_text=True))[1].replace("&#34;", '"'))
    assert config["relays"] == ["wss://a.example/dsocial", "wss://b.example/dsocial"]
    assert not [s for s in re.findall(r"<script\b([^>]*)>", r.get_data(as_text=True)) if "src=" not in s]


def test_every_file_is_there_and_no_other(app, client):
    _open(app)
    for name in FILES:
        r = client.get("/social/js/" + name)
        assert r.status_code == 200 and r.mimetype in ("text/javascript", "text/css"), name
        for ref in re.findall(r"""from ['"](\.[^'"]+)['"]""", r.get_data(as_text=True)):       # every import can be fetched too
            assert client.get(posixpath.normpath(f"/social/js/{posixpath.dirname(name)}/{ref}")).status_code == 200, (name, ref)
    for bad in ("relay/main.mjs", "../config.py", "app/../../store/config.py", "app/"):
        assert client.get("/social/js/" + bad).status_code == 404
    assert (ROOT / "dsocial").is_dir()


def test_production_needs_its_own_address(app, client):
    _open(app)
    app.config.update(ENV="production", PUBLIC_BASE_URL="https://dogecoin.store")
    on = lambda host, path="/social/": client.get(path, base_url=f"https://{host}")
    assert on("dogecoin.store").status_code == 404
    app.config["SOCIAL_HOST"] = "social.dogecoin.store"
    assert on("dogecoin.store").headers["Location"] == "https://social.dogecoin.store/social/"
    assert on("social.dogecoin.store").status_code == 200
    assert on("social.dogecoin.store", "/account/").headers["Location"] == "/social/"       # the shop isn't served there
