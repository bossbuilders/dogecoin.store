"""Signing in with a device the person's wallet has approved for ÐSocial.

The device signs this site's own name and a number made for this browser session, and sends the wallet's approval with it.
We check both ourselves by the ÐSocial rules (dsocial/spec/DSOCIAL-1.md). A removed device is the one thing the signatures
can't tell us, so we ask the relays: two that know the device must answer, and a genuine removal from any one of them is enough to say no.
"""
import importlib.util
import json
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .db import now, query

_spec = importlib.util.spec_from_file_location("dsocial_rules", Path(__file__).resolve().parents[1] / "dsocial" / "rules" / "dsocial_rules.py")
rules = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rules)

FRESH, RECHECK, LONGEST = 300, 900, 86400     # seconds: an answer's age, between checks, without a check
ENOUGH, MOST = 2, 2_000_000                  # relays that must answer, bytes from one


class No(Exception):
    """Said to the person as it is."""


def site_text(site, nonce, ts, id_, dev):
    return "DSOCIAL-SITE:v1\n" + rules.canon({"site": site, "nonce": nonce, "ts": ts, "id": id_, "dev": dev})


def proven(text, site, nonce, t=None):
    """The {id, dev} that answered, or No. Says nothing yet about removals."""
    t = t or now()
    try:
        a = rules.parse(text[:8192])
        ok = isinstance(a, dict) and set(a) == {"id", "dev", "ts", "sig", "approval"} and isinstance(a["approval"], dict) and type(a["ts"]) is int
        if not ok:
            raise No("That answer couldn't be read. Try again.")
        ap = a["approval"]
        if ap.get("action") != "social.device.add" or ap.get("id") != a["id"] or ap.get("dev") != a["dev"]:
            raise No("That approval belongs to another device.")
        rules.check_value(ap, t)
        if rules.identity(ap["by"]) != a["id"]:
            raise No("That approval is signed by the wrong wallet.")
        if ap["exp"] <= t:
            raise No("This device's approval has ended. Approve it again with your wallet.")
        if abs(a["ts"] - t) > FRESH:
            raise No("That answer is too old, or this device's clock is wrong.")
        sig = rules._bytes(a["sig"], 64)
        if not sig or not rules._device_signed(rules._device(a["dev"]), site_text(site, nonce, a["ts"], a["id"], a["dev"]), sig):
            raise No("That signature doesn't match this sign-in request.")
    except rules.Refused:
        raise No("That answer couldn't be read. Try again.") from None
    return {"id": a["id"], "dev": a["dev"]}


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None                          # a relay doesn't get to send us somewhere else


_web = urllib.request.build_opener(_Stay)


def fetch(relay, id_):
    """What one relay holds about an identity's devices, or None."""
    url = re.sub(r"^ws", "http", relay) + "?" + urllib.parse.urlencode({"records": id_})
    try:
        with _web.open(urllib.request.Request(url, headers={"User-Agent": "Dogecoin.Store"}), timeout=3) as r:
            raw = r.read(MOST + 1)
        items = json.loads(raw)["items"] if len(raw) <= MOST else None
        return items if isinstance(items, list) else None
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None


def _removal(r, id_, dev):
    if not isinstance(r, dict) or (r.get("action"), r.get("id"), r.get("dev")) != ("social.device.revoke", id_, dev):
        return False
    try:
        return rules.check_value(r)["type"] == "record" and rules.identity(r["by"]) == id_
    except rules.Refused:
        return False


def standing(id_, dev, relays):
    """'ok', 'removed', or 'unknown' when too few relays answer."""
    if not relays:
        return "unknown"
    with ThreadPoolExecutor(len(relays)) as pool:
        answers = [a for a in pool.map(lambda u: fetch(u, id_), relays) if a is not None]
    if any(_removal(r, id_, dev) for a in answers for r in [x for x in a if isinstance(x, dict) and x.get("dev") == dev][:50]):
        return "removed"
    # A relay that doesn't even have the approval knows nothing about this device, so its silence isn't an answer.
    knows = [a for a in answers if any(isinstance(x, dict) and (x.get("action"), x.get("id"), x.get("dev")) == ("social.device.add", id_, dev) for x in a)]
    return "ok" if len(knows) >= ENOUGH else "unknown"


def user_of(id_):
    return query("SELECT u.* FROM users u JOIN social_links l ON l.user_id=u.id WHERE l.social_id=?", (id_,), one=True)


def still_good(s, uid, relays):
    """For a session that began with a device: is it still that person's, and not removed? Asks the relays every 15 minutes."""
    t = now()
    u = user_of(s["id"])
    if not u or u["id"] != uid or u["role"] in ("staff", "admin"):
        return False
    if t - s["asked"] >= RECHECK:
        s["asked"], how = t, standing(s["id"], s["dev"], relays)
        if how == "removed":
            return False
        if how == "ok":
            s["ok"] = t
    return t - s["ok"] < LONGEST
