"""Studio: design pixel-art collections (trait layers -> unique pieces) to inscribe and drop.

Layers and generated pieces are stored here as small PNGs; drawing and generating happen in the browser.
ÐWallet (on its own host) reads a project's pieces with the project's export token, inscribes them and reports
back which inscription each piece became.
"""
import base64
import hashlib
import io
import json
import secrets

from PIL import Image

from .db import execute, now, query

SIZES = (16, 24, 32, 48, 64)
MAX_LAYERS, MAX_TRAITS, MAX_ITEMS = 12, 40, 2000
TRAIT_BYTES, ITEM_BYTES = 6000, 12000


class StudioError(Exception):
    pass


def _png(data_url, size, limit):
    if not isinstance(data_url, str) or not data_url.startswith("data:image/png;base64,"):
        raise StudioError("Pictures must be PNG.")
    try:
        raw = base64.b64decode(data_url.split(",", 1)[1], validate=True)
    except ValueError:
        raise StudioError("Bad picture data.")
    if len(raw) > limit:
        raise StudioError("A picture is too big.")
    try:
        im = Image.open(io.BytesIO(raw), formats=("PNG",))
        im.verify()
        im = Image.open(io.BytesIO(raw), formats=("PNG",))
    except Exception:
        raise StudioError("Bad picture data.")
    if im.format != "PNG" or im.size != (size, size):
        raise StudioError(f"Pictures must be {size}×{size} PNG.")
    return raw


def create(user, name, size):
    size = int(size)
    if size not in SIZES:
        raise StudioError("Pick a size.")
    name = str(name or "").strip()[:60] or "My collection"
    pid = secrets.token_urlsafe(8)
    execute("INSERT INTO studio_projects(public_id, user_id, name, size, export_token, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
            (pid, user["id"], name, size, secrets.token_urlsafe(18), now(), now()))
    return pid


def get(pid, user=None, token=None):
    r = query("SELECT * FROM studio_projects WHERE public_id=?", (str(pid),), one=True)
    if not r:
        return None
    if user is not None and r["user_id"] != user["id"]:
        return None
    if token is not None and not secrets.compare_digest(str(token), r["export_token"]):
        return None
    return r


def mine(user):
    return query("SELECT p.*, (SELECT COUNT(*) FROM studio_items i WHERE i.project_id=p.id) AS items, "
                 "(SELECT COUNT(*) FROM studio_items i WHERE i.project_id=p.id AND i.inscription_id IS NOT NULL) AS inscribed "
                 "FROM studio_projects p WHERE user_id=? ORDER BY updated_at DESC", (user["id"],))


def save_layers(p, name, layers):
    if not isinstance(layers, list) or len(layers) > MAX_LAYERS:
        raise StudioError(f"Up to {MAX_LAYERS} layers.")
    clean = []
    for L in layers:
        traits = L.get("traits") if isinstance(L, dict) else None
        if not isinstance(traits, list) or len(traits) > MAX_TRAITS:
            raise StudioError(f"Up to {MAX_TRAITS} traits per layer.")
        out = []
        for t in traits:
            if not isinstance(t, dict):
                raise StudioError("Bad trait.")
            _png(t.get("png"), p["size"], TRAIT_BYTES)
            w = int(t.get("weight") or 0)
            if not 0 <= w <= 10000:
                raise StudioError("Rarity weights go from 0 to 10000.")
            out.append({"name": str(t.get("name") or "").strip()[:40] or "Trait", "weight": w, "png": t["png"]})
        clean.append({"name": str(L.get("name") or "").strip()[:40] or "Layer", "optional": int(L.get("optional") or 0), "traits": out})
    execute("UPDATE studio_projects SET name=?, layers=?, updated_at=? WHERE id=?",
            (str(name or p["name"]).strip()[:60] or p["name"], json.dumps(clean), now(), p["id"]))


def save_items(p, items, start=False):
    """Generated pieces, in batches. start=True clears earlier ones (a new generation) unless some are inscribed."""
    if start:
        if query("SELECT 1 FROM studio_items WHERE project_id=? AND inscription_id IS NOT NULL", (p["id"],), one=True):
            raise StudioError("Some pieces are already inscribed: this collection can't be regenerated.")
        execute("DELETE FROM studio_items WHERE project_id=?", (p["id"],))
    if not isinstance(items, list) or len(items) > 200:
        raise StudioError("Send up to 200 pieces at a time.")
    have = query("SELECT COUNT(*) c FROM studio_items WHERE project_id=?", (p["id"],), one=True)["c"]
    if have + len(items) > MAX_ITEMS:
        raise StudioError(f"Up to {MAX_ITEMS} pieces per collection.")
    seen = {r["h"] for r in query("SELECT png AS h FROM studio_items WHERE project_id=?", (p["id"],))}
    seen = {hashlib.sha256(h).hexdigest() for h in seen}
    for it in items:
        raw = _png(it.get("png"), p["size"], ITEM_BYTES)
        h = hashlib.sha256(raw).hexdigest()
        if h in seen:
            raise StudioError("Two pieces are identical.")
        seen.add(h)
        n = int(it.get("n"))
        traits = it.get("traits") if isinstance(it.get("traits"), dict) else {}
        execute("INSERT INTO studio_items(project_id, n, traits, png) VALUES (?,?,?,?)",
                (p["id"], n, json.dumps({str(k)[:40]: str(v)[:40] for k, v in traits.items()}), raw))
    execute("UPDATE studio_projects SET updated_at=? WHERE id=?", (now(), p["id"]))


def items(p, with_png=True):
    out = []
    for r in query("SELECT * FROM studio_items WHERE project_id=? ORDER BY n", (p["id"],)):
        d = {"n": r["n"], "traits": json.loads(r["traits"]), "inscription": r["inscription_id"]}
        if with_png:
            d["png"] = base64.b64encode(r["png"]).decode()
        out.append(d)
    return out


def mark_inscribed(p, n, inscription_id):
    if not isinstance(inscription_id, str) or len(inscription_id) > 80 or "i" not in inscription_id:
        raise StudioError("Bad inscription id.")
    execute("UPDATE studio_items SET inscription_id=? WHERE project_id=? AND n=? AND inscription_id IS NULL", (inscription_id, p["id"], int(n)))
