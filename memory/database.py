import sqlite3
import os
import re
from contextlib import contextmanager
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
_host_default_data_dir = "/app/data" if os.getenv("BOT_ID", "").strip() else ""
_configured_data_dir = (
    os.getenv("NOVA_DATA_DIR", "").strip() or _host_default_data_dir
)
DATA_DIR = Path(_configured_data_dir).expanduser() if _configured_data_dir else PROJECT_ROOT / "data"
if not DATA_DIR.is_absolute():
    DATA_DIR = (PROJECT_ROOT / DATA_DIR).resolve()
DB = DATA_DIR / "nova.db"
MAX_FACT_LENGTH = 500
MAX_TURN_LENGTH = 1200
HISTORY_LIMIT = 16
_SECRET_PATTERNS = (
    re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\b(?:sk|rk|pk|ghp|github_pat)_[A-Za-z0-9_-]{16,}\b", re.IGNORECASE),
    re.compile(
        r"\b(?:api[_ -]?key|access[_ -]?token|refresh[_ -]?token|password|пароль|токен|секретный ключ)"
        r"\s*[:=]\s*[^\s,;]{6,}",
        re.IGNORECASE,
    ),
)


def _redact_secrets(text):
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[скрытый секрет]", text)
    return text


def _contains_secret(text):
    return any(pattern.search(text) for pattern in _SECRET_PATTERNS)


def contains_sensitive_secret(text):
    """Detect common credential formats before a prompt reaches a model API."""
    return _contains_secret(str(text))


@contextmanager
def connect():
    DB.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB, timeout=5)
    db.execute("PRAGMA busy_timeout = 5000")
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS private_facts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            fact TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, fact)
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS conversation_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
            content TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS memory_preferences (
            user_id TEXT PRIMARY KEY,
            history_enabled INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _owner(user_id):
    if user_id is None:
        raise ValueError("Для личной памяти требуется Telegram ID пользователя.")
    return str(user_id)


def remember(fact, user_id):
    fact = " ".join(str(fact).split())
    if not fact:
        return False
    if _contains_secret(fact):
        raise ValueError("Не сохраняю похожие на пароль или токен данные. Удали секрет и повтори команду.")
    if len(fact) > MAX_FACT_LENGTH:
        raise ValueError(f"Факт слишком длинный. Максимум — {MAX_FACT_LENGTH} символов.")
    with connect() as db:
        cursor = db.execute(
            "INSERT OR IGNORE INTO private_facts (user_id, fact) VALUES (?, ?)",
            (_owner(user_id), fact),
        )
        return cursor.rowcount > 0


def recall(user_id, limit=20):
    if user_id is None:
        return []
    with connect() as db:
        return db.execute(
            "SELECT fact FROM private_facts WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (_owner(user_id), max(1, min(int(limit), 50))),
        ).fetchall()


def forget_fact(user_id, fact):
    if user_id is None:
        return False
    fact = " ".join(str(fact).split())
    with connect() as db:
        cursor = db.execute(
            "DELETE FROM private_facts WHERE user_id = ? AND fact = ?",
            (_owner(user_id), fact),
        )
        return cursor.rowcount > 0


def history_is_enabled(user_id):
    if user_id is None:
        return False
    with connect() as db:
        row = db.execute(
            "SELECT history_enabled FROM memory_preferences WHERE user_id = ?",
            (_owner(user_id),),
        ).fetchone()
    return bool(row and row[0])


def set_history_enabled(user_id, enabled):
    owner = _owner(user_id)
    with connect() as db:
        db.execute(
            """
            INSERT INTO memory_preferences (user_id, history_enabled) VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET history_enabled = excluded.history_enabled
            """,
            (owner, int(bool(enabled))),
        )


def recent_history(user_id, limit=8):
    if user_id is None or not history_is_enabled(user_id):
        return []
    with connect() as db:
        rows = db.execute(
            """
            SELECT role, content FROM conversation_history
            WHERE user_id = ? ORDER BY id DESC LIMIT ?
            """,
            (_owner(user_id), max(1, min(int(limit), 12))),
        ).fetchall()
    return [{"role": role, "content": content} for role, content in reversed(rows)]


def save_exchange(user_id, user_text, assistant_text):
    if user_id is None:
        return False
    user_text = _redact_secrets(str(user_text).strip())[:MAX_TURN_LENGTH]
    assistant_text = _redact_secrets(str(assistant_text).strip())[:MAX_TURN_LENGTH]
    if not user_text or not assistant_text:
        return False
    owner = _owner(user_id)
    with connect() as db:
        preference = db.execute(
            "SELECT history_enabled FROM memory_preferences WHERE user_id = ?",
            (owner,),
        ).fetchone()
        if not preference or not preference[0]:
            return False
        db.executemany(
            "INSERT INTO conversation_history (user_id, role, content) VALUES (?, ?, ?)",
            ((owner, "user", user_text), (owner, "assistant", assistant_text)),
        )
        db.execute(
            """
            DELETE FROM conversation_history
            WHERE user_id = ? AND id NOT IN (
                SELECT id FROM conversation_history WHERE user_id = ?
                ORDER BY id DESC LIMIT ?
            )
            """,
            (owner, owner, HISTORY_LIMIT),
        )
    return True


def clear_user_memory(user_id):
    owner = _owner(user_id)
    with connect() as db:
        db.execute("DELETE FROM private_facts WHERE user_id = ?", (owner,))
        db.execute("DELETE FROM conversation_history WHERE user_id = ?", (owner,))
        db.execute("DELETE FROM memory_preferences WHERE user_id = ?", (owner,))

