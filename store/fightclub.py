"""Doge Fight Club: Fight Pass credits, fight records and rankings.

* Credits come only from a PAID order (payment confirmed on chain), an audited admin grant, or a refund of a
  voided fight. A refund of the order takes back what's left of it.
* A ranked fight takes one credit from each fighter when the bell rings. Sparring (including with DogeAI) is free
  and doesn't change rankings.
* The live server reports fight start and result over a signed, localhost-only call (see views/dogeworld.py).
  Winners get rating, streaks and the champion title. Never money.
"""
import json

from .db import execute, now, query

ELO_K = 32
CHAMPION_MIN_WINS = 3


class FightError(Exception):
    def __init__(self, message, code="error"):
        super().__init__(message)
        self.code = code


def credits(user_id):
    return query("SELECT COALESCE(SUM(delta),0) c FROM fight_credit_ledger WHERE user_id=?", (user_id,), one=True)["c"]


def _ledger(con, user_id, delta, reason, order_id=None, fight_id=None):
    con.execute("INSERT INTO fight_credit_ledger(user_id, delta, reason, order_id, fight_id, created_at) VALUES (?,?,?,?,?,?)",
                (user_id, delta, reason, order_id, fight_id, now()))


def pass_lines(con, order_id):
    return con.execute("SELECT SUM(oi.quantity * p.fight_credits) n FROM order_items oi JOIN products p ON p.id=oi.product_id "
                       "WHERE oi.order_id=? AND p.fight_credits IS NOT NULL", (order_id,)).fetchone()["n"] or 0


def grant_for_order(con, order_id):
    """Inside the transaction that marks an order PAID. Idempotent."""
    n = pass_lines(con, order_id)
    if not n:
        return 0
    o = con.execute("SELECT user_id FROM orders WHERE id=?", (order_id,)).fetchone()
    from . import orders
    if not o or not o["user_id"]:
        orders.add_event(order_id, "paid", "Fight Pass not delivered: the order has no account. Grant it from Admin.", con=con)
        return 0
    if con.execute("SELECT 1 FROM fight_credit_ledger WHERE order_id=? AND reason='purchase'", (order_id,)).fetchone():
        return 0
    _ledger(con, o["user_id"], n, "purchase", order_id=order_id)
    orders.add_event(order_id, "paid", f"Fight Pass delivered: {n} ranked fights.", con=con)
    return n


def revoke_for_order(con, order_id):
    """Refund/cancel: take back the unused part of this order's fights."""
    bought = con.execute("SELECT user_id, SUM(delta) d FROM fight_credit_ledger WHERE order_id=? GROUP BY user_id", (order_id,)).fetchone()
    if not bought or not bought["d"] or bought["d"] <= 0:
        return 0
    have = con.execute("SELECT COALESCE(SUM(delta),0) c FROM fight_credit_ledger WHERE user_id=?", (bought["user_id"],)).fetchone()["c"]
    take = min(bought["d"], max(0, have))
    if take:
        _ledger(con, bought["user_id"], -take, "refund", order_id=order_id)
    return take


def cart_problems(lines, user):
    if not any(l.product["fight_credits"] for l in lines):
        return []
    if not user or not user["wallet_address"]:
        return ["Fight Passes go to your DogeWorld account. Sign in with your Dogecoin wallet before checking out."]
    return []


# ---------------- fights (called by the live server) ----------------
def start_fight(con, public_id, a_uid, b_uid, ranked):
    if con.execute("SELECT 1 FROM fights WHERE public_id=?", (public_id,)).fetchone():
        raise FightError("Fight already started.", "duplicate")
    for u in (a_uid, b_uid):
        if u is not None and not con.execute("SELECT 1 FROM users WHERE id=?", (u,)).fetchone():
            raise FightError("Unknown fighter.", "bad_request")
    if a_uid is None:
        raise FightError("A fight needs at least one player.", "bad_request")
    if ranked:
        if not b_uid or a_uid == b_uid:
            raise FightError("Ranked fights need two different players.", "bad_request")
        short = [u for u in (a_uid, b_uid) if con.execute(
            "SELECT COALESCE(SUM(delta),0) c FROM fight_credit_ledger WHERE user_id=?", (u,)).fetchone()["c"] < 1]
        if short:
            raise FightError("A fighter has no fights left on their Fight Pass.", "no_credits") from None
    fid = con.execute("INSERT INTO fights(public_id, a_user_id, b_user_id, ranked, started_at) VALUES (?,?,?,?,?)",
                      (public_id, a_uid, b_uid, 1 if ranked else 0, now())).lastrowid
    if ranked:
        for u in (a_uid, b_uid):
            _ledger(con, u, -1, "fight", fight_id=fid)
    return fid


