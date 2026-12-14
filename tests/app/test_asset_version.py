import importlib.util, pathlib, re

ROOT = pathlib.Path(__file__).resolve().parents[2]


def test_dogeworld_page_uses_versioned_assets(app, client):
    ver = app.config["ASSET_VERSION"]
    assert re.fullmatch(r"[0-9a-f]{10}", ver)
    r = client.get(f"/static/v/{ver}/dogeworld/main.js")
    assert r.status_code == 200 and b"import" in r.data
    assert "immutable" in r.headers.get("Cache-Control", "") or r.cache_control.max_age >= 86400
    # relative imports resolve under the same versioned folder
    assert client.get(f"/static/v/{ver}/dogeworld/fight-ui.js").status_code == 200
    assert client.get(f"/static/v/{ver}/../app.py").status_code == 404


def test_nginx_injector_adds_versioned_static():
    spec = importlib.util.spec_from_file_location("inj", ROOT / "deploy/gce/nginx_add_dogeworld.py")
    inj = importlib.util.module_from_spec(spec); spec.loader.exec_module(inj)
    site = """server {
    listen 80;
    location /static/ { alias /opt/dogecoin-store/store/static/; expires 7d; }
    location / {
        proxy_pass http://127.0.0.1:5080;
    }
}
"""
    out, changed = inj.add(site)
    assert changed
    assert "alias /opt/dogecoin-store/store/static/$1;" in out
    assert out.index("/static/v/") < out.index("location / {")
    assert out.index("/network/hub/") < out.index("location / {") and "location ^~ /network/internal/ { return 404; }" in out
    again, changed2 = inj.add(out)
    assert not changed2 and again == out
