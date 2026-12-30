"""DogeAI Artist: AI-designed pixel-art layers for Studio collections, paid with Artist credits.

  * Credits come only from a PAID order of a product with `artist_credits` set (like the Game Pass), and are spent
    when a job starts; a job that fails gives them back.
  * Base character: generated once per collection and kept (full size) so traits can be drawn onto the same figure.
  * Trait: the image model edits the base ("add a red cap, change nothing else"); both are turned into N×N pixel art
    and only the pixels that changed become the trait, so every trait lines up with the base automatically.
  * Background: a full scene, pixelated.
  * Safety: prompts naming known brands/characters are refused, every prompt and every result goes through OpenAI's
    free moderation check, and the style instructions ask for original designs only.
"""
import base64
import io
import json
import re
import secrets
import threading

import requests
from flask import current_app
from PIL import Image

from . import settings
from .db import execute, get_db, now, query

KINDS = ("base", "trait", "background")
BLOCKED = re.compile(r"\b(disney|marvel|pixar|nintendo|pok[eé]mon|pikachu|mario|zelda|sonic|mickey|minnie|batman|superman|spider-?man|"
                     r"avengers|star ?wars|yoda|darth|harry potter|hogwarts|simpsons|bart|homer simpson|shrek|minecraft|fortnite|"
                     r"roblox|hello kitty|sanrio|naruto|goku|dragon ?ball|one piece|spongebob|nike|adidas|gucci|louis vuitton|"
                     r"coca-?cola|pepsi|mcdonald|apple logo|tesla logo|nft punk|cryptopunk|bored ape|bayc|doginal dogs)\b", re.I)
STYLE = ("Original pixel-art game sprite, crisp flat colours, bold dark outline, no gradients, no text, no watermark, "
         "front-facing, centred, plenty of empty space around it. Must be an original design, not resembling any "
         "existing character, brand, logo or real person.")


class ArtistError(Exception):
    pass


# ---------- credits ----------
def balance(user_id, con=None):
    c = con or get_db()
    return c.execute("SELECT COALESCE(SUM(delta), 0) b FROM artist_credit_ledger WHERE user_id=?", (user_id,)).fetchone()["b"]


def _ledger(con, user_id, delta, reason, order_id=None, job_id=None):
    con.execute("INSERT INTO artist_credit_ledger(user_id, delta, reason, order_id, job_id, created_at) VALUES (?,?,?,?,?,?)",
                (user_id, int(delta), reason, order_id, job_id, now()))


def grant(user_id, n):
    _ledger(get_db(), user_id, n, "grant")


def grant_for_order(con, order_id):
    """Inside the transaction that marks an order PAID. Idempotent."""
    n = con.execute("SELECT SUM(oi.quantity * p.artist_credits) n FROM order_items oi JOIN products p ON p.id=oi.product_id "
                    "WHERE oi.order_id=? AND p.artist_credits IS NOT NULL", (order_id,)).fetchone()["n"] or 0
    if not n:
        return 0
    o = con.execute("SELECT user_id FROM orders WHERE id=?", (order_id,)).fetchone()
    from . import orders
    if not o or not o["user_id"]:
        orders.add_event(order_id, "paid", "Artist credits not delivered: the order has no account. Grant them from Admin.", con=con)
        return 0
    if con.execute("SELECT 1 FROM artist_credit_ledger WHERE order_id=? AND reason='purchase'", (order_id,)).fetchone():
        return 0
    _ledger(con, o["user_id"], n, "purchase", order_id=order_id)
    orders.add_event(order_id, "paid", f"DogeAI Artist: {n} credits delivered.", con=con)
    return n


def revoke_for_order(con, order_id):
    got = con.execute("SELECT user_id, SUM(delta) d FROM artist_credit_ledger WHERE order_id=? GROUP BY user_id", (order_id,)).fetchone()
    if not got or not got["d"] or got["d"] <= 0:
        return 0
    take = min(got["d"], max(0, balance(got["user_id"], con)))
    if take:
        _ledger(con, got["user_id"], -take, "refund", order_id=order_id)
    return take


def cart_problems(lines, user):
    if not any(l.product["artist_credits"] for l in lines):
        return []
    if not user:
        return ["Artist credits go to your account. Sign in before checking out."]
    return []


def credits_product():
    r = query("SELECT slug, title, artist_credits FROM products WHERE artist_credits IS NOT NULL AND status='active' ORDER BY artist_credits LIMIT 1", one=True)
    return dict(r) if r else None


def enabled():
    return bool(settings.get("artist_enabled")) and bool(current_app.config.get("DOGEAI_OPENAI_API_KEY"))


def costs():
    return {"base": max(0, settings.get("artist_cost_base")), "trait": max(0, settings.get("artist_cost_trait")),
            "background": max(0, settings.get("artist_cost_trait"))}


