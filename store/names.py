""".doge and .dogecoin names for ÐWallet: is one free, who holds it, where does it point.

Answers come only from an indexer that keeps names (ÐAWG 0.5 or newer, the owner's own). When none can say, the answer is
None, "don't know": calling a taken name free, or paying the wrong person, would be worse than waiting.
"""
import re

from . import settings, walletchain
from .doge import is_address

_FULL = {c: c - 0xfee0 for c in range(0xff01, 0xff5f) if c != 0xff0e}
_NAME = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.(?:doge|dogecoin)")
_ID = re.compile(r"[0-9a-f]{64}i\d{1,10}")
BRAND_NEW, JUST_MOVED = 30, 1440                   # blocks


def enabled():
    return bool(settings.get("names_enabled"))


def normal(s):
    s = str(s or "").strip().translate(_FULL)
    s = "".join(c.lower() if c.isascii() else c for c in s)
    return s if _NAME.fullmatch(s) else None


def _clean(n, height):
    """One name from an indexer, checked field by field. ValueError when anything is off."""
    if normal(n.get("name")) != n.get("name") or not _ID.fullmatch(str(n.get("inscription"))):
        raise ValueError("odd name")
    since, first = n["held_since"], n["registered_height"]
    if not (type(since) is type(first) is type(height) is int and 0 < first <= height and 0 < since <= height):
        raise ValueError("odd height")
    holder = n.get("holder") if is_address(str(n.get("holder"))) else None       # None: lost, or locked in a way nobody can pay
    pay = n.get("address")
    if pay is not None and not is_address(str(pay)):
        raise ValueError("odd address")
    site, url = n.get("site"), n.get("url")
    return {"name": n["name"], "holder": holder, "pay": (pay or holder) if holder else None, "own_address": bool(pay), "inscription": n["inscription"], "output": str(n.get("output")),
            "site": site if _ID.fullmatch(str(site)) else None, "url": url if isinstance(url, str) and re.match(r"https?://", url, re.I) else None,
            "final": n.get("final") is True, "age": height - first, "held": height - since}


def _view(d):
    try:
        if type(d.get("block_count")) is not int or type(d.get("free")) is not bool:
            return None
        return (d["block_count"], None) if d["free"] else (d["block_count"], _clean(d["name"], d["block_count"] - 1))
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def look_up(name):
    """{"free": True, "name"} or {"free": False, "name", "holder", "pay", …}; None when nobody can say."""
    name = normal(name)
    if not name:
        return None
    d = walletchain.agreed(f"/api/v1/names/{name}", lambda d: _view(d) if (d.get("name") or {}).get("name") == name else None)
    if d is None:
        return None
    got = _view(d)[1]
    return {"free": False, **got} if got else {"free": True, "name": name}


def held_by(address):
    """Every name on an address, or None."""
    def view(d):
        rows = d.get("names")
        if d.get("address") != address or not isinstance(rows, list) or type(d.get("block_count")) is not int or d.get("next_cursor") is not None:
            return None
        try:
            return d["block_count"], [_clean(r, d["block_count"] - 1) for r in rows]
        except (KeyError, TypeError, ValueError, AttributeError):
            return None
    d = walletchain.agreed(f"/api/v1/names/addresses/{address}?limit=1000", view)
    return None if d is None else view(d)[1]
