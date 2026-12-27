"""DogeAI CEO console (Admin) and the DogeWorld conversation endpoint."""
from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for

from .. import ai_gateway, dogeai, settings
from ..db import query
from ..security import audit, current_user, rate_limit, role_required

bp = Blueprint("dogeai", __name__)


def _reply(user, message, channel):
    try:
        return jsonify({"ok": True, **dogeai.converse(user, message, channel)})
    except dogeai.DogeAIError as e:
        return jsonify({"ok": False, "code": e.code, "error": str(e)}), (503 if e.code in ("disabled", "guide_off", "budget", "not_configured", "provider", "declined") else 400)


@bp.get("/admin/dogeai")
@role_required("admin")
def console():
    me = current_user()
    history = query("SELECT role, content, channel, created_at FROM dogeai_messages WHERE user_id=? ORDER BY id DESC LIMIT 30", (me["id"],))
    return render_template("admin/dogeai.html",
                           snap=dogeai.tool_business_snapshot(30), approvals=dogeai.tool_pending_approvals(),
                           tasks=query("SELECT * FROM dogeai_tasks WHERE status NOT IN ('rejected','cancelled','done') ORDER BY "
                                       "CASE status WHEN 'proposed' THEN 0 WHEN 'in_progress' THEN 1 ELSE 2 END, id DESC LIMIT 50"),
                           done=query("SELECT * FROM dogeai_tasks WHERE status IN ('done','rejected','cancelled') ORDER BY updated_at DESC LIMIT 15"),
                           memory=query("SELECT * FROM dogeai_memory WHERE archived=0 ORDER BY kind, id"),
                           budget=dogeai.budget_state(), enabled=settings.get("dogeai_enabled"),
                           guide_enabled=settings.get("dogeai_guide_enabled"),
                           connected=ai_gateway.ready(), provider=ai_gateway.PROVIDERS[ai_gateway.provider()].label,
                           fallbacks=[ai_gateway.PROVIDERS[n].label for n in ai_gateway.fallbacks()], spending=dogeai.spending_this_month(), model=dogeai.models("executive"),
                           history=list(reversed(history)))


@bp.post("/admin/dogeai/api/chat")
@role_required("admin")
def chat():
    rate_limit("dogeai_exec")
    return _reply(current_user(), (request.get_json(silent=True) or {}).get("message", ""), "console")


@bp.post("/admin/dogeai/tasks/<int:task_id>")
@role_required("admin")
def task_decide(task_id):
    me = current_user()
    decision = request.form.get("decision", "")
    try:
        to = dogeai.decide_task(task_id, decision, me["id"], request.form.get("result", "").strip())
    except dogeai.DogeAIError as e:
        flash(str(e), "err")
    else:
        audit(f"dogeai.task.{decision}", "dogeai_task", task_id, status=to)
        flash(f"Task {to.replace('_', ' ')}.", "ok")
    return redirect(url_for("dogeai.console") + "#tasks")


@bp.post("/admin/dogeai/tasks")
@role_required("admin")
def task_add():
    title = request.form.get("title", "").strip()
    if not title:
        flash("Give the task a title.", "err")
    else:
        tid = dogeai.add_task(title, request.form.get("plan", "").strip(), request.form.get("area", "business"))
        audit("dogeai.task.add", "dogeai_task", tid)
        flash("Task added as approved.", "ok")
    return redirect(url_for("dogeai.console") + "#tasks")


@bp.post("/admin/dogeai/memory")
@role_required("admin")
def memory_save():
    me = current_user()
    mid = request.form.get("id", type=int)
    try:
        if request.form.get("archive"):
            dogeai.archive_memory(mid)
            audit("dogeai.memory.archive", "dogeai_memory", mid)
        else:
            mid = dogeai.save_memory(request.form.get("kind", "note"), request.form.get("text", ""), me["id"], mid)
            audit("dogeai.memory.save", "dogeai_memory", mid)
    except dogeai.DogeAIError as e:
        flash(str(e), "err")
    return redirect(url_for("dogeai.console") + "#memory")


@bp.post("/admin/dogeai/switch")
@role_required("admin")
def switch():
    key = request.form.get("key")
    if key not in ("dogeai_enabled", "dogeai_guide_enabled"):
        abort(400)
    on = request.form.get("on") == "1"
    settings.set_value(key, "1" if on else "0", current_user()["id"])
    audit("dogeai.switch", "setting", key, on=on)
    flash(("DogeAI" if key == "dogeai_enabled" else "DogeWorld guide") + (" switched on." if on else " switched off."), "ok")
    return redirect(url_for("dogeai.console"))


# ---- DogeWorld: talk to the DogeAI character. Executive for admins, guide for everyone else. ----
@bp.post("/dogeworld/api/dogeai")
def world_chat():
    u = current_user()
    if not u or not u["wallet_address"]:
        return jsonify({"ok": False, "error": "Sign in with your Dogecoin wallet to talk to DogeAI."}), 401
    rate_limit("dogeai_exec" if u["role"] == "admin" else "dogeai_guide")
    return _reply(u, (request.get_json(silent=True) or {}).get("message", ""), "world")
