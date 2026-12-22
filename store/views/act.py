"""Pages for wallet-signed actions: approve in OG Wallet, then the action runs."""
import json

from flask import Blueprint, abort, redirect, render_template, request

from .. import actions, ogwallet
from ..security import current_user, login_required, rate_limit

bp = Blueprint("act", __name__, url_prefix="/act")


def _page(a, error=None):
    sign_url = ogwallet.approve_url(a["message"], ogwallet.return_page("act.show", token=a["token"]))
    return render_template("act.html", a=a, details=json.loads(a["payload"]), sign_url=sign_url, error=error)


@bp.get("/<token>")
@login_required
def show(token):
    a = actions.get(token, current_user()) or abort(404)
    if a["status"] == "done" and a["result_url"]:
        return redirect(a["result_url"])
    return _page(a)


@bp.post("/<token>/verify")
@login_required
def verify(token):
    rate_limit("login", "act")
    a = actions.get(token, current_user()) or abort(404)
    state, val = actions.approve(a, current_user(), request.form.get("signature"))
    if state == "done":
        return redirect(val)
    return _page(actions.get(token, current_user()), error=val), 400
