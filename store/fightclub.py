"""Doge Fight Club: the fight game on top of store/games.py (Game Pass entries, matches, ratings).

Kept as a thin layer so the live server's fight calls and older code keep working.
"""
from . import games
from .games import GameError as FightError  # noqa: F401  (old name)

GAME = "fight"


def credits(user_id):
    return games.entries(user_id)


def _ledger(con, user_id, delta, reason, order_id=None, fight_id=None):
    games._ledger(con, user_id, delta, reason, order_id=order_id, match_id=fight_id)


grant_for_order = games.grant_for_order
revoke_for_order = games.revoke_for_order
cart_problems = games.cart_problems


def start_fight(con, public_id, a_uid, b_uid, ranked):
    if a_uid is None:
        raise FightError("A fight needs at least one player.", "bad_request")
    if ranked and (not b_uid or a_uid == b_uid):
        raise FightError("Ranked fights need two different players.", "bad_request")
    return games.start_match(con, public_id, GAME, [a_uid, b_uid], ranked)


def finish_fight(con, public_id, winner_uid, method, rounds=0, detail=None):
    m = con.execute("SELECT id FROM matches WHERE public_id=?", (public_id,)).fetchone()
    if not m:
        raise FightError("Unknown fight.", "unknown")
    seats = {r["seat"]: r["user_id"] for r in con.execute("SELECT seat, user_id FROM match_players WHERE match_id=?", (m["id"],))}
    if winner_uid is not None and winner_uid not in seats.values():
        raise FightError("Winner wasn't in this fight.", "bad_request")
    if method not in ("ko", "points", "forfeit", "draw", "void"):
        raise FightError("Bad method.", "bad_request")
    places = {s: (1 if winner_uid is None or u == winner_uid else 2) for s, u in seats.items()}
    if winner_uid is None and method != "draw":   # a DogeAI win: the human seat lost
        places = {s: (1 if u is None else 2) for s, u in seats.items()}
    out = games.finish_match(con, public_id, places, method, {**(detail or {}), "rounds": int(rounds or 0)})
    out["a_user_id"], out["b_user_id"] = seats.get(0), seats.get(1)
    return out


def fighter(user_id):
    return games.stats(user_id, GAME)


def champion_id():
    return games.champion_id(GAME)


def leaderboard(limit=10):
    return games.leaderboard(GAME, limit)
