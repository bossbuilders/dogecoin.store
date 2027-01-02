"""Signing in with a device the person's wallet has approved for ÐSocial.

The device signs this site's own name and a number made for this browser session, and sends the wallet's approval with it.
We check both ourselves by the ÐSocial rules (dsocial/spec/DSOCIAL-1.md). The signatures can't tell us if the device was removed or the
identity has moved to another wallet, so we ask the relays: two that know the device and read Dogecoin must say yes, and a genuine
removal or move from any one of them is enough to say no.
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
    """The {id, dev, by} that answered, or No. Only standing() can tell if the wallet `by` controls the identity, and about removals."""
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
        if ap["exp"] <= t:
            raise No("This device's approval has ended. Approve it again with your wallet.")
        if abs(a["ts"] - t) > FRESH:
            raise No("That answer is too old, or this device's clock is wrong.")
        sig = rules._bytes(a["sig"], 64)
        if not sig or not rules._device_signed(rules._device(a["dev"]), site_text(site, nonce, a["ts"], a["id"], a["dev"]), sig):
            raise No("That signature doesn't match this sign-in request.")
    except rules.Refused:
        raise No("That answer couldn't be read. Try again.") from None
    return {"id": a["id"], "dev": a["dev"], "by": ap["by"]}


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None                          # a relay doesn't get to send us somewhere else


_web = urllib.request.build_opener(_Stay)


def fetch(relay, id_):
    """What one relay says about an identity: {items, chain}, or None."""
    url = re.sub(r"^ws", "http", relay) + "?" + urllib.parse.urlencode({"records": id_})
    try:
        with _web.open(urllib.request.Request(url, headers={"User-Agent": "Dogecoin.Store"}), timeout=3) as r:
            raw = r.read(MOST + 1)
        got = json.loads(raw) if len(raw) <= MOST else None
        return got if isinstance(got, dict) and isinstance(got.get("items"), list) else None
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None


def _genuine(r, action, id_, dev):
    if not isinstance(r, dict) or (r.get("action"), r.get("id"), r.get("dev")) != (action, id_, dev):
        return False
    try:
        return rules.check_value(r)["type"] == "record"
    except rules.Refused:
        return False


def _controller(id_, chain):
    """The wallet in control by one relay's account of Dogecoin. None: nothing there counts, so it's the one the ID came from."""
    entries = [e for e in chain["entries"] if isinstance(e, dict) and type(e.get("height")) is int and isinstance(e.get("rec"), dict) and e["rec"].get("id") == id_]
    for by in dict.fromkeys(e["rec"].get("by") for e in entries if isinstance(e["rec"].get("by"), str)):
        try:
            if rules.identity(by) == id_:
                return rules.control(by, entries, chain["at"])["controller"]
        except rules.Refused:
            continue
    return None


def _says(answer, id_, dev, by):
    """What one relay's answer means for a device approved by the wallet `by`: 'ok', 'removed', 'moved', or None when it doesn't know."""
    items = [x for x in answer["items"] if isinstance(x, dict) and x.get("dev") == dev][:50]
    first, chain = rules.identity(by) == id_, answer.get("chain")
    if not (isinstance(chain, dict) and type(chain.get("at")) is int and isinstance(chain.get("entries"), list) and len(chain["entries"]) <= 200):
        chain = None
    controller = chain and _controller(id_, chain)
    if controller and controller != by:
        return "moved"
    if (controller or first) and any(r.get("by") == by and _genuine(r, "social.device.revoke", id_, dev) for r in items):
        return "removed"
    # A relay that doesn't read Dogecoin, or doesn't even have the approval, can't vouch for this device.
    if chain is None or not (controller or first) or not any((x.get("action"), x.get("id"), x.get("by")) == ("social.device.add", id_, by) for x in items):
        return None
    return "ok"


def standing(id_, dev, by, relays):
    """'ok', 'removed', 'moved' (another wallet controls the identity now), or 'unknown' when too few relays can tell."""
    if not relays:
        return "unknown"
    with ThreadPoolExecutor(len(relays)) as pool:
        said = [_says(a, id_, dev, by) for a in pool.map(lambda u: fetch(u, id_), relays) if a is not None]
    for no in ("removed", "moved"):          # both need the wallet's own signature, so one relay is enough
        if no in said:
            return no
    return "ok" if said.count("ok") >= ENOUGH else "unknown"


def user_of(id_):
    return query("SELECT u.* FROM users u JOIN social_links l ON l.user_id=u.id WHERE l.social_id=?", (id_,), one=True)


def still_good(s, uid, relays):
    """For a session that began with a device: is it still that person's, and not removed? Asks the relays every 15 minutes."""
    t = now()
    u = user_of(s["id"])
    if not u or u["id"] != uid or u["role"] in ("staff", "admin"):
        return False
    if t - s["asked"] >= RECHECK:
        s["asked"], how = t, standing(s["id"], s["dev"], s["by"], relays)
        if how in ("removed", "moved"):
            return False
        if how == "ok":
            s["ok"] = t
    return t - s["ok"] < LONGEST
