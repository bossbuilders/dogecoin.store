"""Dogecoin.Store application factory.

Run locally:  STORE_ENV=development flask --app store.app init-db && flask --app store.app seed-dev && flask --app store.app run -p 5080
Production:   gunicorn -w 3 -b 127.0.0.1:5080 'store.app:create_app()'   (see deploy/)
"""
import datetime as dt
import os
import shutil
import sqlite3
import time
from pathlib import Path

import click
from flask import Flask, redirect, render_template, request, send_from_directory, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

from . import catalog, chain, fx, money, orders, settings
from .config import get_config
from .db import close_db, migrate, now
from .security import check_csrf, csrf_token, current_user, known_hosts, security_headers


def create_app(env=None, overrides=None):
    app = Flask(__name__, instance_relative_config=False)
    cfg = get_config(env)
    app.config.from_object(cfg)
    if overrides:
        app.config.update(overrides)
    cfg.finalize(app)
    if not app.config.get("SECRET_KEY"):
        raise RuntimeError("STORE_SECRET_KEY must be set for staging/production.")
    if os.environ.get("STORE_BEHIND_PROXY", "1") == "1":
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    migrate(app.config["DATABASE"])
    app.teardown_appcontext(close_db)

    @app.before_request
    def _csrf():
        if request.path.startswith("/dogeworld/internal/"):   # live server -> store, HMAC-signed instead (views/dogeworld.py)
            return
        if request.path.startswith(("/network/api/", "/network/internal/")):   # node agents and the hub: no browser session
            return
        check_csrf()

    app.after_request(security_headers)

    @app.after_request
    def _remember_share_link(resp):
        """?ref=CODE on any page: remember who shared it for 30 days (ÐTag share credit)."""
        code = request.args.get("ref") if request.method == "GET" else None
        if code and len(code) <= 20 and code.replace("-", "").replace("_", "").isalnum():
            from . import splits
            if splits.user_for_code(code):
                resp.set_cookie(splits.REF_COOKIE, code, max_age=splits.REF_DAYS * 86400, httponly=True, samesite="Lax",
                                secure=app.config["SESSION_COOKIE_SECURE"])
        return resp

    _register_filters(app)
    _register_context(app)
    _register_errors(app)
    _register_cli(app)

    from .views import account, act, admin, ads as ads_views, api, dogeai as dogeai_views, dogeworld as dogeworld_views, sell, shop, checkout, tips as tips_views, wallet as wallet_views, social as social_views, market as market_views, network as network_views, cloud as cloud_views, studio as studio_views
    app.register_blueprint(shop.bp)
    app.register_blueprint(checkout.bp)
    app.register_blueprint(account.bp)
    app.register_blueprint(admin.bp)
    app.register_blueprint(api.bp)
    app.register_blueprint(tips_views.bp)
    app.register_blueprint(act.bp)
    app.register_blueprint(sell.bp)
    app.register_blueprint(ads_views.bp)
    app.register_blueprint(dogeworld_views.bp)
    app.register_blueprint(dogeai_views.bp)
    app.register_blueprint(wallet_views.bp)
    app.register_blueprint(social_views.bp)
    app.register_blueprint(market_views.bp)
    app.register_blueprint(market_views.drops_bp)
    app.register_blueprint(network_views.bp)
    app.register_blueprint(cloud_views.bp)
    app.register_blueprint(studio_views.bp)

    @app.get("/media/<path:name>")
    def media(name):
        resp = send_from_directory(app.config["UPLOAD_DIR"], name, max_age=86400 * 30)
        resp.headers["Content-Security-Policy"] = "default-src 'none'; img-src 'self'"
        return resp

    # Versioned static: /static/v/<hash>/dogeworld/main.js. The hash changes whenever a DogeWorld file
    # changes, so phones that cached the old scripts (static is cached for days) load the new ones, and
    # the modules' relative imports (./avatar.js ...) pick up the same version automatically.
    # nginx serves this path straight from disk too (deploy/gce/nginx_add_dogeworld.py).
    app.config["ASSET_VERSION"] = _asset_version(os.path.join(app.static_folder, "dogeworld"), os.path.join(app.static_folder, "wallet"),
                                                  extra=[os.path.join(app.static_folder, "js", "storewallet.js")])

    @app.before_request
    def _known_host():
        # Answer only under our own names. Otherwise a copy of this site on another address could pass our pages (and the
        # messages wallets sign) through as its own.
        known = known_hosts(app.config)
        if known and request.path != "/healthz" and request.host.split(":")[0].lower() not in known:
            if request.method in ("GET", "HEAD"):
                return redirect(app.config["PUBLIC_BASE_URL"].rstrip("/") + "/", 302)
            return {"ok": False, "error": "Open " + app.config["PUBLIC_BASE_URL"]}, 421

    @app.before_request
    def _wallet_host_only():
        # The wallet's own host serves the wallet and nothing else.
        h = (app.config.get("WALLET_HOST") or "").strip().lower()
        if h and request.host.split(":")[0].lower() == h and not request.path.startswith(("/wallet", "/static/", "/healthz")):
            return redirect("/wallet/")
        h = (app.config.get("SOCIAL_HOST") or "").strip().lower()
        if h and request.host.split(":")[0].lower() == h and not request.path.startswith(("/social/", "/static/", "/healthz")):
            return redirect("/social/")
    app.jinja_env.globals["asset"] = lambda f: f"/static/v/{app.config['ASSET_VERSION']}/{f}"

    @app.get("/static/v/<ver>/<path:filename>")
    def static_versioned(ver, filename):
        return send_from_directory(app.static_folder, filename, max_age=86400 * 365)

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "service": "dogecoin.store", "env": app.config["ENV"], "time": now()}

    return app


