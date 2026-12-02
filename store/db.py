"""SQLite access with versioned SQL migrations.

Keep SQL in this package's repository modules; no ORM dependency. WAL mode,
foreign keys on, short transactions. Swap to Postgres later by porting the
migrations and the few SQLite-specific statements (noted with `-- sqlite`).
"""
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from flask import current_app, g

MIGRATIONS = Path(__file__).resolve().parent / "migrations"


def _connect(path):
    con = sqlite3.connect(path, timeout=15, isolation_level=None, detect_types=0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("PRAGMA synchronous = NORMAL")
    con.execute("PRAGMA busy_timeout = 15000")
    return con


def get_db():
    if "db" not in g:
        g.db = _connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc=None):
    con = g.pop("db", None)
    if con is not None:
        con.close()


@contextmanager
def transaction(con=None):
    """BEGIN IMMEDIATE ... COMMIT; rolls back on error. Nested use is not supported."""
    con = con or get_db()
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


def query(sql, args=(), one=False):
    cur = get_db().execute(sql, args)
    rows = cur.fetchall()
    return (rows[0] if rows else None) if one else rows


def execute(sql, args=()):
    return get_db().execute(sql, args)


def migrate(db_path):
    con = _connect(db_path)
    try:
        con.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at INTEGER NOT NULL)")
        done = {r["version"] for r in con.execute("SELECT version FROM schema_migrations")}
        applied = []
        for f in sorted(MIGRATIONS.glob("*.sql")):
            v = f.stem
            if v in done:
                continue
            con.execute("BEGIN IMMEDIATE")
            try:
                for stmt in _split(f.read_text(encoding="utf-8")):
                    con.execute(stmt)
                con.execute("INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)", (v, int(time.time())))
                con.execute("COMMIT")
            except BaseException:
                con.execute("ROLLBACK")
                raise
            applied.append(v)
        return applied
    finally:
        con.close()


def _split(sql):
    """Split a migration file into statements (no semicolons inside our literals/triggers)."""
    buf, out = [], []
    for line in sql.splitlines():
        s = line.strip()
        if s.startswith("--") or not s:
            continue
        buf.append(line)
        if s.endswith(";"):
            out.append("\n".join(buf))
            buf = []
    if buf:
        out.append("\n".join(buf))
    return out


def now():
    return int(time.time())
