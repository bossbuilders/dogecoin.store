"""ÐWallet pages and its small chain API.

Non-custodial: keys are created, encrypted and used only in the browser (store/static/wallet/). In production
the wallet lives on its own host (STORE_WALLET_HOST, e.g. wallet.dogecoin.store) so no other page of the store
can reach it. Shop pages talk to it through a popup (connect) that only answers the store's own origins.
"""
import hashlib
import json
import hmac
import re

from flask import (Blueprint, abort, current_app, jsonify, redirect, render_template, request, session, url_for)

from .. import doginals, money, names, onchain, settings, tokens, trades, treasury, walletchain
from .. import wallet as W
from ..chain import ChainError
from ..db import execute, now, query
from ..doge import is_address, is_p2pkh
from ..security import audit, csrf_token, current_user, rate_limit

bp = Blueprint("wallet", __name__, url_prefix="/wallet")

WALLET_CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; font-src 'self'; "
              "connect-src 'self'; manifest-src 'self'; worker-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'")


def wallet_host():
    return (current_app.config.get("WALLET_HOST") or "").strip().lower()


def wallet_origin():
    h = wallet_host()
    return f"https://{h}" if h else request.host_url.rstrip("/")


def store_origins():
    """Origins whose pages may ask the wallet to sign or pay."""
    raw = current_app.config.get("WALLET_ORIGINS") or ""
    out = [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]
    h = wallet_host()
    if not out and h.startswith("wallet."):
        base = h[len("wallet."):]
        out = [f"https://{base}", f"https://www.{base}"]
    if not h:
        out.append(request.host_url.rstrip("/"))
    return out


def preview_code():
    key = (current_app.config.get("SECRET_KEY") or "").encode()
    return hmac.new(key, b"dogecoin-store-wallet-preview", hashlib.sha256).hexdigest()[:24]


def _open():
    if not wallet_host() and current_app.config["ENV"] == "production":
        return False      # on the shop's own address, one mistake in any shop page could reach the keys. Set STORE_WALLET_HOST.
    if settings.get("wallet_enabled") or session.get("wallet_preview"):
        return True
    me = current_user()
    return bool(me and me["role"] == "admin")


@bp.before_request
def _host():
    h = wallet_host()
    if h and request.host.split(":")[0].lower() != h:
        if request.method == "GET" and not request.path.startswith("/wallet/api/"):
            return redirect(f"https://{h}{request.full_path.rstrip('?')}", 302)
        abort(404)
    if current_app.config.get("SESSION_COOKIE_SECURE") and not request.is_secure and request.path.startswith("/wallet/api/"):
        return jsonify(ok=False, error="Open ÐWallet with https://"), 403
    code = request.args.get("preview")
    if code and hmac.compare_digest(code.encode(), preview_code().encode()):
        session["wallet_preview"] = True


@bp.after_request
def _headers(resp):
    # Doginal pictures come from the store's own content address (sandboxed there), never from the wallet's.
    resp.headers["Content-Security-Policy"] = WALLET_CSP.replace("img-src 'self' data: blob:", "img-src 'self' data: blob: " + " ".join(store_origins()))
    if request.endpoint == "wallet.app_page" and _dweb():      # to collect a shop's orders, and to read back its own sites
        resp.headers["Content-Security-Policy"] = resp.headers["Content-Security-Policy"].replace("connect-src 'self'", "connect-src 'self' " + " ".join(_gateways("dweb_gateway", "dweb_more")))
    resp.headers["Cache-Control"] = "no-store"
    # The approval popup must keep its link to the shop page that opened it (to answer it), so only the main
    # wallet page cuts ties with other windows.
    if request.endpoint == "wallet.app_page":
        resp.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        resp.headers["Permissions-Policy"] = "camera=(self), microphone=(), geolocation=()"   # QR scanning in the wallet only
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


def _market_open():
    return _open() and (settings.get("market_enabled") or session.get("wallet_preview") or
                        (current_user() and current_user()["role"] == "admin"))


def _tokens_open():
    return _open() and (tokens.enabled() or session.get("wallet_preview") or (current_user() and current_user()["role"] == "admin"))


def _dweb():
    """ÐWeb's gateway address ('' if none is set), or None when publishing isn't open to this visitor."""
    from .. import settings
    if not _open() or not (settings.get("dweb_enabled") or session.get("wallet_preview") or (current_user() and current_user()["role"] == "admin")):
        return None
    return next(iter(_gateways("dweb_gateway")), "")


def _gateways(*which):
    urls = [u.strip().rstrip("/") for k in which for u in settings.get(k).split(",")]
    return [u for u in urls if re.fullmatch(r"https://[a-z0-9.-]+(:\d+)?|http://[a-z0-9.-]*localhost(:\d+)?", u)]


def _site_ai():
    from .. import sitemaker
    return bool(_dweb() is not None and settings.get("dogeai_enabled") and (sitemaker.enabled() or (current_user() and current_user()["role"] == "admin")))


def _names_open():
    return bool(_open() and (names.enabled() or session.get("wallet_preview") or (current_user() and current_user()["role"] == "admin")))


def _ctx(**kw):
    from .. import actionfees
    fee = actionfees.required("inscribe")
    return dict(csrf=csrf_token(), is_open=_open(), limits=W.limits(), store_origins=store_origins(), market_open=_market_open(),
                indexer=bool(current_app.config.get("DOGINALS_INDEXER_URL")),
                dweb=_dweb(), site_ai=_site_ai(), gateways=" ".join(_gateways("dweb_gateway", "dweb_more")) if _dweb() else "", names_open=_names_open(),
                ins_fee_koinu=str(fee[0]) if fee else "0", ins_fee_to=fee[1] if fee else "",
                ins_fee_doge=money.doge_str(fee[0]) if fee else "0", ins_prices=[[m, str(k)] for m, k in actionfees.inscribe_prices()],
                ins_to=actionfees.address() or "", ins_notice=actionfees.INSCRIBE_NOTICE, **kw)


