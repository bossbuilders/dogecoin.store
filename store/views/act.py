"""Pages for wallet-signed actions: approve in OG Wallet, then the action runs."""
import json

from flask import Blueprint, abort, jsonify, redirect, render_template, request

from .. import actions, ogwallet
from ..security import current_user, login_required, rate_limit

bp = Blueprint("act", __name__, url_prefix="/act")


def _page(a, error=None):
    sign_url = ogwallet.sign_page_url(a["ogw_request_id"], a["address"]) if a["ogw_request_id"] else None
    return render_template("act.html", a=a, details=json.loads(a["payload"]), sign_url=sign_url, error=error)


@bp.get("/<token>")
@login_required
def show(token):
    a = actions.get(token, current_user()) or abort(404)
    if a["status"] == "done" and a["result_url"]:
        return redirect(a["result_url"])
    return _page(a)


@bp.post("/<token>/status")
@login_required
def status(token):
    rate_limit("payment_check", "act")
    a = actions.get(token, current_user()) or abort(404)
    state, val = actions.poll(a, current_user())
    if state == "done":
        return jsonify(state="signed", redirect=val)
    if state in ("error", "failed"):
        return jsonify(state="error", error=val)
    return jsonify(state=state)


@bp.post("/<token>/verify")
@login_required
def verify(token):
    rate_limit("login", "act")
    a = actions.get(token, current_user()) or abort(404)
    state, val = actions.manual(a, current_user(), request.form.get("signature"))
    if state == "done":
        return redirect(val)
    return _page(actions.get(token, current_user()), error=val), 400
