"""Business accounts for Ðnode services (phase 7): keys, limits, invoices, paying node owners, disputes.

Nobody's money is held here. Customers use services first, up to a small credit limit, then pay an invoice from their
own wallet to our billing address. Node owners are paid from our own wallet for verified work. Both sides are marked
paid only when the payment is found on Dogecoin, and each payment can be used once.
"""
import hashlib
import hmac
import json
import re
import secrets

from . import chain, settings
from .db import now, query, transaction
from .doge import is_address

SCOPES = ("jobs:write", "jobs:read", "ai", "assets:write", "datasets")
DISPUTE_DAYS = 7
MATCH_CODE_MAX = 99_999


class CloudError(Exception):
    pass


# ---------- accounts and keys ----------
def tenant_for(user):
    return query("SELECT * FROM dnode_tenants WHERE user_id=?", (user["id"],), one=True) if user else None


def open_account(user, name):
    name = re.sub(r"[^\w .,&'()-]", "", str(name or "")).strip()[:80]
    if len(name) < 2:
        raise CloudError("Enter your business's name.")
    if tenant_for(user):
        raise CloudError("You already have an account.")
    with transaction() as con:
        con.execute("INSERT INTO dnode_tenants(public_id, user_id, name, created_at) VALUES (?,?,?,?)", ("b" + secrets.token_hex(6), user["id"], name, now()))
    return tenant_for(user)


def new_key(tenant, label, scopes):
    scopes = [s for s in SCOPES if s in scopes]
    if tenant["status"] != "active":
        raise CloudError("Your account is waiting for approval.")
    if not scopes:
        raise CloudError("Choose what the key may do.")
    if query("SELECT COUNT(*) c FROM dnode_service_keys WHERE tenant_id=? AND revoked_at IS NULL", (tenant["id"],), one=True)["c"] >= 20:
        raise CloudError("Revoke a key you don't use first.")
    prefix, secret = secrets.token_hex(6), secrets.token_urlsafe(32)
    with transaction() as con:
        con.execute("INSERT INTO dnode_service_keys(tenant_id, prefix, key_hash, label, scopes, created_at) VALUES (?,?,?,?,?,?)",
                    (tenant["id"], prefix, hashlib.sha256(secret.encode()).hexdigest(), str(label or "")[:60], json.dumps(scopes), now()))
    return f"dk_{prefix}_{secret}"                       # shown once: only its hash is kept


def revoke_key(tenant, key_id):
    with transaction() as con:
        return con.execute("UPDATE dnode_service_keys SET revoked_at=? WHERE id=? AND tenant_id=? AND revoked_at IS NULL", (now(), key_id, tenant["id"])).rowcount == 1


def by_key(header, scope):
    """The account behind `Authorization: Bearer dk_…`, if the key is live and allowed to do this."""
    m = re.fullmatch(r"Bearer dk_([0-9a-f]{12})_([\w-]{43})", str(header or ""))
    k = query("SELECT * FROM dnode_service_keys WHERE prefix=? AND revoked_at IS NULL", (m[1],), one=True) if m else None
    if not k or not hmac.compare_digest(k["key_hash"], hashlib.sha256(m[2].encode()).hexdigest()):
        raise CloudError("Unknown or revoked key.")
    if scope not in json.loads(k["scopes"]):
        raise CloudError(f"This key isn't allowed to do that (needs {scope}).")
    t = query("SELECT * FROM dnode_tenants WHERE id=? AND status='active'", (k["tenant_id"],), one=True)
    if not t:
        raise CloudError("This account isn't active.")
    if now() - (k["last_used_at"] or 0) > 60:
        with transaction() as con:
            con.execute("UPDATE dnode_service_keys SET last_used_at=? WHERE id=?", (now(), k["id"]))
    return t


