"""Ðnode services: a business's own page (keys, jobs, invoices) and the admin's (runners, models, money, disputes)."""
import json

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .. import aimodels, cloud, compute, network, settings
from ..db import query, transaction
from ..money import parse_doge
from ..security import audit, current_user, login_required, role_required

bp = Blueprint("cloud", __name__)
ERRORS = (cloud.CloudError, compute.JobError, aimodels.ModelError, network.NetworkError, ValueError, KeyError)


@bp.route("/infrastructure", methods=["GET", "POST"])
@login_required
def home():
    if not network.enabled():
        abort(404)
    me, f = current_user(), request.form
    t, key = cloud.tenant_for(me), None
    if request.method == "POST":
        try:
            act = f.get("action")
            if act == "open":
                cloud.open_account(me, f.get("name"))
                flash("Thanks. We'll review your account before it can send work.", "ok")
            elif not t:
                abort(400)
            elif act == "key":
                key = cloud.new_key(t, f.get("label"), f.getlist("scopes"))      # shown on this page once
                audit("dnode.key_created", "dnode_tenant", t["public_id"])
            elif act == "revoke":
                cloud.revoke_key(t, int(f["key"]))
                audit("dnode.key_revoked", "dnode_tenant", t["public_id"])
            elif act == "invoice":
                cloud.make_invoice(t)
            elif act == "dispute":
                cloud.dispute(t, f.get("job"), f.get("reason"))
                flash("Sent. The people who did the work aren't paid until we've looked into it.", "ok")
        except ERRORS as e:
            flash(str(e), "err")
        if not key:
            return redirect(url_for("cloud.home"))
    if not t:
        return render_template("cloud/home.html", t=None)
    return render_template("cloud/home.html", t=t, key=key, scopes=cloud.SCOPES, sums=cloud.summary(t),
                           keys=query("SELECT * FROM dnode_service_keys WHERE tenant_id=? ORDER BY id DESC", (t["id"],)),
                           jobs=query("SELECT j.*, r.name runner, d.status dispute FROM dnode_jobs j JOIN dnode_runners r ON r.id=j.runner_id LEFT JOIN dnode_disputes d ON d.job_id=j.id "
                                      "WHERE j.tenant_id=? ORDER BY j.id DESC LIMIT 30", (t["id"],)),
                           invoices=query("SELECT * FROM dnode_invoices WHERE tenant_id=? ORDER BY id DESC LIMIT 24", (t["id"],)))


@bp.route("/admin/dnode-services", methods=["GET", "POST"])
@role_required("admin")
def admin_home():
    f = request.form
    if request.method == "POST":
        act, n = f.get("action", ""), f.get("id", "")
        try:
            if act == "tenant":
                if f.get("status") not in ("active", "suspended"):
                    abort(400)
                with transaction() as con:
                    con.execute("UPDATE dnode_tenants SET status=?, daily_jobs=?, credit_koinu=? WHERE id=?",
                                (f["status"], max(0, int(f["daily"])), parse_doge(f["credit"]), int(n)))
            elif act == "runner":
                compute.add_runner(f["name"], f["kind"], f["image"].strip(), json.loads(f.get("command") or "[]"), int(f["cpu"]), int(f["ram"]), int(f["seconds"]),
                                   parse_doge(f["price"]), parse_doge(f["pay"]), int(f["agree"]), int(f.get("gpu") or 0), int(f["model"]) if f.get("model") else None)
            elif act == "runner_off":
                with transaction() as con:
                    con.execute("UPDATE dnode_runners SET active=1-active WHERE id=?", (int(n),))
            elif act == "test":
                compute.add_test(int(n), f["input"].encode(), f["expected"].encode())
            elif act == "model":
                aimodels.register(f["name"], f["version"], f["sha256"], f["family"], f["source"], f["license"], evaluation=json.loads(f.get("evaluation") or "{}"))
            elif act == "approve_model":
                aimodels.approve(int(n), current_user()["id"])
            elif act == "retire_model":
                aimodels.retire(int(n))
            elif act == "settle":
                cloud.settle(f["owner"])
            elif act == "paid":
                cloud.confirm_settlement(int(n), f.get("txid"))
            elif act == "dispute":
                cloud.resolve(int(n), f.get("refund") == "1", f.get("answer"))
            else:
                abort(400)
            audit("dnode." + act, "dnode", n or f.get("name", ""))
            flash("Done.", "ok")
        except ERRORS as e:
            flash(str(e) or "Check the form.", "err")
        return redirect(url_for("cloud.admin_home"))
    return render_template("admin/dnode_services.html", open=compute.enabled(), billing=settings.get("dnode_billing_address"), books=cloud.books(), kinds=compute.KINDS, families=aimodels.FAMILIES,
                           tenants=query("SELECT t.*, u.email, u.wallet_address FROM dnode_tenants t JOIN users u ON u.id=t.user_id ORDER BY t.status='pending' DESC, t.id DESC"),
                           runners=query("SELECT r.*, (SELECT COUNT(*) FROM dnode_jobs j WHERE j.runner_id=r.id AND j.status='test') tests, "
                                         "(SELECT COUNT(*) FROM dnode_jobs j WHERE j.runner_id=r.id AND j.status='done') done FROM dnode_runners r ORDER BY active DESC, id DESC"),
                           models=query("SELECT * FROM dnode_models ORDER BY id DESC LIMIT 100"), owed=cloud.owed_to_owners(),
                           settlements=query("SELECT * FROM dnode_settlements ORDER BY status='open' DESC, id DESC LIMIT 50"),
                           disputes=query("SELECT d.*, j.public_id, j.price_koinu FROM dnode_disputes d JOIN dnode_jobs j ON j.id=d.job_id ORDER BY d.status='open' DESC, d.id DESC LIMIT 50"))
