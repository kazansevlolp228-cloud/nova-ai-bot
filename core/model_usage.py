"""Per-user, content-free model usage counters for the NOVA limits view."""

from contextvars import ContextVar
import time

from memory.database import connect


_owner_id = ContextVar("nova_model_usage_owner", default=None)


def set_usage_owner(user_id):
    return _owner_id.set(str(user_id) if user_id is not None else None)


def reset_usage_owner(token):
    _owner_id.reset(token)


def _ensure_table(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS model_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            model TEXT NOT NULL,
            input_tokens INTEGER NOT NULL,
            output_tokens INTEGER NOT NULL,
            created_at INTEGER NOT NULL
        )
    """)
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_model_usage_owner_time "
        "ON model_usage(user_id, created_at)"
    )


def record_model_usage(usage, model):
    owner = _owner_id.get()
    if owner is None or not isinstance(usage, dict):
        return False
    input_tokens = usage.get("prompt_tokens", usage.get("input_tokens"))
    output_tokens = usage.get("completion_tokens", usage.get("output_tokens"))
    if not all(isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 2_000_000_000
               for value in (input_tokens, output_tokens)):
        return False
    now = int(time.time())
    with connect() as db:
        _ensure_table(db)
        db.execute(
            "INSERT INTO model_usage (user_id, model, input_tokens, output_tokens, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (owner, str(model)[:120], input_tokens, output_tokens, now),
        )
        db.execute("DELETE FROM model_usage WHERE created_at < ?", (now - 90 * 86400,))
    return True


def get_usage_summary(user_id, *, period_seconds=86400):
    with connect() as db:
        _ensure_table(db)
        return db.execute(
            "SELECT COUNT(*), COALESCE(SUM(input_tokens), 0), "
            "COALESCE(SUM(output_tokens), 0) FROM model_usage "
            "WHERE user_id = ? AND created_at >= ?",
            (str(user_id), int(time.time()) - period_seconds),
        ).fetchone()