# ---------- OpenAI ----------
def _headers():
    return {"Authorization": f"Bearer {current_app.config['DOGEAI_OPENAI_API_KEY']}"}


def moderate(text=None, png=None):
    """True if OpenAI's moderation check flags it (or can't be reached: fail closed)."""
    inputs = []
    if text:
        inputs.append({"type": "text", "text": text})
    if png:
        inputs.append({"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode()}})
    try:
        r = requests.post(current_app.config["OPENAI_BASE"] + "/moderations", headers=_headers(), timeout=30,
                          json={"model": "omni-moderation-latest", "input": inputs})
        r.raise_for_status()
        return any(x.get("flagged") for x in r.json().get("results", []))
    except (requests.RequestException, ValueError):
        return True


def _image(prompt, base_png=None, transparent=True):
    cfg = current_app.config
    if base_png is None:
        body = {"model": cfg["DOGEAI_IMAGE_MODEL"], "prompt": prompt, "size": "1024x1024", "quality": cfg["DOGEAI_IMAGE_QUALITY"],
                "n": 1, "output_format": "png"}
        if transparent:
            body["background"] = "transparent"
        r = requests.post(cfg["OPENAI_BASE"] + "/images/generations", headers=_headers(), json=body, timeout=180)
        if r.status_code == 400 and transparent:          # some models can't do transparent: we key out the background
            body.pop("background")
            r = requests.post(cfg["OPENAI_BASE"] + "/images/generations", headers=_headers(), json=body, timeout=180)
    else:
        data = {"model": cfg["DOGEAI_IMAGE_MODEL"], "prompt": prompt, "size": "1024x1024", "quality": cfg["DOGEAI_IMAGE_QUALITY"], "n": "1"}
        r = requests.post(cfg["OPENAI_BASE"] + "/images/edits", headers=_headers(), data=data, timeout=180,
                          files={"image": ("base.png", base_png, "image/png")})
    if r.status_code != 200:
        try:
            msg = r.json().get("error", {}).get("message", "")
        except ValueError:
            msg = ""
        raise ArtistError("The image service refused that" + (f": {msg[:160]}" if msg else ". Try different words."))
    try:
        return base64.b64decode(r.json()["data"][0]["b64_json"])
    except (KeyError, IndexError, ValueError):
        raise ArtistError("The image service sent nothing back. Try again.")


# ---------- pixel art ----------
def _key_background(im):
    """No transparency from the model: flood-fill the background from the corners and make it transparent."""
    im = im.convert("RGBA")
    if im.getchannel("A").getextrema()[0] < 250:
        return im
    w, h = im.size
    px = im.load()
    seen = bytearray(w * h)
    stack = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]
    ref = [px[x, y][:3] for x, y in stack]
    def close(c):
        return any(sum((c[i] - r[i]) ** 2 for i in range(3)) < 42 ** 2 for r in ref)
    while stack:
        x, y = stack.pop()
        if x < 0 or y < 0 or x >= w or y >= h or seen[y * w + x]:
            continue
        seen[y * w + x] = 1
        c = px[x, y]
        if not close(c):
            continue
        px[x, y] = (c[0], c[1], c[2], 0)
        stack.extend(((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)))
    return im


def pixelate(png, n, colors=16, keep_background=False):
    im = Image.open(io.BytesIO(png), formats=("PNG", "JPEG", "WEBP")).convert("RGBA")
    if not keep_background:
        im = _key_background(im)
    small = im.resize((n, n), Image.Resampling.BOX)
    alpha = small.getchannel("A").point(lambda a: 255 if a >= 110 else 0)
    rgb = small.convert("RGB").quantize(colors=colors, method=Image.Quantize.MEDIANCUT).convert("RGB")
    out = rgb.convert("RGBA")
    out.putalpha(alpha if not keep_background else Image.new("L", (n, n), 255))
    return out


def diff_layer(base, edited, tol=48):
    """Pixels that the edit changed, as a transparent layer of the same size."""
    b, e = base.load(), edited.load()
    w, h = base.size
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    o = out.load()
    changed = 0
    for y in range(h):
        for x in range(w):
            pb, pe = b[x, y], e[x, y]
            if pe[3] == 0:
                continue
            if pb[3] == 0 or sum((pb[i] - pe[i]) ** 2 for i in range(3)) > tol ** 2:
                o[x, y] = pe
                changed += 1
    return out, changed


def to_png(im):
    b = io.BytesIO()
    im.save(b, "PNG", optimize=True)
    return b.getvalue()


# ---------- jobs ----------
def start(user, project, kind, prompt, layer=""):
    if not enabled():
        raise ArtistError("DogeAI Artist isn't open yet.")
    if kind not in KINDS:
        raise ArtistError("Unknown job.")
    prompt = re.sub(r"\s+", " ", str(prompt or "")).strip()[:300]
    if len(prompt) < 3:
        raise ArtistError("Describe what you want, in a few words.")
    if BLOCKED.search(prompt):
        raise ArtistError("DogeAI only makes original designs: leave out brands, known characters and real people.")
    if kind == "trait" and not project["base_image"]:
        raise ArtistError("Make a base character first: traits are drawn onto it so they line up.")
    cost = costs()[kind]
    con = get_db()
    con.execute("BEGIN IMMEDIATE")
    try:
        if balance(user["id"], con) < cost:
            raise ArtistError(f"That needs {cost} Artist credit{'s' if cost != 1 else ''}.")
        jid = con.execute("INSERT INTO artist_jobs(public_id, user_id, project_id, kind, layer, prompt, cost, created_at, updated_at) "
                          "VALUES (?,?,?,?,?,?,?,?,?)", (secrets.token_urlsafe(9), user["id"], project["id"], kind,
                                                         str(layer or "")[:40], prompt, cost, now(), now())).lastrowid
        if cost:
            _ledger(con, user["id"], -cost, "spend", job_id=jid)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    job = query("SELECT * FROM artist_jobs WHERE id=?", (jid,), one=True)
    app = current_app._get_current_object()
    if app.config.get("ARTIST_SYNC"):
        _run(app, jid)
    else:
        threading.Thread(target=_run, args=(app, jid), daemon=True).start()
    return job["public_id"]


def _run(app, jid):
    with app.app_context():
        job = query("SELECT * FROM artist_jobs WHERE id=?", (jid,), one=True)
        p = query("SELECT * FROM studio_projects WHERE id=?", (job["project_id"],), one=True)
        try:
            result = _work(job, p)
            execute("UPDATE artist_jobs SET status='done', result=?, updated_at=? WHERE id=?", (json.dumps(result), now(), jid))
        except Exception as e:                        # any failure: give the credits back
            msg = str(e) if isinstance(e, ArtistError) else "Something went wrong making that picture. Your credits were returned."
            execute("UPDATE artist_jobs SET status='failed', error=?, updated_at=? WHERE id=?", (msg[:300], now(), jid))
            if job["cost"]:
                con = get_db()
                if not con.execute("SELECT 1 FROM artist_credit_ledger WHERE job_id=? AND reason='refund'", (jid,)).fetchone():
                    _ledger(con, job["user_id"], job["cost"], "refund", job_id=jid)


def _work(job, p):
    if moderate(text=job["prompt"]):
        raise ArtistError("That description isn't allowed. Try something else.")
    n, kind = p["size"], job["kind"]
    if kind == "base":
        raw = _image(f"{STYLE} Subject: {job['prompt']}. A single full-body character, transparent background.")
        if moderate(png=raw):
            raise ArtistError("The picture didn't pass the content check. Try a different description.")
        execute("UPDATE studio_projects SET base_image=? WHERE id=?", (raw, p["id"]))
        return {"png": "data:image/png;base64," + base64.b64encode(to_png(pixelate(raw, n))).decode(), "name": job["prompt"][:40]}
    if kind == "background":
        raw = _image(f"{STYLE} A simple background scene for a character sprite: {job['prompt']}. Fill the whole square, no characters.",
                     transparent=False)
        if moderate(png=raw):
            raise ArtistError("The picture didn't pass the content check. Try a different description.")
        return {"png": "data:image/png;base64," + base64.b64encode(to_png(pixelate(raw, n, keep_background=True))).decode(),
                "name": job["prompt"][:40]}
    base = p["base_image"]
    raw = _image(f"Edit this pixel-art character: {job['prompt']} (this is its {job['layer'] or 'accessory'}). Keep the character, "
                 f"pose, framing, colours and background exactly the same; change only what's needed. {STYLE}", base_png=base)
    if moderate(png=raw):
        raise ArtistError("The picture didn't pass the content check. Try a different description.")
    layer, changed = diff_layer(pixelate(base, n), pixelate(raw, n))
    if changed < 2:
        raise ArtistError("DogeAI couldn't make that change show at this size. Try something bigger or bolder.")
    return {"png": "data:image/png;base64," + base64.b64encode(to_png(layer)).decode(), "name": job["prompt"][:40]}


def job_status(user, public_id):
    j = query("SELECT * FROM artist_jobs WHERE public_id=? AND user_id=?", (public_id, user["id"]), one=True)
    if not j:
        return None
    return {"id": j["public_id"], "status": j["status"], "kind": j["kind"], "layer": j["layer"],
            "result": json.loads(j["result"]) if j["result"] else None, "error": j["error"], "balance": balance(user["id"])}