# ---------- limits and invoices ----------
def _owed(con, tid):
    """Everything used and not paid yet: finished jobs, jobs still running, and open invoices, less credits."""
    one = lambda sql: con.execute(sql, (tid,)).fetchone()[0] or 0
    return (one("SELECT SUM(price_koinu) FROM dnode_jobs WHERE tenant_id=? AND invoice_id IS NULL AND status IN ('queued','running','done')")
            + one("SELECT SUM(koinu) FROM dnode_invoices WHERE tenant_id=? AND status='open'")
            - one("SELECT SUM(koinu) FROM dnode_credits WHERE tenant_id=? AND invoice_id IS NULL"))


def check_limits(con, tenant, price):
    from .compute import JobError
    t = con.execute("SELECT * FROM dnode_tenants WHERE id=?", (tenant["id"],)).fetchone()
    if t["status"] != "active":
        raise JobError("This account isn't active.")
    if con.execute("SELECT COUNT(*) FROM dnode_jobs WHERE tenant_id=? AND created_at>?", (t["id"], now() - 86400)).fetchone()[0] >= t["daily_jobs"]:
        raise JobError("Daily job limit reached.")
    if _owed(con, t["id"]) + price > t["credit_koinu"]:
        raise JobError("Credit limit reached. Pay your open invoice to continue.")


def summary(tenant):
    from .db import get_db
    con = get_db()
    return {"owed": _owed(con, tenant["id"]), "jobs": query("SELECT status, COUNT(*) n FROM dnode_jobs WHERE tenant_id=? GROUP BY status", (tenant["id"],))}


def make_invoice(tenant):
    """Bill finished jobs not billed yet, less credits. The amount carries a tiny unique code (under 0.001 DOGE)."""
    addr = (settings.get("dnode_billing_address") or "").strip()
    if not is_address(addr):
        raise CloudError("Billing isn't set up yet.")
    with transaction() as con:
        if con.execute("SELECT 1 FROM dnode_invoices WHERE tenant_id=? AND status='open'", (tenant["id"],)).fetchone():
            raise CloudError("Pay the open invoice first.")
        due = con.execute("SELECT SUM(price_koinu) FROM dnode_jobs WHERE tenant_id=? AND invoice_id IS NULL AND status='done'", (tenant["id"],)).fetchone()[0] or 0
        credit = con.execute("SELECT SUM(koinu) FROM dnode_credits WHERE tenant_id=? AND invoice_id IS NULL", (tenant["id"],)).fetchone()[0] or 0
        if due - credit < 1_000_000:
            raise CloudError("There's nothing to bill yet.")
        used = {r[0] for r in con.execute("SELECT koinu FROM dnode_invoices WHERE address=? AND (status='open' OR created_at>?)", (addr, now() - 30 * 86400))}
        for _ in range(200):
            total = due - credit + 1 + secrets.randbelow(MATCH_CODE_MAX)
            if total not in used:
                break
        else:
            raise CloudError("Try again in a minute.")
        iid = con.execute("INSERT INTO dnode_invoices(number, tenant_id, address, koinu, credit_koinu, created_at) VALUES (?,?,?,?,?,?)",
                          ("DN-" + secrets.token_hex(4).upper(), tenant["id"], addr, total, credit, now())).lastrowid
        con.execute("UPDATE dnode_jobs SET invoice_id=? WHERE tenant_id=? AND invoice_id IS NULL AND status='done'", (iid, tenant["id"]))
        con.execute("UPDATE dnode_credits SET invoice_id=? WHERE tenant_id=? AND invoice_id IS NULL", (iid, tenant["id"]))
    return query("SELECT * FROM dnode_invoices WHERE id=?", (iid,), one=True)


def _claim(con, o, what):
    """Use one on-chain payment once, for one thing."""
    return con.execute("INSERT OR IGNORE INTO dnode_payments_seen(txid, vout, used_for) VALUES (?,?,?)", (o.txid, o.vout, what)).rowcount == 1


