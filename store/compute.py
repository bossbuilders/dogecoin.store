"""Ðnode jobs (phase 3): work people's computers do in a sandbox, checked before anyone is paid.

Rules
  * A job can only use an approved runner: a fixed container image (named by its digest), command, limits and price.
    Customers send input and get output; they never choose code or an image.
  * A node gets a runner's work only after solving one of that runner's test jobs, whose answer is already known.
    More test jobs are mixed in later, and look the same as real ones. A wrong answer takes the node off that runner.
  * A normal job counts as done when `agree` nodes with different owners return exactly the same bytes. A node saying
    "finished" is worth nothing by itself, and only answers that agree are paid.
  * Work sent as private goes only to nodes the admin trusts, because whoever runs a job can read its input.
"""
import hashlib
import json
import re
import secrets

from . import network, settings
from .db import get_db, now, query, transaction

MAX_IO = 2_000_000
MAX_TRIES = 8
JOB_DAYS, KEEP_DAYS = 1, 7
IMAGE_RE = re.compile(r"^(?:[a-z0-9][a-z0-9._/:-]{0,200}@)?sha256:[0-9a-f]{64}$")
KINDS = ("compute", "ai", "train", "media", "build")


class JobError(Exception):
    pass


def enabled():
    return network.enabled() and settings.get("dnode_compute_enabled")


