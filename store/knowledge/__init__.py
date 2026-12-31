"""The help DogeAI may use to answer players: short articles for the public, and a search over them.

Only the .md files in this folder are searched. The technical docs aren't, because they mix in server setup and security
notes. Every article names the page or file its facts came from. Numbers the admin can change are written as {setting}
and filled in when the article is read, so an answer never quotes an old fee.

An article:
    ## Title {#id}
    source: where the facts come from
    also: other words people use (searched, not shown)
    when: setting | what to say while that setting is off      (optional; at the top of a file it covers the whole file)

Nothing calls this yet: DogeAI's guide will use it once its answers have been checked against tests/knowledge/questions.json.
"""
import re
import unicodedata
from functools import lru_cache
from math import log
from pathlib import Path

from .. import settings

HERE = Path(__file__).parent
STOP = set("""a about after all am an and any are as at be been but by can cant could did do does doing dont for from get getting give go
going got had has have how i id if ill im in into is it its ive just know like make me my no not of on one or our please so some
someone something here still really now also more than that the their them then there these they thing this to too up us use used using want was way we were what whats when
where which who why will with without would you your dogecoin doge store""".split())
SAME = {"sent": "send", "paid": "pay", "bought": "buy", "purchase": "buy", "sold": "sell", "lost": "lose", "stolen": "steal", "nft": "doginal",
        "ordinal": "doginal", "inscription": "inscribe", "doges": "doge", "mobile": "phone", "website": "site", "photo": "picture", "image": "picture",
        "colour": "color", "password": "passphrase", "forgotten": "forgot", "won": "win", "winning": "win"}
MIN_SHARE = 0.34         # at least a third of what was asked, by weight, must be in the article


def _words(text):
    """Lower case, no accents (Ð becomes d), common endings removed."""
    text = unicodedata.normalize("NFKD", text.lower().replace("ð", "d").replace("’", "'").replace("'", ""))
    out = []
    for w in re.findall(r"[a-z0-9]+", "".join(c for c in text if not unicodedata.combining(c))):
        if w in STOP or (len(w) < 2 and not w.isdigit()):
            continue
        w = SAME.get(w, w)
        for end, new in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
            if w.endswith(end) and len(w) - len(end) >= 3 and not w.endswith("ss"):
                w = w[:-len(end)] + new
                if not new and end in ("ing", "ed") and len(w) > 3 and w[-1] == w[-2] and w[-1] not in "lsz":
                    w = w[:-1]                                       # running -> run
                break
        w = SAME.get(w, w)
        out.append(w[:-1] if len(w) > 3 and w.endswith("e") else w)
    return out


def _when(line):
    key, _, off = line.partition("|")
    return key.strip(), off.strip()


@lru_cache(maxsize=1)
def articles():
    out = []
    for f in sorted(HERE.glob("*.md")):
        head, *parts = re.split(r"^## ", f.read_text(encoding="utf-8"), flags=re.M)
        m = re.search(r"^when: (.+)$", head, re.M)
        file_when = _when(m[1]) if m else None
        for p in parts:
            title, _, rest = p.partition("\n")
            t = re.fullmatch(r"(.+?) \{#([a-z0-9-]+)\}", title.strip())
            if not t:
                raise ValueError(f"{f.name}: the heading '{title}' needs an id, like {{#pay}}")
            a = {"id": t[2], "title": t[1], "topic": f.stem, "source": "", "also": "", "when": file_when}
            lines = rest.strip().split("\n")
            while lines and (k := re.match(r"(source|also|when): (.+)", lines[0])):
                a[k[1]] = _when(k[2]) if k[1] == "when" else k[2]
                lines.pop(0)
            a["text"] = "\n".join(lines).strip()
            out.append(a)
    return out


@lru_cache(maxsize=1)
def _index():
    """For each article, how much each word counts (titles and `also` count more), and how rare each word is."""
    rows = []
    for a in articles():
        w = {}
        for text, weight in ((a["title"], 3), (a["also"], 2), (a["text"], 1)):
            for x in _words(text):
                w[x] = w.get(x, 0) + weight
        rows.append(w)
    n = len(rows)
    seen = {}
    for w in rows:
        for x in w:
            seen[x] = seen.get(x, 0) + 1
    return rows, {x: log(1 + (n - c + 0.5) / (c + 0.5)) for x, c in seen.items()}, sum(sum(w.values()) for w in rows) / n, log(1 + (n + 0.5) / 0.5)


def _fill(text):
    def value(m):
        if m[1] == "market_fee":
            return f"{settings.get('market_fee_bps') / 100:g}"
        return str(settings.get(m[1]))
    return re.sub(r"\{([a-z_0-9]+)\}", value, text)


def read(a):
    """An article as a person may see it now: today's numbers, or the 'not open yet' line while its feature is off."""
    off = a["when"] and not settings.get(a["when"][0])
    return {"id": a["id"], "title": a["title"], "source": a["source"], "open": not off, "text": a["when"][1] if off else _fill(a["text"])}


def search(question, limit=3):
    """The best articles for a question, best first (BM25). Empty when nothing really covers it: then say you don't know."""
    asked = list(dict.fromkeys(_words(str(question or "")[:500])))
    if not asked:
        return []
    rows, rarity, average, unknown = _index()
    total = sum(rarity.get(x, unknown) for x in asked)
    found = []
    for a, w in zip(articles(), rows):
        share = sum(rarity[x] for x in asked if x in w) / total
        if share < MIN_SHARE:
            continue
        size = 0.4 + 0.6 * sum(w.values()) / average
        found.append((sum(rarity[x] * w[x] * 2.2 / (w[x] + 1.2 * size) for x in asked if x in w), a))
    found.sort(key=lambda x: -x[0])
    return [{**read(a), "score": round(s, 2)} for s, a in found[:limit]]
