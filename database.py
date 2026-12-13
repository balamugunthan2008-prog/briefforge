"""SQLite persistence for BriefForge.

All writes use parameterized queries. Sessions cascade to their child records.
"""
import json
import os
import sqlite3
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("BRIEFFORGE_DB", os.path.join(BASE_DIR, "briefforge.db"))


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    initial_request TEXT NOT NULL DEFAULT '',
    preset_key TEXT,
    domain TEXT,
    stage TEXT NOT NULL DEFAULT 'Interview',
    engine_mode TEXT NOT NULL DEFAULT 'deterministic',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS requirements (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    req_key TEXT,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    status TEXT NOT NULL,
    priority TEXT NOT NULL,
    scope TEXT NOT NULL DEFAULT 'In Scope',
    source_type TEXT NOT NULL DEFAULT 'Initial Request',
    source_ref TEXT NOT NULL DEFAULT 'Initial Request',
    confidence INTEGER NOT NULL DEFAULT 60,
    position INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS requirement_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    requirement_id TEXT NOT NULL,
    field TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    actor TEXT NOT NULL DEFAULT 'system',
    note TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS clarifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    question_id TEXT NOT NULL,
    question TEXT NOT NULL,
    why TEXT,
    answer TEXT NOT NULL,
    option_id TEXT,
    seq INTEGER NOT NULL,
    target_ids TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS contradictions (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    requirement_id TEXT,
    statement_a TEXT NOT NULL,
    source_a TEXT NOT NULL,
    statement_b TEXT NOT NULL,
    source_b TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Active',
    resolution TEXT,
    resolution_note TEXT,
    created_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    detail TEXT,
    actor TEXT NOT NULL DEFAULT 'user',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_req_session ON requirements(session_id, position);
CREATE INDEX IF NOT EXISTS idx_hist_req ON requirement_history(requirement_id, id);
CREATE INDEX IF NOT EXISTS idx_clar_session ON clarifications(session_id, id);
CREATE INDEX IF NOT EXISTS idx_contra_session ON contradictions(session_id, status);
CREATE INDEX IF NOT EXISTS idx_audit_session ON audit_log(session_id, id);
"""


def init_db():
    conn = get_db()
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()


def audit(session_id, action, detail="", actor="user", conn=None):
    own = conn is None
    conn = conn or get_db()
    conn.execute(
        "INSERT INTO audit_log (session_id, action, detail, actor, created_at) VALUES (?,?,?,?,?)",
        (session_id, action, detail, actor, now()),
    )
    if own:
        conn.commit()
        conn.close()


def log_history(conn, session_id, requirement_id, field, old_value, new_value, actor="user", note=""):
    conn.execute(
        """INSERT INTO requirement_history
           (session_id, requirement_id, field, old_value, new_value, actor, note, created_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        (session_id, requirement_id, field, old_value, new_value, actor, note, now()),
    )


def create_session(session_id, title, initial_request, preset_key, domain, engine_mode):
    conn = get_db()
    stamp = now()
    conn.execute(
        """INSERT INTO sessions (id, title, initial_request, preset_key, domain, engine_mode, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        (session_id, title, initial_request, preset_key, domain, engine_mode, stamp, stamp),
    )
    conn.commit()
    conn.close()


def touch_session(session_id, stage=None, conn=None):
    own = conn is None
    conn = conn or get_db()
    if stage:
        conn.execute("UPDATE sessions SET updated_at = ?, stage = ? WHERE id = ?", (now(), stage, session_id))
    else:
        conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (now(), session_id))
    if own:
        conn.commit()
        conn.close()


def get_session(session_id):
    conn = get_db()
    row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def list_sessions():
    conn = get_db()
    rows = conn.execute(
        """SELECT s.*,
           (SELECT COUNT(*) FROM requirements r WHERE r.session_id = s.id) AS requirement_count,
           (SELECT COUNT(*) FROM contradictions c WHERE c.session_id = s.id AND c.status = 'Active') AS active_conflicts
           FROM sessions s ORDER BY s.updated_at DESC"""
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def update_session_title(session_id, title):
    conn = get_db()
    conn.execute("UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?", (title, now(), session_id))
    conn.commit()
    conn.close()


def delete_session(session_id):
    conn = get_db()
    conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
    conn.commit()
    conn.close()


def next_requirement_id(session_id, conn=None):
    own = conn is None
    conn = conn or get_db()
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM requirements WHERE session_id = ?", (session_id,)
    ).fetchone()
    if own:
        conn.close()
    n = (row["c"] if row else 0) + 1
    return f"{session_id}:REQ-{n:03d}"


def insert_requirement(session_id, data, actor="system", note="Imported from analysis", conn=None):
    own = conn is None
    conn = conn or get_db()
    req_id = data.get("id") or next_requirement_id(session_id, conn)
    row = conn.execute("SELECT COUNT(*) AS c FROM requirements WHERE session_id = ?", (session_id,)).fetchone()
    stamp = now()
    conn.execute(
        """INSERT INTO requirements
           (id, session_id, req_key, category, title, description, status, priority, scope,
            source_type, source_ref, confidence, position, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (req_id, session_id, data.get("key"), data["category"], data["title"], data["description"],
         data["status"], data["priority"], data.get("scope", "In Scope"), data.get("source_type", "AI Inference"),
         data.get("source_ref", "AI Inference"), int(data.get("confidence", 60)), row["c"], stamp, stamp),
    )
    log_history(conn, session_id, req_id, "created", None, data["status"], actor, note)
    if own:
        conn.commit()
        conn.close()
    return req_id


def update_requirement_row(req_id, fields, conn):
    allowed = {"title", "description", "status", "priority", "scope", "source_type", "source_ref", "confidence"}
    sets, vals = [], []
    for key, value in fields.items():
        if key in allowed:
            sets.append(f"{key} = ?")
            vals.append(value)
    if not sets:
        return
    sets.append("updated_at = ?")
    vals.append(now())
    vals.append(req_id)
    conn.execute(f"UPDATE requirements SET {', '.join(sets)} WHERE id = ?", vals)


def _with_code(item):
    item = dict(item)
    item["code"] = item["id"].split(":", 1)[1] if ":" in item["id"] else item["id"]
    return item


def get_requirements(session_id):
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM requirements WHERE session_id = ? ORDER BY position, id", (session_id,)
    ).fetchall()
    result = []
    for row in rows:
        item = _with_code(row)
        hist = conn.execute(
            "SELECT * FROM requirement_history WHERE requirement_id = ? ORDER BY id", (row["id"],)
        ).fetchall()
        item["history"] = [dict(h) for h in hist]
        result.append(item)
    conn.close()
    return result


def get_requirement(req_id):
    conn = get_db()
    row = conn.execute("SELECT * FROM requirements WHERE id = ?", (req_id,)).fetchone()
    conn.close()
    return _with_code(row) if row else None


def add_clarification(session_id, question_id, question, why, answer, option_id, target_ids):
    conn = get_db()
    row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM clarifications WHERE session_id = ?", (session_id,)).fetchone()
    conn.execute(
        """INSERT INTO clarifications
           (session_id, question_id, question, why, answer, option_id, seq, target_ids, created_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (session_id, question_id, question, why, answer, option_id, row["m"] + 1,
         json.dumps(target_ids or []), now()),
    )
    conn.commit()
    conn.close()


def get_clarifications(session_id):
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM clarifications WHERE session_id = ? ORDER BY seq", (session_id,)
    ).fetchall()
    conn.close()
    out = []
    for row in rows:
        item = dict(row)
        try:
            item["target_ids"] = json.loads(item.get("target_ids") or "[]")
        except (TypeError, ValueError):
            item["target_ids"] = []
        out.append(item)
    return out


def _contradiction(row):
    item = dict(row)
    item["code"] = item["id"].split(":", 1)[1] if ":" in item["id"] else item["id"]
    if item.get("requirement_id"):
        item["requirement_code"] = item["requirement_id"].split(":", 1)[-1]
    return item


def create_contradiction(session_id, contradiction_id, requirement_id, statement_a, source_a, statement_b, source_b):
    conn = get_db()
    full_id = contradiction_id if ":" in contradiction_id else f"{session_id}:{contradiction_id}"
    conn.execute(
        """INSERT INTO contradictions
           (id, session_id, requirement_id, statement_a, source_a, statement_b, source_b, status, created_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (full_id, session_id, requirement_id, statement_a, source_a, statement_b, source_b,
         "Active", now()),
    )
    conn.commit()
    conn.close()


def get_contradiction(contradiction_id):
    conn = get_db()
    row = conn.execute("SELECT * FROM contradictions WHERE id = ?", (contradiction_id,)).fetchone()
    conn.close()
    return _contradiction(row) if row else None


def get_contradictions(session_id, status=None):
    conn = get_db()
    if status:
        rows = conn.execute(
            "SELECT * FROM contradictions WHERE session_id = ? AND status = ? ORDER BY created_at DESC",
            (session_id, status),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM contradictions WHERE session_id = ? ORDER BY created_at DESC", (session_id,)
        ).fetchall()
    conn.close()
    return [_contradiction(r) for r in rows]


def resolve_contradiction(contradiction_id, resolution, note="", conn=None):
    own = conn is None
    conn = conn or get_db()
    conn.execute(
        "UPDATE contradictions SET status = 'Resolved', resolution = ?, resolution_note = ?, resolved_at = ? WHERE id = ?",
        (resolution, note, now(), contradiction_id),
    )
    if own:
        conn.commit()
        conn.close()


def get_audit(session_id, limit=200):
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM audit_log WHERE session_id = ? ORDER BY id DESC LIMIT ?", (session_id, limit)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]
