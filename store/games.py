"""DogeWorld games: the Game Pass, matches, ratings and leaderboards, for every game.

* Games are rows in the `games` table (Admin → DogeWorld games): nothing here knows how many there are.
* Entries come only from a PAID order of a product with `game_entries` set (the owner chooses how many per product),
  an audited admin grant, or the refund of a voided match. A refund of the order takes back what's left of it.
* A ranked match takes one entry from each human player when it starts, in any enabled game. Casual play
  (including against DogeAI) is free and doesn't change ratings.
* The live server reports match start and result over a signed, localhost-only call (views/dogeworld.py).
  Winners get rating, streaks and titles. Never money.
"""
import json

from .db import now, query

ELO_K = 32
CHAMPION_MIN_WINS = 3
METHODS = {"win", "ko", "points", "forfeit", "checkmate", "resign", "timeout", "draw", "stalemate", "topout", "bust", "score", "void"}


class GameError(Exception):
    def __init__(self, message, code="error"):
        super().__init__(message)
        self.code = code


# ---------------- games ----------------
def all_games():
    return [dict(r) for r in query("SELECT * FROM games ORDER BY sort_order, name")]


def enabled_games():
    return [g for g in all_games() if g["enabled"]]


def game(key):
    r = query("SELECT * FROM games WHERE key=?", (key,), one=True)
    return dict(r) if r else None


def public_games():
    """What the live server and players see: enabled games and whether ranked play is open."""
    return [{"key": g["key"], "name": g["name"], "tagline": g["tagline"], "ranked": bool(g["ranked_enabled"]),
             "board": g["board"], "min": g["min_players"], "max": g["max_players"]} for g in enabled_games()]


# ---------------- entries (the Game Pass) ----------------
def entries(user_id):
    return query("SELECT COALESCE(SUM(delta),0) c FROM game_entry_ledger WHERE user_id=?", (user_id,), one=True)["c"]


def _entries(con, user_id):
    return con.execute("SELECT COALESCE(SUM(delta),0) c FROM game_entry_ledger WHERE user_id=?", (user_id,)).fetchone()["c"]


def _ledger(con, user_id, delta, reason, order_id=None, match_id=None):
    con.execute("INSERT INTO game_entry_ledger(user_id, delta, reason, order_id, match_id, created_at) VALUES (?,?,?,?,?,?)",
                (user_id, delta, reason, order_id, match_id, now()))


def grant(con, user_id, n):
    _ledger(con, user_id, int(n), "grant")


def pass_lines(con, order_id):
    return con.execute("SELECT SUM(oi.quantity * p.game_entries) n FROM order_items oi JOIN products p ON p.id=oi.product_id "
                       "WHERE oi.order_id=? AND p.game_entries IS NOT NULL", (order_id,)).fetchone()["n"] or 0


def grant_for_order(con, order_id):
    """Inside the transaction that marks an order PAID. Idempotent."""
    n = pass_lines(con, order_id)
    if not n:
        return 0
    o = con.execute("SELECT user_id FROM orders WHERE id=?", (order_id,)).fetchone()
    from . import orders
    if not o or not o["user_id"]:
        orders.add_event(order_id, "paid", "Game Pass not delivered: the order has no account. Grant it from Admin.", con=con)
        return 0
    if con.execute("SELECT 1 FROM game_entry_ledger WHERE order_id=? AND reason='purchase'", (order_id,)).fetchone():
        return 0
    _ledger(con, o["user_id"], n, "purchase", order_id=order_id)
    orders.add_event(order_id, "paid", f"Game Pass delivered: {n} ranked game entries.", con=con)
    return n


def revoke_for_order(con, order_id):
    """Refund/cancel: take back the unused part of this order's entries."""
    bought = con.execute("SELECT user_id, SUM(delta) d FROM game_entry_ledger WHERE order_id=? GROUP BY user_id", (order_id,)).fetchone()
    if not bought or not bought["d"] or bought["d"] <= 0:
        return 0
    take = min(bought["d"], max(0, _entries(con, bought["user_id"])))
    if take:
        _ledger(con, bought["user_id"], -take, "refund", order_id=order_id)
    return take


def cart_problems(lines, user):
    if not any(l.product["game_entries"] for l in lines):
        return []
    if not user or not user["wallet_address"]:
        return ["Game Passes go to your DogeWorld account. Sign in with your Dogecoin wallet before checking out."]
    return []


