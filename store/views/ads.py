"""Advertise on Dogecoin.Store: book a space, sign in OG Wallet, pay in Dogecoin, update your image."""
import re

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for

from .. import actions, ads, chain, money
from ..db import execute, now, query
from ..doge import payment_uri
from ..images import UploadError, save_image
from ..security import current_user, login_required, rate_limit

bp = Blueprint("ads", __name__, url_prefix="/advertise")
LINK = re.compile(r"^https://[^\s<>\"']{4,300}$")
OG_WALLET_SEND = "https://bossbuilders.ca/wallet/hub#wallet-send"


def _creative_from_form(require_image=True):
    f = request.form
    title = (f.get("title") or "").strip()[:60]
    link = (f.get("link") or "").strip()[:300]
    alt = (f.get("alt") or "").strip()[:140]
    errors = []
    if len(title) < 2:
        errors.append("Give the ad a short title (it's shown to screen readers and in the admin).")
    if not LINK.match(link):
        errors.append("The link must be a full https:// address.")
    image = None
    if request.files.get("image") and request.files["image"].filename:
        rate_limit("upload")
        try:
            image = save_image(request.files["image"])
        except UploadError as e:
            errors.append(str(e))
    elif require_image:
        errors.append("Upload your ad image.")
    return title, link, alt or title, image, errors


@bp.get("/")
def index():
    sl = ads.slots()
    return render_template("ads/index.html", slots=sl, open=bool(ads.address()),
                           starts={s["id"]: ads.next_start(s["id"]) for s in sl}, now=now())


@bp.post("/")
@login_required
def book():
    me = current_user()
    if not ads.address():
        abort(404)
    sl = ads.slot(int(request.form.get("slot_id") or 0))
    if not sl or not sl["is_active"]:
        abort(400)
    try:
        weeks = int(request.form.get("weeks") or 1)
    except ValueError:
        weeks = 0
    title, link, alt, image, errors = _creative_from_form()
    if not 1 <= weeks <= 12:
        errors.append("Book between 1 and 12 weeks.")
    if not me["wallet_address"]:
        errors.append("Link your OG Wallet first. Bookings are signed with it.")
    if errors:
        for e in errors:
            flash(e, "err")
        return redirect(url_for("ads.index") + f"#slot-{sl['id']}")
    total = sl["price_koinu_week"] * weeks
    try:
        token = actions.start("ad.book", me, {
            "space": sl["name"], "slot_id": sl["id"], "weeks": weeks,
            "price": f"Ð{money.doge_str(total)} ({weeks} × Ð{money.doge_str(sl['price_koinu_week'])})",
            "title": title, "link": link, "image": image, "alt": alt},
            title=f"Book an ad: {sl['name']}", summary=f"{weeks} week(s) of '{sl['name']}' on Dogecoin.Store for Ð{money.doge_str(total)}.")
    except actions.ActionError as e:
        flash(str(e), "err")
        return redirect(url_for("ads.index"))
    return redirect(url_for("act.show", token=token))


@actions.handler("ad.book")
def _book(payload, user, a):
    try:
        ad = ads.book(user, payload["slot_id"], payload["weeks"], payload["title"], payload["link"], payload["image"], payload["alt"])
    except ads.AdError as e:
        raise actions.ActionError(str(e))
    return url_for("ads.show", ad_id=ad["id"])


def _mine(ad_id):
    me = current_user()
    ad = query("SELECT a.*, sl.name AS slot_name, sl.width, sl.height FROM ads a JOIN ad_slots sl ON sl.id=a.slot_id "
               "WHERE a.id=?", (ad_id,), one=True)
    if not ad or (ad["user_id"] != me["id"] and me["role"] != "admin"):
        abort(404)
    return ad


@bp.get("/<int:ad_id>")
@login_required
def show(ad_id):
    ad = _mine(ad_id)
    uri = payment_uri(ad["pay_address"], ad["pay_amount_koinu"], label="Dogecoin.Store ad") if ad["pay_amount_koinu"] else None
    return render_template("ads/show.html", ad=ad, uri=uri, og_send=OG_WALLET_SEND, now=now(),
                           amount=money.doge_exact(ad["pay_amount_koinu"]).rstrip("0").rstrip(".") if ad["pay_amount_koinu"] else None)


@bp.post("/<int:ad_id>/check")
@login_required
def check(ad_id):
    rate_limit("payment_check", "ad")
    ad = _mine(ad_id)
    if ad["status"] == "awaiting_payment":
        try:
            ads.sync()
        except chain.ChainError:
            return jsonify(state="waiting", note="Can't reach the blockchain right now. Still watching.")
        ad = _mine(ad_id)
    return jsonify(state=ad["status"])


@bp.get("/mine")
@login_required
def mine():
    rows = query("SELECT a.*, sl.name AS slot_name FROM ads a JOIN ad_slots sl ON sl.id=a.slot_id WHERE a.user_id=? "
                 "ORDER BY a.created_at DESC", (current_user()["id"],))
    return render_template("ads/mine.html", rows=rows, now=now())


@bp.post("/<int:ad_id>/creative")
@login_required
def creative(ad_id):
    ad = _mine(ad_id)
    if ad["status"] not in ("approved", "in_review") or ad["ends_at"] < now():
        abort(400)
    title, link, alt, image, errors = _creative_from_form()
    if errors:
        for e in errors:
            flash(e, "err")
        return redirect(url_for("ads.show", ad_id=ad_id))
    try:
        token = actions.start("ad.creative", current_user(), {
            "ad": ad["id"], "space": ad["slot_name"], "title": title, "link": link, "image": image, "alt": alt},
            title=f"Update ad image: {ad['title']}", summary="Send a new image and link for review. The current one stays up meanwhile.")
    except actions.ActionError as e:
        flash(str(e), "err")
        return redirect(url_for("ads.show", ad_id=ad_id))
    return redirect(url_for("act.show", token=token))


@actions.handler("ad.creative")
def _creative(payload, user, a):
    ad = query("SELECT * FROM ads WHERE id=? AND user_id=?", (payload["ad"], user["id"]), one=True)
    if not ad or ad["status"] not in ("approved", "in_review"):
        raise actions.ActionError("That ad can't be changed any more.")
    execute("UPDATE ads SET pending_image_path=?, pending_link_url=?, pending_alt=?, pending_title=?, updated_at=? WHERE id=?",
            ("upload:" + payload["image"], payload["link"], payload["alt"], payload["title"], now(), ad["id"]))
    flash("New image sent for review. Your current ad stays up until it's approved.", "ok")
    return url_for("ads.show", ad_id=ad["id"])