@bp.get("/")
def app_page():
    return render_template("wallet/app.html", **_ctx())


@bp.get("/manifest.webmanifest")
def manifest():
    icon = lambda n: {"src": url_for("static", filename=f"wallet/icons/icon-{n}.png"), "sizes": f"{n}x{n}", "type": "image/png", "purpose": "any maskable"}
    resp = jsonify(name="ÐWallet", short_name="ÐWallet", description="Non-custodial Dogecoin wallet by Dogecoin.Store",
                   start_url="/wallet/", scope="/wallet/", display="standalone", background_color="#0b0b0b", theme_color="#0b0b0b",
                   icons=[icon(192), icon(512)])
    resp.mimetype = "application/manifest+json"
    return resp


@bp.get("/sw.js")
def service_worker():
    resp = current_app.send_static_file("wallet/sw.js")
    resp.headers["Service-Worker-Allowed"] = "/wallet/"
    resp.mimetype = "text/javascript"
    return resp


@bp.get("/offline")
def offline():
    return render_template("wallet/offline.html")


@bp.get("/connect")
def connect():
    return render_template("wallet/connect.html", **_ctx())


@bp.get("/api/rates")
def api_rates():
    """What 1 DOGE is worth in CAD and USD (the store's own rates, with source and time; none if too old)."""
    from .. import fx
    out = {}
    for c in fx.SUPPORTED:
        r = fx.latest(c, max_age_minutes=24 * 60)
        if r:
            out[c] = {"micro": r["rate_micro"], "source": r["source"], "at": r["fetched_at"]}
    return jsonify(ok=True, rates=out)


@bp.get("/api/history")
def api_history():
    """Recent transactions for the wallet's addresses, combined (moves between your own addresses net out)."""
    if not _open():
        return jsonify(ok=False, error="The wallet isn't open yet."), 403
    addrs = [a for a in request.args.get("addresses", "").split(",") if is_address(a)][:3]
    if not addrs:
        return jsonify(ok=False, error="Not a Dogecoin address."), 400
    rate_limit("wallet_coins")
    merged = {}
    try:
        for a in addrs:
            for t in walletchain.history(a):
                e = merged.setdefault(t["txid"], {"txid": t["txid"], "delta_koinu": 0, "confirmations": t["confirmations"],
                                                  "time": t["time"], "addresses": []})
                e["delta_koinu"] += t["delta_koinu"]
                e["addresses"].append(a)
    except ChainError as e:
        return jsonify(ok=False, error="Couldn't reach the Dogecoin network. Try again in a minute.", detail=str(e)[:200]), 503
    items = sorted(merged.values(), key=lambda e: (e["confirmations"] != 0, e["confirmations"]))
    return jsonify(ok=True, items=items[:60])


@bp.get("/api/coins")
def api_coins():
    if not _open():
        return jsonify(ok=False, error="The wallet isn't open yet."), 403
    address = (request.args.get("address") or "").strip()
    if not is_address(address):
        return jsonify(ok=False, error="Not a Dogecoin address."), 400
    rate_limit("wallet_coins")
    try:
        coins = walletchain.utxos(address)
    except ChainError as e:
        return jsonify(ok=False, error="Couldn't reach the Dogecoin network. Try again in a minute.", detail=str(e)[:200]), 503
    walletchain.mark(coins)
    return jsonify(ok=True, address=address, coins=coins, limits=W.limits(), sent_today=W.sent_today(address))


@bp.get("/api/indexer")
def api_indexer():
    """How far the Doginals indexer is."""
    from .. import network
    if not _open():
        return jsonify(ok=False, error="The wallet isn't open yet."), 403
    rate_limit("wallet_coins")
    return jsonify(ok=True, tokens=bool(_tokens_open()), network=network.enabled(), **tokens.status())


@bp.post("/api/mynodes")
def api_mynodes():
    """The wallet's own nodes on Ðnode. Signed, because which address owns which node isn't public."""
    from .. import network
    from ..db import now
    from ..dogecrypto import verify_message
    if not _open() or not network.enabled():
        return jsonify(ok=False, error="Ðnode isn't open."), 403
    rate_limit("wallet_coins")
    b = request.get_json(silent=True) or {}
    address, ts = str(b.get("address") or ""), b.get("ts")
    if not isinstance(ts, int) or abs(now() - ts) > 600 or not is_p2pkh(address) or \
            not verify_message(address, f'DOGE-ACTION:v1\n{{"action":"wallet.nodes","ts":{ts}}}', str(b.get("sig") or "")):
        return jsonify(ok=False, error="That signature doesn't match."), 400
    return jsonify(ok=True, nodes=[{"name": r["name"], "online": bool(network.online(r)), "height": r["height"], "tip": network.chain_tip(), "indexer": bool(r["indexer"]),
                                    "index_behind": network.index_lag(r) if r["indexer"] else None} for r in network.nodes() if r["owner_address"] == address])