def pass_product():
    r = query("SELECT slug, title, game_entries FROM products WHERE game_entries IS NOT NULL AND status='active' "
              "ORDER BY game_entries LIMIT 1", one=True)
    return dict(r) if r else None


# ---------------- matches (called by the live server) ----------------
def start_match(con, public_id, game_key, uids, ranked):
    """uids: one per seat, None for a DogeAI seat. Ranked needs 2+ different humans with an entry each."""
    g = con.execute("SELECT * FROM games WHERE key=?", (game_key,)).fetchone()
    if not g or not g["enabled"]:
        raise GameError("That game is closed right now.", "closed")
    if con.execute("SELECT 1 FROM matches WHERE public_id=?", (public_id,)).fetchone():
        raise GameError("Match already started.", "duplicate")
    if not isinstance(uids, list) or not uids or len(uids) > max(2, g["max_players"]):
        raise GameError("Bad seats.", "bad_request")
    humans = [u for u in uids if u is not None]
    if not humans:
        raise GameError("A match needs at least one player.", "bad_request")
    for u in humans:
        if not isinstance(u, int) or not con.execute("SELECT 1 FROM users WHERE id=?", (u,)).fetchone():
            raise GameError("Unknown player.", "bad_request")
    if ranked:
        if not g["ranked_enabled"]:
            raise GameError("Ranked play is closed for this game right now.", "closed")
        if len(humans) < 2 or len(set(humans)) != len(humans) or len(humans) != len(uids):
            raise GameError("Ranked matches need two or more different players.", "bad_request")
        if any(_entries(con, u) < 1 for u in humans):
            raise GameError("A player has no entries left on their Game Pass.", "no_credits")
    mid = con.execute("INSERT INTO matches(public_id, game, ranked, started_at) VALUES (?,?,?,?)",
                      (public_id, game_key, 1 if ranked else 0, now())).lastrowid
    for seat, u in enumerate(uids):
        con.execute("INSERT INTO match_players(match_id, seat, user_id) VALUES (?,?,?)", (mid, seat, u))
    if ranked:
        for u in humans:
            _ledger(con, u, -1, "match", match_id=mid)
    return mid


def _stats(con, uid, game_key):
    r = con.execute("SELECT * FROM game_stats WHERE user_id=? AND game=?", (uid, game_key)).fetchone()
    if r:
        return dict(r)
    con.execute("INSERT INTO game_stats(user_id, game, updated_at) VALUES (?,?,?)", (uid, game_key, now()))
    return dict(con.execute("SELECT * FROM game_stats WHERE user_id=? AND game=?", (uid, game_key)).fetchone())


def finish_match(con, public_id, places=None, method="", detail=None, scores=None):
    """places: {seat: place} with 1 = winner (equal places = shared). scores: {seat: score} (e.g. Doge Blocks)."""
    m = con.execute("SELECT * FROM matches WHERE public_id=?", (public_id,)).fetchone()
    if not m:
        raise GameError("Unknown match.", "unknown")
    if m["status"] != "started":
        return dict(m)
    if method not in METHODS:
        raise GameError("Bad method.", "bad_request")
    seats = {r["seat"]: r["user_id"] for r in con.execute("SELECT seat, user_id FROM match_players WHERE match_id=?", (m["id"],))}
    if method == "void":
        con.execute("UPDATE matches SET status='void', method='void', ended_at=? WHERE id=?", (now(), m["id"]))
        if m["ranked"]:
            for u in seats.values():
                if u:
                    _ledger(con, u, 1, "match_refund", match_id=m["id"])
        return dict(con.execute("SELECT * FROM matches WHERE id=?", (m["id"],)).fetchone())
    places = {int(k): int(v) for k, v in (places or {}).items() if int(k) in seats and int(v) >= 1}
    scores = {int(k): max(0, int(v)) for k, v in (scores or {}).items() if int(k) in seats}
    for seat in seats:
        con.execute("UPDATE match_players SET place=?, score=? WHERE match_id=? AND seat=?",
                    (places.get(seat), scores.get(seat), m["id"], seat))
    con.execute("UPDATE matches SET status='finished', method=?, detail=?, ended_at=? WHERE id=?",
                (method, json.dumps(detail or {})[:4000], now(), m["id"]))
    g = m["game"]
    # scores and play counts for every human (casual too); ratings only for ranked
    for seat, u in seats.items():
        if u:
            s = _stats(con, u, g)
            con.execute("UPDATE game_stats SET played=played+1, best_score=MAX(best_score, ?), updated_at=? WHERE user_id=? AND game=?",
                        (scores.get(seat, 0), now(), u, g))
    if m["ranked"] and len(places) == len(seats) >= 2 and all(seats.values()):
        _rate(con, g, seats, places, method)
    return dict(con.execute("SELECT * FROM matches WHERE id=?", (m["id"],)).fetchone())