def check_invoices():
    """Mark open invoices paid when their exact amount has arrived with enough confirmations."""
    rows, paid = query("SELECT * FROM dnode_invoices WHERE status='open'"), 0
    need = settings.get("required_confirmations")
    for addr in {r["address"] for r in rows}:
        try:
            outs, _ = chain.received(addr)
        except chain.ChainError:
            continue
        for inv in (r for r in rows if r["address"] == addr):
            for o in outs:
                if o.value_koinu != inv["koinu"] or o.confirmations < need or o.from_self or (o.seen_at and o.seen_at < inv["created_at"] - 600):
                    continue
                with transaction() as con:
                    if _claim(con, o, inv["number"]):
                        paid += con.execute("UPDATE dnode_invoices SET status='paid', txid=?, paid_at=? WHERE id=? AND status='open'", (o.txid, now(), inv["id"])).rowcount
                        break
    return paid


# ---------- paying node owners ----------
def owed_to_owners():
    """Verified work that can be paid now: customers can no longer dispute it, and no dispute is open."""
    return query("""SELECT u.owner_address, SUM(u.koinu) koinu, COUNT(*) jobs FROM dnode_usage u
        WHERE u.status='owed' AND u.koinu>0 AND u.created_at<? AND NOT EXISTS (SELECT 1 FROM dnode_disputes d WHERE d.job_id=u.job_id AND d.status='open')
        GROUP BY u.owner_address ORDER BY koinu DESC""", (now() - DISPUTE_DAYS * 86400,))


def settle(owner):
    """Close an owner's payable work into one settlement to pay from our wallet."""
    with transaction() as con:
        rows = con.execute("""SELECT id, koinu FROM dnode_usage u WHERE owner_address=? AND status='owed' AND koinu>0 AND created_at<?
            AND NOT EXISTS (SELECT 1 FROM dnode_disputes d WHERE d.job_id=u.job_id AND d.status='open')""", (owner, now() - DISPUTE_DAYS * 86400)).fetchall()
        total = sum(r["koinu"] for r in rows)
        if total < 1_000_000:
            raise CloudError("Less than 0.01 DOGE is payable.")
        sid = con.execute("INSERT INTO dnode_settlements(owner_address, koinu, created_at) VALUES (?,?,?)", (owner, total, now())).lastrowid
        con.executemany("UPDATE dnode_usage SET status='settling', settlement_id=? WHERE id=?", [(sid, r["id"]) for r in rows])
    return sid


def confirm_settlement(sid, txid):
    """Record a payout only if Dogecoin shows it: that transaction pays this owner at least this much."""
    s = query("SELECT * FROM dnode_settlements WHERE id=? AND status='open'", (sid,), one=True)
    if not s or not re.fullmatch(r"[0-9a-f]{64}", str(txid or "").strip().lower()):
        raise CloudError("Enter the transaction id of the payment.")
    try:
        outs, _ = chain.received(s["owner_address"])
    except chain.ChainError as e:
        raise CloudError(f"Dogecoin data isn't available right now ({e}). Try again.")
    o = next((o for o in outs if o.txid == str(txid).strip().lower() and o.value_koinu >= s["koinu"]), None)
    if not o or o.confirmations < 1:
        raise CloudError("That transaction doesn't pay this owner the full amount yet. Wait for a confirmation and try again.")
    with transaction() as con:
        if not _claim(con, o, f"settlement {sid}"):
            raise CloudError("That payment was already used for something else.")
        con.execute("UPDATE dnode_settlements SET status='paid', txid=?, paid_at=? WHERE id=? AND status='open'", (o.txid, now(), sid))
        con.execute("UPDATE dnode_usage SET status='paid' WHERE settlement_id=?", (sid,))