@bp.get("/api/tokens")
def api_tokens():
    """DRC-20 and Dunes on an address. Never guesses: 503 when it can't be sure."""
    if not _tokens_open():
        return jsonify(ok=False, error="Tokens aren't open in ÐWallet yet."), 403
    address = (request.args.get("address") or "").strip()
    if not is_address(address):     # shared wallets (P2SH) hold Doginals and tokens too
        return jsonify(ok=False, error="Not a Dogecoin address."), 400
    rate_limit("wallet_coins")
    got = tokens.of(address)
    if got is None:
        return jsonify(ok=False, error="Token balances can't be confirmed right now. Your tokens are safe; try again in a few minutes."), 503
    return jsonify(ok=True, address=address, **got)


@bp.post("/api/site-draft")
def api_site_draft():
    """DogeAI fills in the website form. It publishes nothing and changes nothing here."""
    from .. import dogeai, sitemaker
    if not _site_ai():
        return jsonify(ok=False, error="DogeAI doesn't make websites here yet."), 403
    rate_limit("site_ai")
    b = request.get_json(silent=True)
    b = b if isinstance(b, dict) else {}
    try:
        page, left_out = sitemaker.draft(b.get("say"), b.get("now"), (current_user() or {"id": None})["id"])
    except dogeai.DogeAIError as e:
        return jsonify(ok=False, error=str(e)), 400
    return jsonify(ok=True, page=page, left_out=left_out)


@bp.get("/api/names")
@bp.get("/api/names/<name>")
def api_names(name=None):
    """One name, or every name on an address. Never guesses: 503 when it can't be sure."""
    if not _names_open():
        return jsonify(ok=False, error="Names aren't open in ÐWallet yet."), 403
    address = (request.args.get("address") or "").strip()
    if name is None and not is_address(address):
        return jsonify(ok=False, error="Not a Dogecoin address."), 400
    if name is not None and not names.normal(name):
        return jsonify(ok=False, error="A name is letters, numbers and dashes, then .doge or .dogecoin."), 400
    rate_limit("wallet_coins")
    got = names.held_by(address) if name is None else names.look_up(name)
    if got is None:
        return jsonify(ok=False, error="Names can't be checked right now. Try again in a few minutes."), 503
    return jsonify(ok=True, names=got) if name is None else jsonify(ok=True, **got)


@bp.get("/api/doginals")
def api_doginals():
    """The Doginals on an address: which coin each sits on, and what it is."""
    if not _open():
        return jsonify(ok=False, error="The wallet isn't open yet."), 403
    address = (request.args.get("address") or "").strip()
    if not is_address(address):     # shared wallets (P2SH) hold Doginals and tokens too
        return jsonify(ok=False, error="Not a Dogecoin address."), 400
    rate_limit("wallet_coins")
    try:
        coins = walletchain.utxos(address)
    except ChainError:
        return jsonify(ok=False, error="Couldn't reach the Dogecoin network. Try again in a minute."), 503
    items, unknown = [], 0
    for c in coins[:150]:
        on = walletchain.output_info(c["txid"], c["vout"])
        if on is None:
            unknown += 1
            continue
        ids, waiting = on["ids"], {t[0]: {"ticker": t[1], "amount": t[2]} for t in on["transfers"] or []}
        for iid in ids:
            meta = walletchain.inscription(iid) or {}
            items.append({"id": iid, "transfer": waiting.get(iid), "dunes": sorted(on["dunes"] or {}), "txid": c["txid"], "vout": c["vout"], "koinu": c["koinu"], "shared": len(ids) > 1,
                          "number": meta.get("number"), "content_type": meta.get("content_type") or "", "satpoint": meta.get("satpoint")})
        if len(items) >= 100:
            break
    listed = {r["outpoint"]: r["public_id"] for r in doginals.query(
        "SELECT outpoint, public_id FROM doginal_listings WHERE seller_address=? AND status='active'", (address,))}
    for it in items:
        it["listing"] = listed.get(f"{it['txid']}:{it['vout']}")
    return jsonify(ok=True, address=address, doginals=items, unknown=unknown, indexer=bool(walletchain.indexers()) or
                   current_app.config["CHAIN_ADAPTERS"] == "fake")


@bp.get("/api/market")
def api_market():
    return jsonify(ok=True, open=bool(_market_open()), fee_bps=doginals.fee_bps(), fee_address=doginals.fee_address())


@bp.get("/api/listing/<pid>")
def api_listing(pid):
    if not _market_open():
        return jsonify(ok=False, error="The marketplace isn't open yet."), 403
    doginals.refresh(pid)
    lst = doginals.get(pid)
    if not lst:
        return jsonify(ok=False, error="That listing doesn't exist."), 404
    return jsonify(ok=True, listing=lst)


@bp.post("/api/listings")
def api_list():
    if not _market_open():
        return jsonify(ok=False, error="The marketplace isn't open yet."), 403
    rate_limit("wallet_send")
    try:
        pid = doginals.create_listing(request.get_json(silent=True) or {})
    except doginals.MarketError as e:
        return jsonify(ok=False, error=str(e)), 400
    audit("market.list", "doginal_listing", pid)
    return jsonify(ok=True, id=pid, listing=doginals.get(pid))


@bp.post("/api/listings/<pid>/bid")
def api_bid(pid):
    if not _market_open():
        return jsonify(ok=False, error="The marketplace isn't open yet."), 403
    rate_limit("wallet_send")
    try:
        amount, bid = doginals.place_bid(pid, str((request.get_json(silent=True) or {}).get("hex") or ""))
    except doginals.MarketError as e:
        return jsonify(ok=False, error=str(e)), 400
    audit("market.bid", "doginal_listing", pid, amount_koinu=amount)
    return jsonify(ok=True, listing=doginals.get(pid), bid=bid)