def _rate(con, g, seats, places, method):
    """Elo over every pair of players, by finishing place (works for 2 players or a 6-seat poker table)."""
    st = {seat: _stats(con, u, g) for seat, u in seats.items()}
    n = len(seats)
    k = ELO_K / (n - 1)
    delta = {seat: 0.0 for seat in seats}
    for a in seats:
        for b in seats:
            if a >= b:
                continue
            ea = 1 / (1 + 10 ** ((st[b]["rating"] - st[a]["rating"]) / 400))
            sa = 0.5 if places[a] == places[b] else (1.0 if places[a] < places[b] else 0.0)
            delta[a] += k * (sa - ea)
            delta[b] -= k * (sa - ea)
    best = min(places.values())
    shared = sum(1 for p in places.values() if p == best) > 1
    for seat, s in st.items():
        won = places[seat] == best and not shared
        drew = places[seat] == best and shared
        lost = not won and not drew
        streak = s["streak"] + 1 if won else 0
        con.execute("UPDATE game_stats SET wins=wins+?, losses=losses+?, draws=draws+?, kos=kos+?, rating=MAX(100, rating+?), "
                    "streak=?, best_streak=MAX(best_streak, ?), updated_at=? WHERE user_id=? AND game=?",
                    (int(won), int(lost), int(drew), int(won and method == "ko"), round(delta[seat]), streak, streak, now(),
                     s["user_id"], g))


# ---------------- records ----------------
_BASE = {"played": 0, "wins": 0, "losses": 0, "draws": 0, "kos": 0, "rating": 1000, "streak": 0, "best_streak": 0, "best_score": 0}


def stats(user_id, game_key):
    s = query("SELECT * FROM game_stats WHERE user_id=? AND game=?", (user_id, game_key), one=True)
    out = {k: s[k] for k in _BASE} if s else dict(_BASE)
    out["champion"] = champion_id(game_key) == user_id
    return out


def champion_id(game_key):
    g = game(game_key)
    if g and g["board"] == "score":
        r = query("SELECT user_id FROM game_stats WHERE game=? AND best_score>0 ORDER BY best_score DESC, updated_at ASC LIMIT 1",
                  (game_key,), one=True)
    else:
        r = query("SELECT user_id FROM game_stats WHERE game=? AND wins>=? ORDER BY rating DESC, wins DESC, updated_at ASC LIMIT 1",
                  (game_key, CHAMPION_MIN_WINS), one=True)
    return r["user_id"] if r else None


def leaderboard(game_key, limit=10):
    from . import dogeworld
    g = game(game_key)
    by_score = bool(g and g["board"] == "score")
    order = "s.best_score DESC, s.updated_at ASC" if by_score else "s.rating DESC, s.wins DESC"
    where = "s.best_score>0" if by_score else "s.wins+s.losses+s.draws>0"
    rows = query(f"SELECT s.*, u.wallet_address, u.name, p.display_name FROM game_stats s JOIN users u ON u.id=s.user_id "
                 f"LEFT JOIN dogeworld_profiles p ON p.user_id=s.user_id WHERE s.game=? AND {where} ORDER BY {order} LIMIT ?",
                 (game_key, limit))
    champ = champion_id(game_key)
    return [{"rank": i + 1, "name": r["display_name"] or dogeworld.default_name(r), "rating": r["rating"], "score": r["best_score"],
             "wins": r["wins"], "losses": r["losses"], "draws": r["draws"], "kos": r["kos"], "streak": r["streak"],
             "champion": r["user_id"] == champ} for i, r in enumerate(rows)]


def card(user_id):
    """Small record the live server shows over a player's head and on their player card."""
    out = {"entries": entries(user_id), "games": {}}
    for g in enabled_games():
        s = stats(user_id, g["key"])
        out["games"][g["key"]] = {"rating": s["rating"], "wins": s["wins"], "losses": s["losses"],
                                  "best": s["best_score"], "champion": s["champion"]}
    return out