def _stats(con, uid):
    r = con.execute("SELECT * FROM fighter_stats WHERE user_id=?", (uid,)).fetchone()
    if r:
        return dict(r)
    con.execute("INSERT INTO fighter_stats(user_id, updated_at) VALUES (?,?)", (uid, now()))
    return dict(con.execute("SELECT * FROM fighter_stats WHERE user_id=?", (uid,)).fetchone())


def finish_fight(con, public_id, winner_uid, method, rounds=0, detail=None):
    f = con.execute("SELECT * FROM fights WHERE public_id=?", (public_id,)).fetchone()
    if not f:
        raise FightError("Unknown fight.", "unknown")
    if f["status"] != "started":
        return dict(f)
    if method not in ("ko", "points", "forfeit", "draw", "void"):
        raise FightError("Bad method.", "bad_request")
    if winner_uid not in (None, f["a_user_id"], f["b_user_id"]):
        raise FightError("Winner wasn't in this fight.", "bad_request")
    if method == "void":
        con.execute("UPDATE fights SET status='void', method='void', ended_at=? WHERE id=?", (now(), f["id"]))
        if f["ranked"]:
            for u in (f["a_user_id"], f["b_user_id"]):
                if u:
                    _ledger(con, u, 1, "fight_refund", fight_id=f["id"])
        return dict(con.execute("SELECT * FROM fights WHERE id=?", (f["id"],)).fetchone())
    con.execute("UPDATE fights SET status='finished', winner_user_id=?, method=?, rounds=?, detail=?, ended_at=? WHERE id=?",
                (winner_uid, method, int(rounds or 0), json.dumps(detail or {})[:4000], now(), f["id"]))
    if f["ranked"] and f["a_user_id"] and f["b_user_id"]:
        a, b = _stats(con, f["a_user_id"]), _stats(con, f["b_user_id"])
        ea = 1 / (1 + 10 ** ((b["rating"] - a["rating"]) / 400))
        sa = 0.5 if winner_uid is None else (1.0 if winner_uid == f["a_user_id"] else 0.0)
        delta = round(ELO_K * (sa - ea))
        for s, d, score in ((a, delta, sa), (b, -delta, 1 - sa)):
            won, lost = score == 1.0, score == 0.0
            streak = s["streak"] + 1 if won else 0
            con.execute("UPDATE fighter_stats SET wins=wins+?, losses=losses+?, draws=draws+?, kos=kos+?, rating=MAX(100, rating+?), "
                        "streak=?, best_streak=MAX(best_streak, ?), updated_at=? WHERE user_id=?",
                        (int(won), int(lost), int(score == 0.5), int(won and method == "ko"), d, streak, streak, now(), s["user_id"]))
    return dict(con.execute("SELECT * FROM fights WHERE id=?", (f["id"],)).fetchone())


def fighter(user_id):
    s = query("SELECT * FROM fighter_stats WHERE user_id=?", (user_id,), one=True)
    base = {"wins": 0, "losses": 0, "draws": 0, "kos": 0, "rating": 1000, "streak": 0, "best_streak": 0}
    out = {k: s[k] for k in base} if s else base
    out["champion"] = champion_id() == user_id
    return out


def champion_id():
    r = query("SELECT user_id FROM fighter_stats WHERE wins>=? ORDER BY rating DESC, wins DESC, updated_at ASC LIMIT 1",
              (CHAMPION_MIN_WINS,), one=True)
    return r["user_id"] if r else None


def leaderboard(limit=10):
    from . import dogeworld
    rows = query("SELECT s.*, u.wallet_address, u.name, p.display_name FROM fighter_stats s JOIN users u ON u.id=s.user_id "
                 "LEFT JOIN dogeworld_profiles p ON p.user_id=s.user_id WHERE s.wins+s.losses+s.draws>0 "
                 "ORDER BY s.rating DESC, s.wins DESC LIMIT ?", (limit,))
    champ = champion_id()
    return [{"rank": i + 1, "name": r["display_name"] or dogeworld.default_name(r), "rating": r["rating"],
             "wins": r["wins"], "losses": r["losses"], "draws": r["draws"], "kos": r["kos"], "streak": r["streak"],
             "champion": r["user_id"] == champ} for i, r in enumerate(rows)]