# ---------- disputes ----------
def dispute(tenant, job_public_id, reason):
    reason = str(reason or "").strip()[:1000]
    if len(reason) < 5:
        raise CloudError("Say what was wrong with the result.")
    with transaction() as con:
        j = con.execute("SELECT * FROM dnode_jobs WHERE public_id=? AND tenant_id=? AND status='done'", (str(job_public_id), tenant["id"])).fetchone()
        if not j or now() - j["finished_at"] > DISPUTE_DAYS * 86400:
            raise CloudError(f"Only finished jobs from the last {DISPUTE_DAYS} days can be disputed.")
        if con.execute("INSERT OR IGNORE INTO dnode_disputes(job_id, reason, created_at) VALUES (?,?,?)", (j["id"], reason, now())).rowcount != 1:
            raise CloudError("That job is already disputed.")


def resolve(dispute_id, refund, answer=""):
    """Refund = the customer isn't charged (or gets a credit) and the work isn't paid. Otherwise everything stands."""
    with transaction() as con:
        d = con.execute("SELECT * FROM dnode_disputes WHERE id=? AND status='open'", (dispute_id,)).fetchone()
        if not d:
            raise CloudError("That dispute is closed.")
        j = con.execute("SELECT * FROM dnode_jobs WHERE id=?", (d["job_id"],)).fetchone()
        if refund:
            con.execute("INSERT INTO dnode_credits(tenant_id, job_id, koinu, created_at) VALUES (?,?,?,?)", (j["tenant_id"], j["id"], j["price_koinu"], now()))
            con.execute("UPDATE dnode_usage SET status='refused' WHERE job_id=? AND status='owed'", (j["id"],))
        con.execute("UPDATE dnode_disputes SET status=?, answer=?, resolved_at=? WHERE id=?", ("refunded" if refund else "upheld", str(answer)[:1000], now(), dispute_id))


def books():
    """Do the numbers agree? Every total is worked out from the records themselves."""
    one = lambda sql: query(sql, one=True)[0] or 0
    b = {"billed": one("SELECT SUM(koinu) FROM dnode_invoices"), "received": one("SELECT SUM(koinu) FROM dnode_invoices WHERE status='paid'"),
         "unbilled": one("SELECT SUM(price_koinu) FROM dnode_jobs WHERE status='done' AND invoice_id IS NULL"),
         "credits": one("SELECT SUM(koinu) FROM dnode_credits"),
         "owed_owners": one("SELECT SUM(koinu) FROM dnode_usage WHERE status IN ('owed','settling')"), "paid_owners": one("SELECT SUM(koinu) FROM dnode_settlements WHERE status='paid'")}
    b["problems"] = [t for t, sql in (
        ("jobs paid to owners without a finished job", "SELECT COUNT(*) FROM dnode_usage u JOIN dnode_jobs j ON j.id=u.job_id WHERE j.status!='done'"),
        ("payments to owners without a verified answer", "SELECT COUNT(*) FROM dnode_usage u JOIN dnode_job_attempts a ON a.id=u.attempt_id WHERE a.status!='ok'"),
        ("jobs that pay owners more than the customer's price", "SELECT COUNT(*) FROM (SELECT j.price_koinu p, SUM(u.koinu) s FROM dnode_usage u JOIN dnode_jobs j ON j.id=u.job_id GROUP BY j.id HAVING s>p)"),
        ("settlements that don't match their work", "SELECT COUNT(*) FROM (SELECT s.koinu k, SUM(u.koinu) t FROM dnode_settlements s JOIN dnode_usage u ON u.settlement_id=s.id GROUP BY s.id HAVING k!=t)"),
        ("invoices that don't match their jobs", f"SELECT COUNT(*) FROM (SELECT i.koinu+i.credit_koinu k, SUM(j.price_koinu) t FROM dnode_invoices i JOIN dnode_jobs j ON j.invoice_id=i.id GROUP BY i.id HAVING k<=t OR k>t+{MATCH_CODE_MAX})"),
        ("paid invoices without a payment", "SELECT COUNT(*) FROM dnode_invoices i WHERE i.status='paid' AND NOT EXISTS (SELECT 1 FROM dnode_payments_seen p WHERE p.used_for=i.number)")) if one(sql)]
    return b