@bp.post("/api/listings/<pid>/bids")
def api_bids(pid):
    b = request.get_json(silent=True) or {}
    try:
        return jsonify(ok=True, bids=doginals.bids_for_seller(pid, str(b.get("seller") or ""), int(b.get("ts") or 0), str(b.get("sig") or "")))
    except (doginals.MarketError, ValueError) as e:
        return jsonify(ok=False, error=str(e)), 400


@bp.post("/api/bids/<int:bid_id>/withdraw")
def api_withdraw(bid_id):
    b = request.get_json(silent=True) or {}
    try:
        doginals.withdraw_bid(bid_id, str(b.get("bidder") or ""), int(b.get("ts") or 0), str(b.get("sig") or ""))
    except (doginals.MarketError, ValueError) as e:
        return jsonify(ok=False, error=str(e)), 400
    return jsonify(ok=True)


@bp.post("/api/listings/<pid>/hide")
def api_hide(pid):
    b = request.get_json(silent=True) or {}
    try:
        doginals.hide(pid, str(b.get("seller") or ""), int(b.get("ts") or 0), str(b.get("sig") or ""))
    except (doginals.MarketError, ValueError) as e:
        return jsonify(ok=False, error=str(e)), 400
    return jsonify(ok=True)


MAX_INSCRIBE_TXS = 420        # about 600 KB; past ~24 parts the rest waits for blocks (Dogecoin's unconfirmed-chain limit)


def _chain_limit(msg):
    m = msg.lower()
    return any(w in m for w in ("too-long-mempool-chain", "too long mempool chain", "mempool chain", "too many unconfirmed"))