# ---------- runners ----------
def add_runner(name, kind, image, command, cpu, ram_mb, seconds, price_koinu, pay_koinu, agree=2, gpu=0, model_id=None):
    name = str(name or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,39}", name) or kind not in KINDS:
        raise JobError("Use a short name (letters, digits, dots, dashes) and a listed kind.")
    if not IMAGE_RE.match(str(image or "")):
        raise JobError("Name the image by its digest (…@sha256:…), so it can never change.")
    if not isinstance(command, list) or not all(isinstance(c, str) and len(c) < 500 for c in command) or len(command) > 40:
        raise JobError("The command must be a list of words.")
    if not (1 <= cpu <= 64 and 64 <= ram_mb <= 1_048_576 and 1 <= seconds <= 86400 and 0 <= gpu <= 8 and 1 <= agree <= 5):
        raise JobError("Those limits are out of range.")
    if price_koinu < 0 or pay_koinu < 0 or pay_koinu * agree > price_koinu:
        raise JobError("The price must cover paying every node that has to agree.")
    if kind in ("ai", "train"):
        m = query("SELECT * FROM dnode_models WHERE id=?", (model_id,), one=True)
        if kind == "ai" and (not m or m["status"] != "approved"):
            raise JobError("An AI runner needs an approved model.")
    try:
        with transaction() as con:
            return con.execute("INSERT INTO dnode_runners(name, kind, image, command, cpu, ram_mb, gpu, seconds, agree, price_koinu, pay_koinu, model_id, created_at) "
                               "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (name, kind, image, json.dumps(command), cpu, ram_mb, gpu, seconds, agree, price_koinu, pay_koinu, model_id, now())).lastrowid
    except Exception as e:
        if "UNIQUE" in str(e):
            raise JobError("That name is taken. Runners don't change: add a new one with a new name.")
        raise


def runner(name):
    r = query("SELECT * FROM dnode_runners WHERE name=? AND active=1", (str(name or ""),), one=True)
    if r and r["model_id"]:
        m = query("SELECT status FROM dnode_models WHERE id=?", (r["model_id"],), one=True)
        if r["kind"] == "ai" and (not m or m["status"] != "approved"):
            return None                                   # its model was withdrawn
    return r


def add_test(runner_id, data, expected):
    """A job whose answer we already know."""
    if len(data) > MAX_IO:
        raise JobError("That input is too big.")
    with transaction() as con:
        con.execute("INSERT INTO dnode_jobs(public_id, runner_id, input, input_sha256, expected_sha256, status, created_at, expires_at) VALUES (?,?,?,?,?,'test',?,?)",
                    ("t" + secrets.token_hex(8), runner_id, data, hashlib.sha256(data).hexdigest(), hashlib.sha256(expected).hexdigest(), now(), 2 ** 40))


# ---------- customers ----------
def submit(tenant, runner_name, data, private=False, request_key=None):
    """Queue a job for a business account. The same request_key returns the same job, so a retry never pays twice."""
    from . import cloud
    if not enabled():
        raise JobError("Compute isn't open yet.")
    r = runner(runner_name)
    if not r or r["kind"] == "train":
        raise JobError("Unknown runner.")
    return _submit(tenant, r, data, private, request_key, cloud)


def _submit(tenant, r, data, private, request_key, cloud):
    if not 0 < len(data) <= MAX_IO:
        raise JobError(f"The input must be 1 byte to {MAX_IO // 1_000_000} MB.")
    if request_key is not None and not re.fullmatch(r"[\w.:-]{1,80}", str(request_key)):
        raise JobError("Bad request_key.")
    sha = hashlib.sha256(data).hexdigest()
    with transaction() as con:
        if request_key:
            old = con.execute("SELECT * FROM dnode_jobs WHERE tenant_id=? AND request_key=?", (tenant["id"], request_key)).fetchone()
            if old:
                if old["input_sha256"] != sha or old["runner_id"] != r["id"]:
                    raise JobError("That request_key was used for a different job.")
                return old["public_id"]
        cloud.check_limits(con, tenant, r["price_koinu"])
        pid = "j" + secrets.token_hex(10)
        con.execute("INSERT INTO dnode_jobs(public_id, tenant_id, runner_id, request_key, private, input, input_sha256, price_koinu, created_at, expires_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (pid, tenant["id"], r["id"], request_key, int(bool(private)), data, sha, r["price_koinu"], now(), now() + JOB_DAYS * 86400))
    return pid


def job(tenant, public_id):
    """A customer's own job, or None. Another account's job looks exactly like one that doesn't exist."""
    return query("SELECT j.*, r.name AS runner FROM dnode_jobs j JOIN dnode_runners r ON r.id=j.runner_id WHERE j.public_id=? AND j.tenant_id=?",
                 (str(public_id), tenant["id"]), one=True)


def public_job(j):
    return {"id": j["public_id"], "runner": j["runner"], "status": j["status"], "detail": j["detail"], "private": bool(j["private"]),
            "price_koinu": str(j["price_koinu"]) if j["status"] == "done" else "0", "created_at": j["created_at"], "finished_at": j["finished_at"],
            "output_sha256": j["output_sha256"], "has_output": j["output"] is not None}


def cancel(tenant, public_id):
    with transaction() as con:
        n = con.execute("UPDATE dnode_jobs SET status='cancelled', finished_at=? WHERE public_id=? AND tenant_id=? AND status IN ('queued','running')",
                        (now(), str(public_id), tenant["id"])).rowcount
    return n == 1


# ---------- nodes ----------
def _sweep(con):
    """Leases that ran out go back in the queue; jobs nobody could finish are failed (and never charged)."""
    t = now()
    con.execute("UPDATE dnode_job_attempts SET status='expired', finished_at=? WHERE status='leased' AND expires_at<?", (t, t))
    con.execute("UPDATE dnode_jobs SET status='failed', finished_at=?, detail='No computer finished it in time.' WHERE status IN ('queued','running') AND expires_at<?", (t, t))


def _standing(con, node_id, runner_id):
    """'new' (must solve a test first), 'ok', or 'out' (gave a wrong answer to a test or was outvoted twice)."""
    rows = con.execute("SELECT a.status, j.expected_sha256 IS NOT NULL AS test FROM dnode_job_attempts a JOIN dnode_jobs j ON j.id=a.job_id "
                       "WHERE a.node_id=? AND j.runner_id=? AND a.status IN ('ok','wrong')", (node_id, runner_id)).fetchall()
    if any(r["test"] and r["status"] == "wrong" for r in rows) or sum(r["status"] == "wrong" for r in rows) >= 2:
        return "out"
    return "ok" if any(r["test"] and r["status"] == "ok" for r in rows) else "new"


def lease(node):
    """Give this node the next job it's allowed to do, or None. Atomic: two nodes can't take the same place."""
    if not enabled() or network.paused(node) or not network.reliable(node):
        return None
    offer = network.offer(node["id"])
    kinds = offer.get("kinds") or []
    if not kinds or not offer.get("cpu"):
        return None
    with transaction() as con:
        _sweep(con)
        if con.execute("SELECT 1 FROM dnode_job_attempts WHERE node_id=? AND status='leased'", (node["id"],)).fetchone():
            return None                                    # one at a time
        runners = [r for r in con.execute("SELECT r.*, m.status AS mstatus FROM dnode_runners r LEFT JOIN dnode_models m ON m.id=r.model_id WHERE r.active=1")
                   if (r["name"] in kinds or "all" in kinds) and r["cpu"] <= offer["cpu"] and r["ram_mb"] <= offer.get("ram_mb", 0) and r["gpu"] <= offer.get("gpu", 0)
                   and not (r["kind"] == "ai" and r["mstatus"] != "approved")]
        secrets.SystemRandom().shuffle(runners)
        for r in runners:
            st = _standing(con, node["id"], r["id"])
            if st == "out":
                continue
            j = None
            if st == "new" or secrets.randbelow(10) == 0:
                j = con.execute("SELECT * FROM dnode_jobs WHERE runner_id=? AND status='test' ORDER BY "
                                "(SELECT COUNT(*) FROM dnode_job_attempts a WHERE a.job_id=dnode_jobs.id AND a.node_id=?), RANDOM() LIMIT 1", (r["id"], node["id"])).fetchone()
            if not j and st == "ok":
                # not one this owner already worked on, and not more helpers than it still needs
                j = con.execute("""
                    SELECT j.* FROM dnode_jobs j WHERE j.runner_id=? AND j.status IN ('queued','running') AND (j.private=0 OR ?)
                      AND NOT EXISTS (SELECT 1 FROM dnode_job_attempts a WHERE a.job_id=j.id AND a.owner_address=? AND a.status!='stopped')
                      AND (SELECT COUNT(*) FROM dnode_job_attempts a WHERE a.job_id=j.id AND a.status='leased') < ?
                    ORDER BY j.created_at LIMIT 1""", (r["id"], node["trusted"], node["owner_address"], 1 if node["trusted"] else r["agree"])).fetchone()
            if not j:
                continue
            token = secrets.token_urlsafe(32)
            con.execute("INSERT INTO dnode_job_attempts(job_id, node_id, owner_address, lease_hash, leased_at, expires_at) VALUES (?,?,?,?,?,?)",
                        (j["id"], node["id"], node["owner_address"], hashlib.sha256(token.encode()).hexdigest(), now(), now() + r["seconds"] + 120))
            if j["status"] == "queued":
                con.execute("UPDATE dnode_jobs SET status='running' WHERE id=?", (j["id"],))
            return {"lease": token, "runner": {"name": r["name"], "image": r["image"], "command": json.loads(r["command"]), "cpu": r["cpu"],
                                               "ram_mb": r["ram_mb"], "gpu": r["gpu"], "seconds": r["seconds"]},
                    "input": bytes(j["input"]), "input_sha256": j["input_sha256"]}
    return None


def _attempt(con, node, token):
    return con.execute("SELECT * FROM dnode_job_attempts WHERE lease_hash=? AND node_id=? AND status='leased'",
                       (hashlib.sha256(str(token or "").encode()).hexdigest(), node["id"])).fetchone()


def progress(node, token, pct):
    """The node says it's still working. Returns False when it should stop (cancelled, or its time is up)."""
    with transaction() as con:
        _sweep(con)
        a = _attempt(con, node, token)
        if not a:
            return False
        p = pct if isinstance(pct, int) and not isinstance(pct, bool) else 0
        con.execute("UPDATE dnode_job_attempts SET progress=? WHERE id=?", (min(max(p, 0), 100), a["id"]))
        return con.execute("SELECT status FROM dnode_jobs WHERE id=?", (a["job_id"],)).fetchone()["status"] in ("queued", "running", "test")


def finish(node, token, status, output=b"", seconds=None, detail=""):
    """A node returns its lease: 'done' with output, 'failed' (the program failed), or 'stopped' (its owner paused it)."""
    if status not in ("done", "failed", "stopped") or len(output) > MAX_IO:
        raise JobError("Bad result.")
    with transaction() as con:
        _sweep(con)
        a = _attempt(con, node, token)
        if not a:
            raise JobError("That lease has ended.")
        t, sha = now(), hashlib.sha256(output).hexdigest()
        j = con.execute("SELECT * FROM dnode_jobs WHERE id=?", (a["job_id"],)).fetchone()
        r = con.execute("SELECT * FROM dnode_runners WHERE id=?", (j["runner_id"],)).fetchone()
        secs = min(max(seconds, 0), t - a["leased_at"] + 1) if isinstance(seconds, int) and not isinstance(seconds, bool) else None

        def close(st, keep=False):
            con.execute("UPDATE dnode_job_attempts SET status=?, output=?, output_sha256=?, seconds=?, detail=?, finished_at=? WHERE id=?",
                        (st, output if keep else None, sha if status == "done" else None, secs, str(detail)[:200], t, a["id"]))
        if j["status"] == "test":
            close("stopped" if status == "stopped" else "ok" if status == "done" and sha == j["expected_sha256"] else "wrong")
        elif status != "done":
            close(status)
        else:
            close("answered", keep=True)
        if j["status"] in ("queued", "running"):
            _judge(con, j, r)
    return True


def _judge(con, j, r):
    """Is there an answer we can stand behind yet?"""
    t = now()
    rows = con.execute("SELECT a.*, n.trusted FROM dnode_job_attempts a JOIN network_nodes n ON n.id=a.node_id WHERE a.job_id=?", (j["id"],)).fetchall()
    answers = {}
    for a in rows:
        if a["status"] == "answered":
            answers.setdefault(a["output_sha256"], {})[a["owner_address"]] = a
    best = None
    for group in answers.values():
        if any(a["trusted"] for a in group.values()) or (not j["private"] and len(group) >= r["agree"]):
            best = group
            break
    if best:
        win = list(best.values())
        con.execute("UPDATE dnode_jobs SET status='done', output=?, output_sha256=?, finished_at=?, detail='' WHERE id=?", (win[0]["output"], win[0]["output_sha256"], t, j["id"]))
        for a in rows:
            if a["status"] != "answered":
                continue
            ok = a["output_sha256"] == win[0]["output_sha256"]
            con.execute("UPDATE dnode_job_attempts SET status=?, output=NULL WHERE id=?", ("ok" if ok else "wrong", a["id"]))
            if not ok:
                con.execute("UPDATE network_nodes SET checks_bad=checks_bad+1 WHERE id=?", (a["node_id"],))
        for a in sorted(win, key=lambda a: a["id"])[:r["agree"]]:
            con.execute("INSERT INTO dnode_usage(attempt_id, job_id, node_id, owner_address, koinu, created_at) VALUES (?,?,?,?,?,?)",
                        (a["id"], j["id"], a["node_id"], a["owner_address"], r["pay_koinu"], t))
        return
    tried = sum(a["status"] in ("answered", "failed", "expired", "wrong") for a in rows)
    failed = sum(a["status"] == "failed" for a in rows)
    if tried >= MAX_TRIES or failed >= max(3, r["agree"]):
        con.execute("UPDATE dnode_jobs SET status='failed', finished_at=?, detail=? WHERE id=?",
                    (t, "The program failed on this input." if failed >= max(3, r["agree"]) else "Computers didn't agree on an answer.", j["id"]))
        con.execute("UPDATE dnode_job_attempts SET output=NULL WHERE job_id=?", (j["id"],))


def tidy():
    """Runs with the hub's checks: expired leases, and customers' data deleted a week after a job ends."""
    with transaction() as con:
        _sweep(con)
        old = now() - KEEP_DAYS * 86400
        con.execute("UPDATE dnode_jobs SET input=NULL, output=NULL WHERE finished_at<? AND (input IS NOT NULL OR output IS NOT NULL)", (old,))
        con.execute("UPDATE dnode_job_attempts SET output=NULL WHERE finished_at<? AND output IS NOT NULL", (old,))


def record(node_id):
    """A node's work history for its page."""
    c = {r["status"]: r["n"] for r in get_db().execute("SELECT status, COUNT(*) n FROM dnode_job_attempts WHERE node_id=? GROUP BY status", (node_id,))}
    return {"done": c.get("ok", 0), "wrong": c.get("wrong", 0), "failed": c.get("failed", 0) + c.get("expired", 0), "active": c.get("leased", 0)}