def _asset_version(*folders, extra=()):
    import hashlib
    h = hashlib.sha1()
    for root, _dirs, files in sorted(w for folder in folders for w in os.walk(folder)):
        for name in sorted(files):
            if name.endswith((".js", ".css", ".json")):
                with open(os.path.join(root, name), "rb") as f:
                    h.update(name.encode()); h.update(f.read())
    for path in extra:                                   # the shop's half of the wallet popup must never be older than the wallet's half
        with open(path, "rb") as f:
            h.update(f.read())
    return h.hexdigest()[:10]


def _register_filters(app):
    app.jinja_env.filters["doge"] = lambda k, places=None: money.doge_str(k or 0, places)
    app.jinja_env.filters["doge_exact"] = lambda k: money.doge_exact(k or 0)
    app.jinja_env.filters["fiat"] = lambda c, cur="CAD": money.fiat_str(c or 0, cur)
    app.jinja_env.filters["status_label"] = lambda s: orders.LABELS.get(s, s)
    app.jinja_env.filters["when"] = lambda t: dt.datetime.fromtimestamp(int(t or 0), dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    def img(path):
        if not path:
            return url_for("static", filename="img/placeholder.svg")
        kind, _, rest = path.partition(":")
        return url_for("static", filename=rest) if kind == "static" else url_for("media", name=rest)
    app.jinja_env.filters["img"] = img

    def price(p, variant=None):
        """Display a product price in its own currency, plus approx. secondary currency."""
        minor = variant["price_minor_override"] if variant and variant["price_minor_override"] is not None else p["price_minor"]
        cur = p["price_currency"]
        if cur == "DOGE":
            main = "Ð " + money.doge_str(minor)
            disp = settings.get("display_currency")
            r = fx.latest(disp) if disp else None
            approx = f"≈ {money.fiat_str(money.koinu_to_fiat_cents(minor, r['rate_micro']), disp)}" if (r and minor) else ""
            return main, approx
        main = money.fiat_str(minor, cur)
        r = fx.latest(cur)
        approx = f"≈ Ð {money.doge_str(money.fiat_to_koinu(minor, r['rate_micro']), 2)}" if r else ""
        return main, approx
    app.jinja_env.globals["price"] = price


def _register_context(app):
    def _network_open():
        try:
            return bool(settings.get("network_enabled")) and bool(app.config.get("NETWORK_HUB_SECRET"))
        except Exception:
            return False

    def _dsw_origin():
        # Where the Dogecoin.Store Wallet lives, when it's open to this visitor (everyone, or admins while testing).
        me = current_user()
        if not (settings.get("wallet_enabled") or (me and me["role"] == "admin")):
            return None
        h = (app.config.get("WALLET_HOST") or "").strip()
        if not h and app.config["ENV"] == "production":
            return None                                   # the wallet never shares an address with the shop: see views/wallet.py
        return f"https://{h}" if h else request.host_url.rstrip("/")

    @app.context_processor
    def ctx():
        from .views.social import origin as social_origin
        cart = session.get("cart") or []
        return {
            "csrf_token": csrf_token,
            "me": current_user(),
            "dsw_origin": _dsw_origin(),
            "network_open": _network_open(),
            "social_open": bool(social_origin()),
            "market_open": _dsw_origin() is not None and (settings.get("market_enabled") or (current_user() and current_user()["role"] == "admin")),
            "cart_count": sum(int(i.get("quantity", 0)) for i in cart),
            "S": settings.all_settings(),
            "nav_categories": catalog.categories(),
            "env": app.config["ENV"],
            "ad_for": _ad_for,
            "ad_open": _ad_open,
            "ad_slot_ratio": _ad_ratio,
            "pending_approvals": _pending_approvals(),
        }

    def _ad_for(key):
        from . import ads
        return ads.live(key)

    def _ad_open(key):
        from . import ads
        sl = ads.slot(key)
        return bool(sl and sl["is_active"] and ads.address())

    def _ad_ratio(key):
        from . import ads
        sl = ads.slot(key)
        return f'{sl["width"]}/{sl["height"]}' if sl else "4/1"

    def _pending_approvals():
        u = current_user()
        if not u or u["role"] != "admin":
            return 0
        from .db import query as q
        return q("SELECT (SELECT COUNT(*) FROM sellers WHERE status='pending' AND applied_at IS NOT NULL)"
                 " + (SELECT COUNT(*) FROM products WHERE review_requested_at IS NOT NULL AND status!='active')"
                 " + (SELECT COUNT(*) FROM ads WHERE status='in_review')"
                 " + (SELECT COUNT(*) FROM ads WHERE pending_image_path IS NOT NULL AND status IN ('approved','in_review')) AS n",
                 one=True)["n"]


def _register_errors(app):
    for code, title in ((400, "That request didn't work"), (403, "You don't have access to this page"),
                        (404, "We couldn't find that page"), (413, "That file is too large"),
                        (429, "Slow down a little"), (500, "Something went wrong on our side")):
        def handler(e, code=code, title=title):
            desc = getattr(e, "description", "") if code != 500 else "The team has been notified in the server log. Try again in a moment."
            if code == 404:
                desc = "The link may be old, or the item is no longer available."
            return render_template("error.html", code=code, title=title, description=desc), code
        app.register_error_handler(code, handler)


def _register_cli(app):
    @app.cli.command("init-db")
    def init_db():
        """Apply migrations (safe to re-run)."""
        click.echo(f"Database: {app.config['DATABASE']} — migrations applied: {migrate(app.config['DATABASE']) or 'none'}")

    @app.cli.command("create-admin")
    @click.argument("email")
    def create_admin(email):
        """Create or promote an admin. Prompts for a password (never pass it as an argument)."""
        from .db import execute, query
        from .security import hash_password, password_problem
        pw = click.prompt("Password", hide_input=True, confirmation_prompt=True)
        if (p := password_problem(pw)):
            raise click.ClickException(p)
        row = query("SELECT id FROM users WHERE email=?", (email,), one=True)
        if row:
            execute("UPDATE users SET role='admin', password_hash=? WHERE id=?", (hash_password(pw), row["id"]))
        else:
            execute("INSERT INTO users(email, password_hash, role, created_at) VALUES (?,?, 'admin', ?)",
                    (email.lower(), hash_password(pw), now()))
        click.echo(f"Admin ready: {email}")

    @app.cli.command("grant-admin")
    @click.argument("who")
    @click.option("--role", type=click.Choice(["admin", "staff", "merchant", "customer"]), default="admin")
    def grant_admin(who, role):
        """Give a wallet address (D...) or an existing email account a role. No password or email needed for wallets."""
        from .db import execute, query
        from .doge import is_p2pkh
        who = who.strip()
        if is_p2pkh(who):
            row = query("SELECT id FROM users WHERE wallet_address=?", (who,), one=True)
            if row:
                execute("UPDATE users SET role=?, is_active=1 WHERE id=?", (role, row["id"]))
            else:
                execute("INSERT INTO users(wallet_address, role, created_at) VALUES (?,?,?)", (who, role, now()))
        else:
            row = query("SELECT id FROM users WHERE email=?", (who.lower(),), one=True)
            if not row:
                raise click.ClickException("No account with that email. Use a Dogecoin address (starts with D) or create-admin.")
            execute("UPDATE users SET role=? WHERE id=?", (role, row["id"]))
        click.echo(f"{who} is now {role}. Sign in with the wallet at /account/login.")

    @app.cli.command("dogeworld-grant")
    @click.argument("address")
    @click.argument("item_key")
    @click.option("--revoke", is_flag=True, help="Take the item back instead.")
    def dogeworld_grant(address, item_key, revoke):
        """Give (or take back) a DogeWorld item for a wallet's account. Recorded in the audit log."""
        from . import dogeworld
        from .db import execute, query, transaction, get_db
        from .security import audit
        u = query("SELECT * FROM users WHERE wallet_address=?", (address.strip(),), one=True)
        if not u:
            raise click.ClickException("No account with that wallet. The player signs in once at /account/login first.")
        con = get_db()
        with transaction(con):
            if revoke:
                con.execute("UPDATE dogeworld_inventory SET revoked_at=? WHERE user_id=? AND item_key=? AND revoked_at IS NULL",
                            (now(), u["id"], item_key))
            else:
                try:
                    dogeworld.grant(con, u["id"], item_key, "grant")
                except dogeworld.DogeWorldError as e:
                    raise click.ClickException(str(e))
        audit("dogeworld.revoke" if revoke else "dogeworld.grant", "user", u["id"], item=item_key, via="cli")
        click.echo(f"{'Revoked' if revoke else 'Granted'} {item_key} {'from' if revoke else 'to'} {address}")

    @app.cli.command("seed-dev")
    def seed_dev():
        """Load development sample data (refuses to run in production)."""
        if app.config["ENV"] == "production":
            raise click.ClickException("seed-dev never runs in production.")
        from .seed import seed
        click.echo(seed())

    @app.cli.command("check-payments")
    def check_payments():
        """Reconcile open payment requests with the blockchain. Run every minute from a timer."""
        from .payments import reconcile_open
        done, failed = reconcile_open()
        from . import ads, tips
        try:
            new_tips = tips.sync(min_interval=tips.SYNC_EVERY_IDLE)
        except chain.ChainError:
            new_tips, failed = 0, failed + 1
        try:
            ads_paid = ads.sync()
        except chain.ChainError:
            ads_paid, failed = 0, failed + 1
        click.echo(f"checked={done} chain_errors={failed} new_tips={new_tips} ads_paid={ads_paid}")

    @app.cli.command("fetch-rates")
    def fetch_rates():
        """Fetch DOGE/CAD and DOGE/USD from CoinGecko (only if you've chosen that source)."""
        click.echo(fx.fetch_coingecko())

    @app.cli.command("backup")
    @click.option("--dest", default=None, help="Backup directory (default: DATA_DIR/backups)")
    def backup(dest):
        """Consistent online SQLite backup + uploads copy. Keep the newest 30."""
        data = Path(app.config["DATA_DIR"])
        dest = Path(dest or data / "backups")
        dest.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = dest / f"store-{stamp}.sqlite"
        src = sqlite3.connect(app.config["DATABASE"])
        dst = sqlite3.connect(target)
        with dst:
            src.backup(dst)
        src.close(); dst.close()
        up = dest / f"uploads-{stamp}"
        shutil.copytree(app.config["UPLOAD_DIR"], up)
        for old in sorted(dest.glob("store-*.sqlite"))[:-30]:
            old.unlink()
        for old in sorted(dest.glob("uploads-*"))[:-30]:
            shutil.rmtree(old)
        click.echo(f"Backup written: {target} and {up}")
