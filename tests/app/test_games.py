"""DogeWorld games: one Game Pass for every game, any pass size, games switched on/off in Admin, multi-seat ratings."""
from conftest import first_variant, post
from test_dogeworld import _confirm, _login
from test_fightclub import _grant, _signed, _uid


def _entries(app, uid):
    with app.app_context():
        from store import games
        return games.entries(uid)


def _start(client, mid, game, uids, ranked):
    return _signed(client, "/dogeworld/internal/match/start", {"match_id": mid, "game": game, "uids": uids, "ranked": ranked})


def _result(client, mid, places=None, method="win", scores=None):
    return _signed(client, "/dogeworld/internal/match/result", {"match_id": mid, "places": places, "method": method, "scores": scores})


def test_games_are_rows_and_the_pass_size_is_the_owners_choice(app, client):
    a = _login(client, 0x6A1)
    uid = _uid(app, a)
    with app.app_context():
        from store.db import execute
        execute("UPDATE products SET status='active', price_minor=?, game_entries=25 WHERE slug='fight-pass-10'", (5 * 10**8,))
    post(client, "/bag/add", {"variant_id": first_variant(app, "fight-pass-10"), "quantity": 2})
    token = post(client, "/checkout", {"place": "1", "email": ""}).headers["Location"].rsplit("/", 1)[-1]
    _confirm(app, client, token)
    assert _entries(app, uid) == 50
    keys = [g["key"] for g in client.get("/dogeworld/api/games").json["games"]]
    assert keys == ["fight", "chess", "blocks", "poker"]


def test_one_entry_per_ranked_match_in_any_game(app, client):
    a, b = _uid(app, _login(client, 0x6A2)), _uid(app, _login(app.test_client(), 0x6A3))
    _grant(app, a, 3); _grant(app, b, 3)
    assert _start(client, "m-chess", "chess", [a, b], True).json["ok"]
    assert _start(client, "m-blocks", "blocks", [a, b], True).json["entries"] == {str(a): 1, str(b): 1}
    assert _start(client, "m-free", "poker", [a, None, None], False).json["ok"]     # casual with DogeAI: free
    assert _entries(app, a) == 1
    r = _result(client, "m-chess", {0: 1, 1: 2}, "checkmate")
    assert r.json["cards"][str(a)]["games"]["chess"]["wins"] == 1
    assert r.json["cards"][str(b)]["games"]["chess"]["rating"] < 1000


def test_admin_can_close_a_game_or_its_ranked_mode(app, client):
    a, b = _uid(app, _login(client, 0x6A4)), _uid(app, _login(app.test_client(), 0x6A5))
    _grant(app, a, 2); _grant(app, b, 2)
    with app.app_context():
        from store.db import execute
        execute("UPDATE games SET ranked_enabled=0 WHERE key='chess'")
        execute("UPDATE games SET enabled=0 WHERE key='poker'")
    assert _start(client, "c1", "chess", [a, b], True).json["code"] == "closed"
    assert _start(client, "c2", "chess", [a, b], False).json["ok"]
    assert _start(client, "p1", "poker", [a, b], False).json["code"] == "closed"
    assert _start(client, "x1", "nope", [a, b], False).json["code"] == "closed"
    assert "poker" not in [g["key"] for g in client.get("/dogeworld/api/games").json["games"]]
    assert _entries(app, a) == 2


def test_poker_table_rates_every_seat_by_finishing_place(app, client):
    cs = [app.test_client() for _ in range(4)]
    uids = [_uid(app, _login(c, 0x6B0 + i)) for i, c in enumerate(cs)]
    for u in uids:
        _grant(app, u, 1)
    assert _start(client, "t1", "poker", uids, True).json["ok"]
    r = _result(client, "t1", {0: 1, 1: 2, 2: 3, 3: 4}, "bust").json["cards"]
    ratings = [r[str(u)]["games"]["poker"]["rating"] for u in uids]
    assert ratings == sorted(ratings, reverse=True) and ratings[0] > 1000 > ratings[3]
    assert sum(ratings) - 4000 in (-2, -1, 0, 1, 2)


def test_blocks_keeps_best_scores_even_in_free_solo_play(app, client):
    a = _uid(app, _login(client, 0x6A6))
    assert _start(client, "s1", "blocks", [a], False).json["ok"]
    _result(client, "s1", {0: 1}, "score", {0: 4200})
    assert _start(client, "s2", "blocks", [a], False).json["ok"]
    _result(client, "s2", {0: 1}, "score", {0: 900})
    g = {g["key"]: g for g in client.get("/dogeworld/api/games").json["games"]}["blocks"]
    assert g["me"]["best_score"] == 4200 and g["leaderboard"][0]["score"] == 4200 and g["me"]["champion"]


def test_admin_games_page_toggles_and_grants(app, client):
    a = _login(client, 0x6A7)
    with app.app_context():
        from store.db import execute
        execute("UPDATE users SET role='admin' WHERE wallet_address=?", (a,))
    assert b"Doge Chess" in client.get("/admin/games").data
    post(client, "/admin/games", {"key": "chess", "name": "Shiba Chess", "tagline": "x", "sort_order": "5", "enabled": "1"})
    g = {g["key"]: g for g in client.get("/dogeworld/api/games").json["games"]}
    assert g["chess"]["name"] == "Shiba Chess" and g["chess"]["ranked"] is False
    post(client, "/admin/games", {"grant_to": a, "grant_n": "7"})
    assert client.get("/dogeworld/api/games").json["entries"] == 7
