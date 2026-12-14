"""Studio: projects belong to their owner, pictures are checked (PNG, exact size), pieces are unique, ÐWallet reads
them only with the export token."""
import base64
import io

from PIL import Image

from conftest import csrf
from test_dogeworld import _login


def _png(size=32, color=(200, 160, 60, 255), dot=None):
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    im.putpixel((1, 1), color)
    if dot:
        im.putpixel(dot, (255, 255, 255, 255))
    b = io.BytesIO(); im.save(b, "PNG")
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


def test_studio_flow(app, client):
    _login(client, 0x57D1)
    r = client.post("/studio/", data={"_csrf": csrf(client), "name": "Punk Pups", "size": "32"})
    assert r.status_code == 302
    pid = r.headers["Location"].rstrip("/").split("/")[-1]
    page = client.get(f"/studio/{pid}").data.decode()
    assert "st-cv" in page and "Punk Pups" in page
    api = lambda path, body: client.post(f"/studio/api/{pid}{path}", json=body, headers={"X-CSRF-Token": csrf(client)})
    layers = [{"name": "Fur", "traits": [{"name": "Gold", "weight": 100, "png": _png()}]},
              {"name": "Hat", "optional": 1, "traits": [{"name": "Cap", "weight": 50, "png": _png(dot=(5, 5))}]}]
    assert api("/save", {"name": "Punk Pups", "layers": layers}).status_code == 200
    assert "32×32" in api("/save", {"name": "x", "layers": [{"name": "Fur", "traits": [{"name": "a", "weight": 1, "png": _png(16)}]}]}).json["error"]
    assert api("/save", {"layers": [{"name": "Fur", "traits": [{"name": "a", "weight": 1, "png": "data:image/jpeg;base64,AA"}]}]}).status_code == 400
    items = [{"n": 1, "traits": {"Fur": "Gold", "Hat": "None"}, "png": _png()}, {"n": 2, "traits": {"Fur": "Gold", "Hat": "Cap"}, "png": _png(dot=(5, 5))}]
    assert api("/items", {"start": True, "items": items}).status_code == 200
    assert "identical" in api("/items", {"items": [{"n": 3, "traits": {}, "png": _png()}]}).json["error"]
    url = client.get(f"/studio/api/{pid}/export").json["url"]
    token = url.split("#studio=")[1].split(".", 1)[1]
    assert client.get(f"/wallet/api/studio/{pid}?t=wrong").status_code == 404
    got = client.get(f"/wallet/api/studio/{pid}?t={token}").json
    assert got["name"] == "Punk Pups" and [i["n"] for i in got["items"]] == [1, 2] and got["items"][1]["traits"]["Hat"] == "Cap"
    r = client.post(f"/wallet/api/studio/{pid}/inscribed", json={"t": token, "n": 1, "inscription": "ab" * 32 + "i0"}, headers={"X-CSRF-Token": csrf(client)})
    assert r.status_code == 200
    assert "already inscribed" in api("/items", {"start": True, "items": items}).json["error"]
    # someone else can't open or change it
    other = app.test_client()
    _login(other, 0x57D2)
    assert other.get(f"/studio/{pid}").status_code == 404
    assert other.post(f"/studio/api/{pid}/save", json={"layers": []}, headers={"X-CSRF-Token": csrf(other)}).status_code == 404
