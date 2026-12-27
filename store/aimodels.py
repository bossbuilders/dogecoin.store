"""Ðnode AI (phase 4): which models may run, where they came from, and whose data may train them.

A model runs as a compute runner whose container image holds the model, so its exact bytes are fixed by the image's
digest. Nothing is offered until a person approves the version. Customer data trains nothing unless its owner said so.
"""
import hashlib
import json
import re
import secrets

from .compute import JobError, MAX_IO, _submit, add_runner, enabled, runner  # noqa: F401
from .db import now, query, transaction

FAMILIES = ("dogeworld", "bossos", "sev", "dmedia", "store", "dlab", "general")


class ModelError(Exception):
    pass


def _j(v):
    s = json.dumps(v if isinstance(v, (dict, list)) else {}, sort_keys=True)
    if len(s) > 20000:
        raise ModelError("Too much detail: keep it under 20 KB.")
    return s


def register(name, version, sha256, family="general", source="", license="", training=None, evaluation=None, datasets=(), manifest_id=None, tenant=None):
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,59}", str(name)) or not re.fullmatch(r"[\w.-]{1,30}", str(version)) or not re.fullmatch(r"[0-9a-f]{64}", str(sha256)):
        raise ModelError("A model needs a short name, a version and its SHA-256.")
    if family not in FAMILIES or not str(source).strip() or not str(license).strip():
        raise ModelError("Say where the model came from and its licence.")
    if manifest_id and not re.fullmatch(r"[0-9a-f]{64}i0", manifest_id):
        raise ModelError("That isn't an asset id.")
    may_train(tenant, list(datasets), public=tenant is None)
    try:
        with transaction() as con:
            return con.execute("INSERT INTO dnode_models(name, version, sha256, family, source, license, training, evaluation, datasets, manifest_id, tenant_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                               (name, version, sha256, family, str(source)[:500], str(license)[:200], _j(training), _j(evaluation), json.dumps(list(datasets)), manifest_id, tenant["id"] if tenant else None, now())).lastrowid
    except Exception as e:
        if "UNIQUE" in str(e):
            raise ModelError("That version is already registered. Versions don't change: use a new number.")
        raise


def approve(model_id, user_id):
    m = query("SELECT * FROM dnode_models WHERE id=?", (model_id,), one=True)
    if not m or m["status"] != "draft":
        raise ModelError("Only a draft can be approved.")
    if json.loads(m["evaluation"]) == {}:
        raise ModelError("Add its evaluation results first.")
    with transaction() as con:
        con.execute("UPDATE dnode_models SET status='approved', approved_by=? WHERE id=? AND status='draft'", (user_id, model_id))


def set_evaluation(model_id, results):
    with transaction() as con:
        if con.execute("UPDATE dnode_models SET evaluation=? WHERE id=? AND status='draft'", (_j(results), model_id)).rowcount != 1:
            raise ModelError("Only a draft can be changed.")


def retire(model_id):
    """Stops new work with this model straight away (compute.runner checks its status)."""
    with transaction() as con:
        con.execute("UPDATE dnode_models SET status='retired' WHERE id=?", (model_id,))


def infer(tenant, model, prompt, private=False, request_key=None):
    """Route a request to an active runner for an approved model the account may use. Returns a job id."""
    if not enabled():
        raise JobError("Compute isn't open yet.")
    name, _, version = str(model or "").partition("@")
    r = query("""SELECT r.*, m.tenant_id AS owner FROM dnode_runners r JOIN dnode_models m ON m.id=r.model_id
        WHERE r.kind='ai' AND r.active=1 AND m.status='approved' AND m.name=? AND (?='' OR m.version=?) AND (m.tenant_id IS NULL OR m.tenant_id=?)
        ORDER BY m.id DESC, r.price_koinu LIMIT 1""", (name, version, version, tenant["id"]), one=True)
    if not r:
        raise JobError("Unknown model.")
    from . import cloud
    return _submit(tenant, r, str(prompt or "").encode(), private or r["owner"] is not None, request_key, cloud)


def available(tenant):
    return [dict(r) for r in query("""SELECT DISTINCT m.name, m.version, m.family, m.license, m.sha256 FROM dnode_models m JOIN dnode_runners r ON r.model_id=m.id AND r.active=1 AND r.kind='ai'
        WHERE m.status='approved' AND (m.tenant_id IS NULL OR m.tenant_id=?) ORDER BY m.name, m.id DESC""", (tenant["id"],))]


# ---------- datasets ----------
def _log(con, did, action, detail=""):
    con.execute("INSERT INTO dnode_dataset_log(dataset_id, at, action, detail) VALUES (?,?,?,?)", (did, now(), action, str(detail)[:300]))


def add_dataset(tenant, name, version, sha256, license="", keep_days=None):
    """Registers what a dataset is (its hash and rules), not its contents. Training is off until its owner allows it."""
    if not re.fullmatch(r"[\w .-]{2,60}", str(name)) or not re.fullmatch(r"[\w.-]{1,30}", str(version)) or not re.fullmatch(r"[0-9a-f]{64}", str(sha256)):
        raise ModelError("A dataset needs a name, a version and its SHA-256.")
    if keep_days is not None and (not isinstance(keep_days, int) or isinstance(keep_days, bool) or not 1 <= keep_days <= 3650):
        raise ModelError("Keep it for 1 to 3650 days.")
    pid = "d" + secrets.token_hex(8)
    try:
        with transaction() as con:
            did = con.execute("INSERT INTO dnode_datasets(public_id, tenant_id, name, version, sha256, license, keep_until, created_at) VALUES (?,?,?,?,?,?,?,?)",
                              (pid, tenant["id"], name, version, sha256, str(license)[:200], now() + keep_days * 86400 if keep_days else None, now())).lastrowid
            _log(con, did, "added")
    except Exception as e:
        if "UNIQUE" in str(e):
            raise ModelError("That version is already registered.")
        raise
    return pid


def set_consent(tenant, public_id, training, public_models):
    with transaction() as con:
        d = con.execute("SELECT * FROM dnode_datasets WHERE public_id=? AND tenant_id=? AND status='active'", (str(public_id), tenant["id"])).fetchone()
        if not d:
            raise ModelError("Unknown dataset.")
        training, public_models = training is True, training is True and public_models is True
        con.execute("UPDATE dnode_datasets SET allow_training=?, allow_public_models=? WHERE id=?", (int(training), int(public_models), d["id"]))
        _log(con, d["id"], "consent", f"training={training} public_models={public_models}")


def may_train(tenant, dataset_ids, public):
    """Raise unless every dataset may be used: it's this account's own and its owner allowed training (a model for
    everyone needs its owner's separate permission). Another account's dataset looks like one that doesn't exist."""
    for pid in dataset_ids:
        d = query("SELECT * FROM dnode_datasets WHERE public_id=? AND status='active'", (str(pid),), one=True)
        if not d or (tenant is not None and d["tenant_id"] != tenant["id"]) or (tenant is None and not d["allow_public_models"]):
            raise ModelError("Unknown dataset, or its owner hasn't allowed this.")
        if d["keep_until"] and d["keep_until"] < now():
            raise ModelError("That dataset is past its keep-until date.")
        if not d["allow_training"] or (public and not d["allow_public_models"]):
            raise ModelError("The dataset's owner hasn't allowed training on it.")


def train(tenant, runner_name, dataset_id, data, request_key=None):
    """A training run: the approved training program over one dataset the owner has allowed, on trusted nodes only
    (whoever trains on data can read it). The data must be exactly the registered version."""
    if not enabled():
        raise JobError("Compute isn't open yet.")
    r = runner(runner_name)
    if not r or r["kind"] != "train":
        raise JobError("Unknown training program.")
    may_train(tenant, [dataset_id], public=False)
    d = query("SELECT * FROM dnode_datasets WHERE public_id=?", (dataset_id,), one=True)
    if hashlib.sha256(data).hexdigest() != d["sha256"]:
        raise ModelError("That isn't the registered version of the dataset.")
    from . import cloud
    pid = _submit(tenant, r, data, True, request_key, cloud)
    with transaction() as con:
        _log(con, d["id"], "training", pid)
    return pid


def save_trained(tenant, job_public_id, name, version, license):
    """Register the output of a finished training job as a draft model of this account, with its full history."""
    from .compute import job
    j = job(tenant, job_public_id)
    r = query("SELECT * FROM dnode_runners WHERE id=?", (j["runner_id"],), one=True) if j else None
    if not j or j["status"] != "done" or r["kind"] != "train":
        raise ModelError("That isn't a finished training job.")
    used = query("SELECT d.public_id FROM dnode_dataset_log l JOIN dnode_datasets d ON d.id=l.dataset_id WHERE l.action='training' AND l.detail=? AND d.tenant_id=?", (j["public_id"], tenant["id"]))
    return register(name, version, j["output_sha256"], "general", f"trained by job {j['public_id']}", license, datasets=[u["public_id"] for u in used], tenant=tenant,
                    training={"job": j["public_id"], "program": r["name"], "image": r["image"], "command": json.loads(r["command"]), "input_sha256": j["input_sha256"]})