@bp.post("/api/inscribe")
def api_inscribe():
    """Send an inscription chain built in ÐWallet. Each transaction spends the previous one's coin; the last one
    delivers the new asset to one of the wallet's own addresses. The first one also pays the platform's inscription
    fee (when set). `start` resumes a chain that stopped part-way, e.g. while waiting for a block on a big file."""
    from .. import actionfees
    if not _open():
        return jsonify(ok=False, error="The wallet isn't open yet."), 403
    rate_limit("wallet_inscribe")
    body = request.get_json(silent=True) or {}
    hexes, own = body.get("hexes"), [a for a in (body.get("own") or []) if isinstance(a, str) and is_p2pkh(a)][:4]
    start = body.get("start") or 0
    if not isinstance(hexes, list) or not 2 <= len(hexes) <= MAX_INSCRIBE_TXS or not own or not isinstance(start, int) or not 0 <= start < len(hexes):
        return jsonify(ok=False, error="That isn't an inscription."), 400
    try:
        txs = [W.parse_tx(bytes.fromhex(str(h))) for h in hexes]
        ids = [W.txid_of(bytes.fromhex(str(h))) for h in hexes]
    except Exception:
        return jsonify(ok=False, error="That isn't an inscription."), 400
    for k in range(1, len(txs)):
        v0 = txs[k]["vin"][0]
        if v0["txid"] != ids[k - 1] or v0["vout"] != 0 or W.address_of_script(txs[k - 1]["vout"][0]["script"]) is None:
            return jsonify(ok=False, error="That isn't an inscription."), 400
    from .. import world
    fee_to = actionfees.address()
    g = world.genesis()
    world_to = g["fee_address"] if g else None
    fee_paid = world_paid = 0
    for k, t in enumerate(txs):                     # only the chain's own coins, change to this wallet, and the platform fee
        for i, o in enumerate(t["vout"]):
            a = W.address_of_script(o["script"])
            if fee_to and k == 0 and i > 0 and a == fee_to:
                fee_paid += o["value"]
                if a == world_to:
                    world_paid += o["value"]
                continue
            if world_to and k == 0 and i > 0 and a == world_to:     # DogeWorld: the world's fee, in the inscription's own transaction
                world_paid += o["value"]
                continue
            if not (a in own or (i == 0 and a and a.startswith(("9", "A")))):
                return jsonify(ok=False, error="An inscription can only pay this wallet."), 400
    if W.address_of_script(txs[-1]["vout"][0]["script"]) not in own or txs[-1]["vout"][0]["value"] > 1_000_000:
        return jsonify(ok=False, error="The new asset must go to this wallet."), 400
    iid = ids[-1] + "i0"
    if not query("SELECT 1 FROM inscriptions WHERE id=?", (iid,), one=True):      # carrying one on: it was checked when it began
        raw = {i: bytes.fromhex(str(h)) for i, h in zip(ids, hexes)}
        try:
            ctype, data, read = onchain.read_inscription(iid, raw.get, MAX_INSCRIBE_TXS)
        except (ValueError, IndexError):
            return jsonify(ok=False, error="That isn't an inscription."), 400
        if read != ids[1:]:
            return jsonify(ok=False, error="That isn't an inscription."), 400
        # Begun before there was one price and a warning: the wallet says so, and it pays what it was told then.
        old = body.get("began_before") is True
        kind = world.inscription_kind(ctype, data, own) if g else None
        if world_paid and not (kind and kind[0] == "act"):
            return jsonify(ok=False, refused=True, error="Only DogeWorld actions pay the world's fee address. Nothing was sent."), 400
        if kind:                                    # a world action pays the world's fee instead of the store's price
            least, old = 0, True
            if world_paid < kind[1]:
                return jsonify(ok=False, refused=True, error="These world actions need their fee paid to the world. Nothing was sent. Reload ÐWallet and try again."), 400
        else:
            least = actionfees.fee_koinu("inscribe") if old and fee_to else actionfees.inscribe_least(ctype, data, sum(len(b) for b in raw.values()))
        if fee_paid < least:
            return jsonify(ok=False, refused=True, error="The price of an inscription has changed. Nothing was sent. Reload ÐWallet and try again."), 400
        notice = body.get("notice") if isinstance(body.get("notice"), dict) else {}
        version, lang = notice.get("version"), notice.get("lang")
        if old or actionfees.is_token_transfer(ctype, data):
            version = lang = ""
        elif version != actionfees.INSCRIBE_NOTICE or lang not in ("fr", "en"):
            return jsonify(ok=False, refused=True, error="Read and tick the warning first. Nothing was sent. If you don't see it, reload ÐWallet."), 400
        execute("INSERT OR IGNORE INTO inscriptions(id, address, notice, notice_lang, content_type, bytes, fee_koinu, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (iid, own[0], version, lang, ctype[:100], len(data), fee_paid + world_paid, now()))
    sent = start
    try:
        for h in hexes[start:]:
            walletchain.broadcast(str(h))
            sent += 1
    except ChainError as e:
        waiting = _chain_limit(str(e)) or (sent > start and sent - start >= 20)
        return jsonify(ok=False, sent=sent, txids=ids, waiting=waiting,
                       error=("Big file: waiting for the next block to send the rest. Keep this page open; it continues by itself."
                              if waiting else "The network didn't take every part yet. Your wallet will finish it: press Continue."),
                       detail=str(e)[:300]), 502
    execute("UPDATE inscriptions SET sent_at=? WHERE id=? AND sent_at IS NULL", (now(), iid))
    audit("wallet.inscribe", "wallet", ids[-1], parts=len(hexes), fee_koinu=fee_paid, world_fee_koinu=world_paid)
    return jsonify(ok=True, sent=sent, txids=ids, id=ids[-1] + "i0")


@bp.post("/api/send")
def api_send():
    if not _open():
        return jsonify(ok=False, error="The wallet isn't open yet."), 403
    rate_limit("wallet_send")
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    raw, own = str(body.get("hex") or ""), [a for a in body["own"] if isinstance(a, str)] if isinstance(body.get("own"), list) else []
    try:
        hit = doginals.check_purchase(raw)
        room = trades.match_completion(raw)
    except doginals.MarketError as e:
        return jsonify(ok=False, error=str(e)), 400
    except Exception:
        return jsonify(ok=False, error="That isn't a transaction."), 400
    bought = hit[0] if hit and hit[1] == "sold" else None
    if bought and not _market_open():
        return jsonify(ok=False, error="The marketplace isn't open yet."), 403
    counted = None
    if bought and bought["kind"] == "english" and bought["seller_address"] in own:
        counted = bought["value_koinu"]                       # the seller completing a bid gives only the Doginal
    elif room:
        counted = trades.given_by(room, own)
    try:
        # A second safety net behind the wallet's own check: Dunes only leave when the wallet says it's sending them.
        if body.get("dunes") is not True and any(walletchain.known_dunes(i["txid"], i["vout"]) for i in W.parse_tx(bytes.fromhex(raw))["vin"]):
            raise W.WalletError("One of those coins holds Dunes tokens, so it wasn't spent. Refresh ÐWallet and try again.")
        info = W.check(raw, own, counted)
    except W.WalletError as e:
        return jsonify(ok=False, error=str(e)), 400
    try:
        txid = walletchain.broadcast(raw)
    except ChainError as e:
        msg = str(e)
        nice = ("The network refused it: those coins may already be spent. Refresh and try again."
                if any(w in msg.lower() for w in ("spent", "conflict", "missing")) else
                "The Dogecoin network didn't accept it right now. Nothing was sent. Try again in a minute.")
        return jsonify(ok=False, error=nice, detail=msg[:300]), 502
    W.record(txid, info["from"], info["out_koinu"])
    try:
        from .. import actionfees
        actionfees.observe(info["tx"], txid)               # platform fees for DogeWorld actions (OP_RETURN DSF:<token>)
    except Exception:
        current_app.logger.exception("action fee check failed for %s", txid)
    if bought:
        doginals.mark_sold(bought, txid, raw)
    if hit:
        doginals.end_moved(raw)
    if room:
        trades.mark_done(room, txid)
    audit("wallet.send", "wallet", txid, out_koinu=info["out_koinu"])
    return jsonify(ok=True, txid=txid, out_koinu=info["out_koinu"])


# ---------- studio collections (ÐWallet reads them with the project's export token) ----------
@bp.get("/api/studio/<pid>")
def api_studio_items(pid):
    from .. import studio
    p = studio.get(pid, token=request.args.get("t", ""))
    if not p:
        return jsonify(ok=False, error="That collection link isn't valid."), 404
    return jsonify(ok=True, name=p["name"], size=p["size"], items=studio.items(p))


@bp.post("/api/studio/<pid>/inscribed")
def api_studio_inscribed(pid):
    from .. import studio
    b = request.get_json(silent=True) or {}
    p = studio.get(pid, token=str(b.get("t") or ""))
    if not p:
        return jsonify(ok=False, error="That collection link isn't valid."), 404
    try:
        studio.mark_inscribed(p, b.get("n"), b.get("inscription"))
    except (studio.StudioError, ValueError, TypeError) as e:
        return jsonify(ok=False, error=str(e)), 400
    return jsonify(ok=True)


# ---------- drops ----------
def _drop(fn):
    if not _market_open():
        return jsonify(ok=False, error="The marketplace isn't open yet."), 403
    from .. import drops
    try:
        return fn(drops, request.get_json(silent=True) or {})
    except (drops.DropError, ValueError, TypeError, KeyError) as e:
        return jsonify(ok=False, error=str(e)), 400


@bp.post("/api/drops")
def api_drop_save():
    rate_limit("drop_save")
    def go(drops, b):
        slug = drops.save(b)
        audit("drop.save", "drop", slug)
        return jsonify(ok=True, drop={**drops.get(slug), "preview": drops.preview_token(slug)})
    return _drop(go)


@bp.get("/api/drops")
def api_drops_mine():
    from .. import drops
    a = request.args.get("creator", "")
    return jsonify(ok=True, drops=[d for d in drops.by_creator(a) if not d["private"]] if is_p2pkh(a) else [])


@bp.post("/api/drops/mine")
def api_drops_signed():
    """The creator's own list, drafts included, each with the code that opens its preview."""
    rate_limit("wallet_coins")
    return _drop(lambda drops, b: jsonify(ok=True, drops=drops.mine(b)))


@bp.get("/api/drops/<slug>")
def api_drop_get(slug):
    from .. import drops
    d = drops.visible(slug, request.args.get("code"))
    return (jsonify(ok=True, drop=d) if d else (jsonify(ok=False, error="That drop doesn't exist."), 404))


@bp.post("/api/drops/<slug>/listings")
def api_drop_listings(slug):
    rate_limit("drop_save")
    def go(drops, b):
        done, left = drops.add_listings(slug, b.get("listings"))
        audit("drop.listings", "drop", slug, n=len(done))
        return jsonify(ok=True, listed=len(done), left=left)
    return _drop(go)


@bp.post("/api/drops/<slug>/cancel")
def api_drop_cancel(slug):
    def go(drops, b):
        drops.cancel(slug, str(b.get("creator") or ""), b.get("ts"), b.get("sig"))
        audit("drop.cancel", "drop", slug)
        return jsonify(ok=True)
    return _drop(go)


# ---------- trade rooms ----------
def _trade(fn):
    b = request.get_json(silent=True) or {}
    try:
        return fn(b)
    except (trades.TradeError, ValueError, TypeError, KeyError) as e:
        return jsonify(ok=False, error=str(e) or "Bad request."), 400


@bp.post("/api/trades")
def api_trade_new():
    if not _market_open():
        return jsonify(ok=False, error="Trades open with the marketplace."), 403
    rate_limit("wallet_send")
    return _trade(lambda b: jsonify(ok=True, id=trades.create(str(b.get("a") or ""), str(b.get("b") or ""), int(b["ts"]), b.get("sig"))))


@bp.get("/api/trades/<pid>")
def api_trade_get(pid):
    try:
        return jsonify(ok=True, room=trades.public(trades._row(pid)))
    except trades.TradeError as e:
        return jsonify(ok=False, error=str(e)), 404


@bp.post("/api/trades/<pid>/offer")
def api_trade_offer(pid):
    rate_limit("wallet_coins")
    return _trade(lambda b: (trades.set_offer(pid, b["address"], b.get("offer"), int(b["ts"]), b.get("sig")),
                             jsonify(ok=True, room=trades.public(trades._row(pid))))[1])


@bp.post("/api/trades/<pid>/agree")
def api_trade_agree(pid):
    return _trade(lambda b: (trades.lock(pid, b["address"], b.get("a_hash"), b.get("b_hash"), int(b["ts"]), b.get("sig")),
                             jsonify(ok=True, room=trades.public(trades._row(pid))))[1])


@bp.post("/api/trades/<pid>/signed")
def api_trade_signed(pid):
    return _trade(lambda b: (trades.post_signed(pid, b["address"], str(b.get("tx_hex") or ""), int(b["ts"]), b.get("sig")),
                             jsonify(ok=True, room=trades.public(trades._row(pid))))[1])


@bp.post("/api/trades/<pid>/close")
def api_trade_close(pid):
    return _trade(lambda b: (trades.close(pid, b["address"], int(b["ts"]), b.get("sig")), jsonify(ok=True))[1])


# ---------- shared wallets (multisig treasuries) ----------
def _treasury_or_404(tid):
    t = treasury.get(tid)
    if not t:
        abort(404)
    return t


@bp.get("/api/treasuries")
@bp.get("/api/treasuries/waiting")
def api_treasuries_old():
    return jsonify(ok=False, error="ÐWallet has changed. Reload the page."), 410


@bp.post("/api/treasuries/<any(mine, waiting):what>")
def api_treasuries(what):
    """The shared wallets a key is in, or what waits for its signature: only for whoever can sign with that key."""
    if not _open():
        return jsonify(ok=False, error="The wallet isn't open yet."), 403
    rate_limit("wallet_coins")
    body = request.get_json(silent=True) or {}
    try:
        return jsonify(ok=True, items=treasury.list_mine(body) if what == "mine" else treasury.waiting_mine(body))
    except treasury.TreasuryError as e:
        return jsonify(ok=False, error=str(e)), 403


@bp.get("/api/paytags/<tag>")
def api_paytag(tag):
    from .. import paytags
    if not _open():
        return jsonify(ok=False, error="The wallet isn't open yet."), 403
    rate_limit("wallet_coins")
    row = paytags.get(tag)
    if not row or not row["active"]:
        return jsonify(ok=False, error="No one has that ÐTag."), 404
    return jsonify(ok=True, **paytags.public(row))


@bp.get("/api/paytags")
def api_paytags_of():
    from .. import paytags
    if not _open():
        return jsonify(ok=False, error="The wallet isn't open yet."), 403
    address = (request.args.get("address") or "").strip()
    if not is_address(address):
        return jsonify(ok=False, error="Not a Dogecoin address."), 400
    return jsonify(ok=True, items=paytags.of_address(address))


@bp.post("/api/paytags/<action>")
def api_paytag_act(action):
    from .. import paytags
    if not _open():
        return jsonify(ok=False, error="The wallet isn't open yet."), 403
    rate_limit("wallet_treasury")
    body = request.get_json(silent=True) or {}
    try:
        if action == "claim":
            r = paytags.claim(body)
            audit("wallet.paytag.claim", "paytag", r["tag"])
            return jsonify(ok=True, **r)
        if action == "release":
            paytags.release(body)
            return jsonify(ok=True)
    except (paytags.TagError, treasury.TreasuryError) as e:
        return jsonify(ok=False, error=str(e)), 400
    abort(404)


@bp.post("/api/seller-payout")
def api_seller_payout():
    if not _open():
        return jsonify(ok=False, error="The wallet isn't open yet."), 403
    rate_limit("wallet_treasury")
    body = request.get_json(silent=True) or {}
    try:
        shops = treasury.seller_payout(body)
    except treasury.TreasuryError as e:
        return jsonify(ok=False, error=str(e)), 400
    audit("seller.payout_address", "seller", ",".join(shops), address=body.get("address"))
    return jsonify(ok=True, shops=shops)


@bp.post("/api/treasuries")
def api_treasury_create():
    if not _open():
        return jsonify(ok=False, error="The wallet isn't open yet."), 403
    rate_limit("wallet_treasury")
    try:
        tid = treasury.create(request.get_json(silent=True) or {})
    except treasury.TreasuryError as e:
        return jsonify(ok=False, error=str(e)), 400
    audit("wallet.treasury.create", "treasury", tid)
    return jsonify(ok=True, **treasury.public(treasury.get(tid)))


@bp.get("/api/treasuries/<tid>")
def api_treasury(tid):
    if not _open():
        return jsonify(ok=False, error="The wallet isn't open yet."), 403
    return jsonify(ok=True, **treasury.public(_treasury_or_404(tid)))


@bp.post("/api/treasury-invites")
def api_treasury_invite():
    if not _open():
        return jsonify(ok=False, error="The wallet isn't open yet."), 403
    rate_limit("wallet_treasury")
    try:
        iid = treasury.invite(request.get_json(silent=True) or {})
    except treasury.TreasuryError as e:
        return jsonify(ok=False, error=str(e)), 400
    audit("wallet.treasury.invite", "treasury_invite", iid)
    return jsonify(ok=True, **treasury.public_invite(treasury.get_invite(iid)))


@bp.get("/api/treasury-invites/<iid>")
def api_treasury_invite_get(iid):
    if not _open():
        return jsonify(ok=False, error="The wallet isn't open yet."), 403
    inv = treasury.get_invite(iid)
    if not inv:
        abort(404)
    return jsonify(ok=True, **treasury.public_invite(inv))


@bp.post("/api/treasury-invites/<iid>/<action>")
def api_treasury_invite_act(iid, action):
    if not _open():
        return jsonify(ok=False, error="The wallet isn't open yet."), 403
    rate_limit("wallet_treasury")
    inv, body = treasury.get_invite(iid), request.get_json(silent=True) or {}
    if not inv or action not in ("join", "leave", "finish"):
        abort(404)
    try:
        if action == "join":
            treasury.join(inv, body)
        elif action == "leave":
            treasury.leave(inv, body)
        else:
            tid = treasury.finish(inv, body)
            audit("wallet.treasury.create", "treasury", tid, invite=iid)
    except treasury.TreasuryError as e:
        return jsonify(ok=False, error=str(e)), 400
    return jsonify(ok=True, **treasury.public_invite(treasury.get_invite(iid)))


# ---------- shared wallets: a view-only page and a statement (for a partner or an accountant) ----------
def _statement(t):
    """Every payment in or out of the shared wallet, newest first, with what the members wrote for it."""
    import datetime
    sent = {p["txid"]: p for p in query("SELECT * FROM treasury_proposals WHERE treasury_id=? AND status='sent'", (t["id"],))}
    names = {m["pub"]: m["name"] for m in query("SELECT pub, name FROM treasury_members WHERE treasury_id=?", (t["id"],))}
    try:
        hist = walletchain.history(t["address"], limit=200)
    except ChainError:
        hist = None
    rows = []
    for h in hist or []:
        p = sent.get(h["txid"])
        pays = json.loads(p["pays"]) if p else []
        when = h.get("time") or ""
        try:
            when = datetime.datetime.fromisoformat(str(when).replace("Z", "+00:00")).strftime("%Y-%m-%d %H:%M UTC") if when else ""
        except ValueError:
            when = str(when)[:20]
        signers = [names.get(r["pub"]) or r["pub"][:10] for r in query("SELECT pub FROM treasury_sigs WHERE proposal_id=?", (p["id"],))] if p else []
        k = int(h["delta_koinu"])
        rows.append({"date": when or "unconfirmed", "txid": h["txid"], "koinu_s": str(k), "amount": money.doge_str(abs(k)),
                     "fee": money.doge_str(p["fee_koinu"]) if p else "", "to": ", ".join(x["address"] for x in pays),
                     "memo": p["memo"] if p else "", "kind": p["kind"] if p else ("in" if k >= 0 else "out"), "signed_by": ", ".join(signers),
                     "confirmations": h.get("confirmations", 0)})
    return rows, hist is not None


@bp.get("/shared/<tid>")
def shared_view(tid):
    if not _open():
        abort(404)
    t = _treasury_or_404(tid)
    rows, ok = _statement(t)
    balance, holds = None, []
    try:
        coins = walletchain.mark(walletchain.utxos(t["address"]))
        balance = money.doge_str(sum(int(c["koinu"]) for c in coins))
        ins = sum(1 for c in coins if c["inscriptions"] is True)
        dunes = sum(1 for c in coins if c["dunes"] is True)
        if ins:
            holds.append(f"{ins} coin{'s' if ins > 1 else ''} with a Doginal")
        if dunes:
            holds.append(f"{dunes} coin{'s' if dunes > 1 else ''} with Dunes")
    except ChainError:
        pass
    nxt = treasury.follow(t)
    purpose = {"business": "Business", "dao": "DAO / group fund", "executive": "DOGExecutive", "escrow": "Deal (escrow)"}.get(t["purpose"], "Shared wallet")
    resp = current_app.make_response(render_template("wallet/shared_view.html", t=t, rows=rows, balance=balance, holds=holds, csrf=csrf_token(),
                                                     members=query("SELECT pub, name FROM treasury_members WHERE treasury_id=?", (t["id"],)),
                                                     moved=nxt["id"] if nxt and nxt["id"] != t["id"] else None, purpose=purpose))
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


@bp.get("/shared/<tid>/statement.csv")
def shared_statement(tid):
    import csv
    import io
    if not _open():
        abort(404)
    t = _treasury_or_404(tid)
    rows, ok = _statement(t)
    if not ok:
        return jsonify(ok=False, error="Couldn't reach the Dogecoin network. Try again in a minute."), 503
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["date", "txid", "direction", "amount_doge", "network_fee_doge", "paid_to", "memo", "kind", "signed_by", "confirmations"])
    for r in rows:
        cells = [r["date"], r["txid"], "out" if r["koinu_s"].startswith("-") else "in", ("-" if r["koinu_s"].startswith("-") else "") + r["amount"],
                 r["fee"], r["to"], r["memo"], r["kind"], r["signed_by"], r["confirmations"]]
        # A spreadsheet must never run a member's memo as a formula.
        w.writerow(["'" + c if isinstance(c, str) and c[:1] in ("=", "+", "-", "@", "\t", "\r") and not c.lstrip("-").replace(".", "", 1).isdigit() else c for c in cells])
    resp = current_app.make_response(out.getvalue())
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in t["name"])[:40] or "shared-wallet"
    resp.headers["Content-Type"] = "text/csv; charset=utf-8"
    resp.headers["Content-Disposition"] = f'attachment; filename="{safe}-statement.csv"'
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.post("/api/treasuries/<tid>/<action>")
def api_treasury_act(tid, action):
    if not _open():
        return jsonify(ok=False, error="The wallet isn't open yet."), 403
    rate_limit("wallet_treasury")
    t, body = _treasury_or_404(tid), request.get_json(silent=True) or {}
    try:
        if action == "propose":
            pid = treasury.propose(t, body)
            audit("wallet.treasury.propose", "treasury", tid, proposal=pid)
        elif action == "plan":
            treasury.plan(t, body)
        elif action == "unplan":
            treasury.unplan(t, body)
        else:
            p = treasury.proposal(t, body.get("proposal") or 0)
            if not p:
                abort(404)
            if action == "sign":
                treasury.add_sigs(t, p, body)
            elif action == "cancel":
                treasury.cancel(t, p, body)
            elif action == "send":
                raw = treasury.check_final(t, p, str(body.get("hex") or ""))
                info = W.check(raw.hex(), [t["address"]])
                try:
                    txid = walletchain.broadcast(raw.hex())
                except ChainError as e:
                    return jsonify(ok=False, error="The Dogecoin network didn't accept it. The coins may already be spent: refresh.", detail=str(e)[:300]), 502
                W.record(txid, t["address"], info["out_koinu"])
                treasury.mark_sent(p, txid)
                audit("wallet.treasury.send", "treasury", tid, txid=txid)
            else:
                abort(404)
    except (treasury.TreasuryError, W.WalletError) as e:
        return jsonify(ok=False, error=str(e)), 400
    return jsonify(ok=True, **treasury.public(t))


