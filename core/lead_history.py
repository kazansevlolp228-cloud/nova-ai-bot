"""Private, bounded history of verified order search results.

Separate SQLite database: no Telegram initData, user prompts, contacts or
directory entries. Completion is stored before claiming exactly one chat
delivery attempt. Incomplete jobs are not replayed after a server restart.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time

MAX_HISTORY = 10
MAX_RECEIPTS = 1000  # bounded idempotency metadata per owner in the retention window
RETENTION_SECONDS = 30 * 24 * 60 * 60
MAX_RESULT_BYTES = 100_000
_CONTACT = re.compile(
    r"(?<!\w)@\w+|\b[\w.+%-]+@[\w.-]+\.[a-zа-я]{2,}|(?:https?://|www\.|t\.me/)\S+|"
    r"(?<!\w)\+?\d(?:[ ()-]*\d){6,}(?!\w)", re.I,
)
_CONTROL = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def request_digest(params):
    return hashlib.sha256(json.dumps(params, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def _clean(value, limit):
    from memory.database import contains_sensitive_secret
    if not isinstance(value, str) or contains_sensitive_secret(value):
        return ""
    return " ".join(_CONTROL.sub(" ", _CONTACT.sub("", value)).split())[:limit]


def stored_order_result(data):
    """Second output boundary: store/display only already-qualified order cards."""
    from tools.order_finder import _link
    if not isinstance(data, dict):
        return {"summary": "Результат недоступен.", "cards": [], "note": "",
                "warnings": [], "manual_links": []}
    result = {
        "summary": _clean(data.get("summary"), 900) or "Поиск завершён.",
        "cards": [],
        "note": (_clean(data.get("note"), 400) + " Статус на момент поиска; "
                 "перед откликом проверь исходную заявку.").strip(),
        "warnings": [_clean(x, 240) for x in data.get("warnings", [])[:5]
                     if isinstance(x, str)] if isinstance(data.get("warnings"), list) else [],
        "manual_links": [],
    }
    limits = {"title":240, "excerpt":700, "evidence":240, "source":80,
              "status_label":150, "eligibility":180, "budget":100,
              "draft":850, "draft_label":100, "problem":600,
              "solution":600, "value":500}
    for item in data.get("cards", [])[:10] if isinstance(data.get("cards"), list) else []:
        if not isinstance(item, dict) or item.get("status") != "open":
            continue
        link = _link(item.get("url"))
        if not link:
            continue
        card = {"url": link, "status": "open"}
        for k, limit in limits.items():
            card[k] = _clean(item.get(k), limit)
        for k in ("published_at", "deadline"):
            value = item.get(k)
            card[k] = value if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) else ""
        if card["title"]:
            result["cards"].append(card)
    return result


class LeadHistory:
    def __init__(self, path, *, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.is_symlink():
            raise ValueError("Invalid history storage path.")
        if not self.path.exists():
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(fd)
            except FileExistsError:
                pass
        with self._transaction() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS lead_jobs (
                    owner TEXT NOT NULL, search_id TEXT NOT NULL, request_digest TEXT NOT NULL,
                    created_at INTEGER NOT NULL, status TEXT NOT NULL,
                    delivery_state TEXT NOT NULL, result_json TEXT,
                    PRIMARY KEY(owner, search_id)
                )""")
            db.execute("CREATE INDEX IF NOT EXISTS lead_jobs_owner_time ON lead_jobs(owner, created_at)")
            # A process restart cannot prove a pending delivery succeeded.
            # Do not retry it or any interrupted search automatically.
            db.execute("UPDATE lead_jobs SET status='interrupted', delivery_state='unavailable' "
                       "WHERE status='running'")
            db.execute("UPDATE lead_jobs SET delivery_state='failed' WHERE delivery_state IN ('sending','pending') "
                       "AND status='done'")
            self._purge(db)

    @contextmanager
    def _transaction(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA busy_timeout=5000")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _purge(self, db):
        db.execute("DELETE FROM lead_jobs WHERE created_at < ?", (int(self.clock()) - RETENTION_SECONDS,))

    def _trim(self, db, owner):
        # Keep small metadata receipts for duplicate protection; only latest
        # MAX_HISTORY jobs retain content. Older IDs never auto-send again.
        db.execute("""
            UPDATE lead_jobs SET result_json=NULL
            WHERE owner=? AND rowid NOT IN (
                SELECT rowid FROM lead_jobs WHERE owner=?
                ORDER BY created_at DESC, rowid DESC LIMIT ?
            )""", (owner, owner, MAX_HISTORY))

    @staticmethod
    def _row(row):
        if row is None:
            return None
        state = "pending" if row["delivery_state"] == "sending" else row["delivery_state"]
        result = json.loads(row["result_json"]) if row["result_json"] else None
        return {"search_id": row["search_id"], "created_at": _iso(row["created_at"]),
                "status": row["status"], "delivery_state": state, "result": result}

    def reserve(self, user_id, search_id, digest):
        owner = str(user_id)
        with self._transaction() as db:
            self._purge(db)
            row = db.execute("SELECT * FROM lead_jobs WHERE owner=? AND search_id=?",
                             (owner, search_id)).fetchone()
            if row:
                if row["request_digest"] != digest:
                    return "mismatch", None
                return "duplicate", self._row(row)
            count = db.execute("SELECT COUNT(*) FROM lead_jobs WHERE owner=?", (owner,)).fetchone()[0]
            if count >= MAX_RECEIPTS:
                return "limit", None
            db.execute("INSERT INTO lead_jobs VALUES (?, ?, ?, ?, 'running', 'pending', NULL)",
                       (owner, search_id, digest, int(self.clock())))
            row = db.execute("SELECT * FROM lead_jobs WHERE owner=? AND search_id=?",
                             (owner, search_id)).fetchone()
            return "created", self._row(row)

    def get(self, user_id, search_id):
        with self._transaction() as db:
            self._purge(db)
            return self._row(db.execute("SELECT * FROM lead_jobs WHERE owner=? AND search_id=?",
                                        (str(user_id), search_id)).fetchone())

    def list(self, user_id):
        with self._transaction() as db:
            self._purge(db)
            rows = db.execute("SELECT * FROM lead_jobs WHERE owner=? "
                              "ORDER BY created_at DESC,rowid DESC LIMIT ?",
                              (str(user_id), MAX_HISTORY)).fetchall()
            return [self._row(row) for row in rows]

    def reject(self, user_id, search_id):
        # Rate-limit rejected attempts never count as a search/delivery.
        with self._transaction() as db:
            db.execute("DELETE FROM lead_jobs WHERE owner=? AND search_id=? AND status='running'",
                       (str(user_id), search_id))

    def finish(self, user_id, search_id, result, *, delivery_possible):
        encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > MAX_RESULT_BYTES:
            raise ValueError("Result exceeds history size limit.")
        with self._transaction() as db:
            changed = db.execute("""
                UPDATE lead_jobs SET result_json=?, status='done', delivery_state=?
                WHERE owner=? AND search_id=? AND status='running'""",
                (encoded, "pending" if delivery_possible else "unavailable",
                 str(user_id), search_id)).rowcount
            self._trim(db, str(user_id))
            return changed == 1

    def fail(self, user_id, search_id, *, interrupted=False):
        with self._transaction() as db:
            db.execute("UPDATE lead_jobs SET status=?,delivery_state='unavailable' "
                       "WHERE owner=? AND search_id=? AND status='running'",
                       ("interrupted" if interrupted else "failed", str(user_id), search_id))

    def claim_delivery(self, user_id, search_id):
        with self._transaction() as db:
            return db.execute("""
                UPDATE lead_jobs SET delivery_state='sending'
                WHERE owner=? AND search_id=? AND status='done' AND delivery_state='pending'
                AND result_json IS NOT NULL""", (str(user_id), search_id)).rowcount == 1

    def delivery_finished(self, user_id, search_id, *, sent):
        with self._transaction() as db:
            db.execute("UPDATE lead_jobs SET delivery_state=? "
                       "WHERE owner=? AND search_id=? AND delivery_state='sending'",
                       ("sent" if sent else "failed", str(user_id), search_id))