# ---------- DogeWorld (beta) ----------
@bp.get("/api/world/genesis")
def api_world_genesis():
    """The world's starting record (fee address, fees, issuer), so ÐWallet can build and pay for world actions."""
    from .. import world
    g = world.genesis()
    if not _open() or not g:
        return jsonify(ok=False, error="DogeWorld isn't open yet."), 404
    return jsonify(ok=True, genesis=g, sha256=world.record()["sha256"])


@bp.get("/api/world/<path:rest>")
def api_world(rest):
    """ÐWallet's questions to the nodes that run DogeWorld (the same as /network/api/v1/world/, on the wallet's host)."""
    from .. import world
    from ..network import PATH_RE
    if not _open() or world.published() is None or not settings.get("network_enabled"):
        return jsonify(ok=False, error="DogeWorld isn't open yet."), 404
    path = "/world/v1/" + rest + (("?" + request.query_string.decode()) if request.query_string else "")
    if not PATH_RE.match(path):
        return jsonify(ok=False, error="Not a DogeWorld question."), 400
    rate_limit("world_relay")
    got = world.ask(path)
    if got is None:
        return jsonify(ok=False, error="No node that runs DogeWorld answered. Try again in a minute."), 503
    try:
        d = json.loads(got[2])
    except ValueError:
        return jsonify(ok=False, error="A node gave an odd answer."), 502
    if got[0] != 200:
        return jsonify(ok=False, error=(d.get("error") if isinstance(d, dict) else None) or "The node couldn't answer."), got[0]
    resp = jsonify(ok=True, **d) if isinstance(d, dict) else jsonify(ok=True, list=d)
    resp.headers["Cache-Control"] = "no-store"
    return resp
