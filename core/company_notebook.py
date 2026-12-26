"""Private owner's manually entered company notes, never directory responses."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import os
import re
import sqlite3
import time
import unicodedata

from core.lead_history import request_digest, RETENTION_SECONDS
from memory.database import contains_sensitive_secret

MAX_COMPANIES = 10
# Reserve a bounded identifier budget so every active note can be deleted.
MAX_COMPANY_IDENTIFIERS = 100
OBSERVATIONS = {"unknown", "existing", "not_found"}
_CONTACT = re.compile(
    r"@|(?:https?://|www\.|t\.me/|telegram\.me/|mailto:|tel:)|"
    r"(?<!\w)(?:[\w-]+\.)+[a-zа-яё]{2,}(?!\w)|"
    r"(?<!\w)\+?\d(?:[ ().-]*\d){6,}(?!\w)|"
    r"\b(?:api[_ -]?key|токен|парол[ьяе]|паспорт|номер карты|"
    r"whatsapp|телефон|e[- ]?mail)\b|[<>]", re.I,
)
_PERSON = re.compile(r"^(?:ип|самозанят\w*|частный мастер)\s+", re.I)
_FIRST_NAMES = set("Александр Алексей Андрей Антон Артём Артур Владимир Дмитрий Евгений Иван Илья Максим Михаил Никита Николай Олег Павел Петр Пётр Руслан Сергей Тимур Юрий Ярослав Анастасия Алёна Алина Анна Валерия Вера Виктория Дарья Екатерина Елена Ирина Мария Наталья Ольга Полина Светлана Татьяна Юлия".casefold().split())
_FULL_NAME = re.compile(r"^[А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]*(?:вич|вна|ична)$")


def _safe(value, maximum, *, multiline=False):
    if (not isinstance(value, str) or not 1 <= len(value) <= maximum
            or any(unicodedata.category(c).startswith("C") and not (multiline and c == "\n")
                   for c in value) or contains_sensitive_secret(value) or _CONTACT.search(value)):
        raise ValueError("Invalid manual note")
    return value.strip()


def _label(value, maximum):
    value = " ".join(_safe(value, maximum).replace("«", "").replace("»", "").replace('"', "").split())
    words = value.split()
    likely_person = len(words) == 2 and all(re.fullmatch(r"[А-ЯЁ][а-яё-]+", w) for w in words) and any(w.casefold() in _FIRST_NAMES for w in words)
    if (len(value) < 2 or not any(c.isalpha() for c in value)
            or value.casefold() in _FIRST_NAMES or _PERSON.match(value) or _FULL_NAME.match(value) or likely_person
            or not all(c.isalnum() or unicodedata.category(c).startswith("M") or c in " .,'’&+()-–—" for c in value)):
        raise ValueError("Invalid business label")
    return value


def validate_note(payload):
    observation = payload.get("observation")
    if not isinstance(observation, str) or observation not in OBSERVATIONS:
        raise ValueError("Invalid observation")
    draft = _safe(payload.get("draft"), 800, multiline=True)
    if len(draft) < 2:
        raise ValueError("Empty draft")
    return dict(name=_label(payload.get("name"), 100),
                category=_label(payload.get("category"), 80),
                observation=observation, draft=draft)


class CompanyNotebook:
    def __init__(self, path, *, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.is_symlink():
            raise ValueError("Invalid notebook storage path.")
        if not self.path.exists():
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(fd)
            except FileExistsError:
                pass
        with self._transaction() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS company_notes (
                    owner TEXT NOT NULL, id TEXT NOT NULL, digest TEXT NOT NULL,
                    created_at INTEGER NOT NULL, name TEXT NOT NULL, category TEXT NOT NULL,
                    observation TEXT NOT NULL, draft TEXT NOT NULL, delivery_state TEXT NOT NULL,
                    PRIMARY KEY(owner,id)
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS company_deleted (
                    owner TEXT NOT NULL, id TEXT NOT NULL, deleted_at INTEGER NOT NULL,
                    PRIMARY KEY(owner,id)
                )
            """)
            db.execute("UPDATE company_notes SET delivery_state='failed' WHERE delivery_state='sending'")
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
        db.execute("DELETE FROM company_notes WHERE created_at < ? AND delivery_state!='sending'",
                   (int(self.clock()) - RETENTION_SECONDS,))
        db.execute("DELETE FROM company_deleted WHERE deleted_at < ?",
                   (int(self.clock()) - RETENTION_SECONDS,))

    @staticmethod
    def _row(row):
        if row is None:
            return None
        return {k: row[k] for k in ("id", "name", "category", "observation", "draft")} | {
            "created_at": datetime.fromtimestamp(row["created_at"], timezone.utc).isoformat(),
            "delivery_state": "pending" if row["delivery_state"] == "sending" else row["delivery_state"],
        }

    def get(self, owner, identifier):
        with self._transaction() as db:
            self._purge(db)
            return self._row(db.execute("SELECT * FROM company_notes WHERE owner=? AND id=?",
                                        (str(owner), identifier)).fetchone())

    def list(self, owner):
        with self._transaction() as db:
            self._purge(db)
            return [self._row(row) for row in db.execute(
                "SELECT * FROM company_notes WHERE owner=? ORDER BY created_at DESC,rowid DESC LIMIT ?",
                (str(owner), MAX_COMPANIES)).fetchall()]

    def save(self, owner, identifier, payload, *, delivery_possible):
        note = validate_note(payload)
        digest = request_digest(note)
        owner = str(owner)
        with self._transaction() as db:
            self._purge(db)
            row = db.execute("SELECT * FROM company_notes WHERE owner=? AND id=?", (owner, identifier)).fetchone()
            if row:
                return ("duplicate", self._row(row)) if row["digest"] == digest else ("mismatch", None)
            if db.execute("SELECT 1 FROM company_deleted WHERE owner=? AND id=?", (owner, identifier)).fetchone():
                return "deleted", None
            active = db.execute("SELECT count(*) FROM company_notes WHERE owner=?", (owner,)).fetchone()[0]
            if active >= MAX_COMPANIES:
                return "limit", None
            deleted = db.execute("SELECT count(*) FROM company_deleted WHERE owner=?", (owner,)).fetchone()[0]
            if active + deleted >= MAX_COMPANY_IDENTIFIERS:
                return "identifier_limit", None
            # Identifiers are caller-generated once per explicit save; never create one
            # implicitly on retry, even if the previous response was lost.
            db.execute("INSERT INTO company_notes VALUES (?,?,?,?,?,?,?,?,?)", (
                owner, identifier, digest, int(self.clock()), note["name"], note["category"],
                note["observation"], note["draft"], "not_sent" if delivery_possible else "unavailable"))
            return "created", self._row(db.execute("SELECT * FROM company_notes WHERE owner=? AND id=?",
                                                   (owner, identifier)).fetchone())

    def delete(self, owner, identifier):
        """Remove only the selected owner's note; never mutate sent chat copies."""
        owner = str(owner)
        with self._transaction() as db:
            self._purge(db)
            row = db.execute("SELECT delivery_state FROM company_notes WHERE owner=? AND id=?",
                             (owner, identifier)).fetchone()
            if row is None:
                if db.execute("SELECT 1 FROM company_deleted WHERE owner=? AND id=?",
                              (owner, identifier)).fetchone():
                    return "deleted"
                return "missing"
            if row["delivery_state"] == "sending":
                return "pending"
            # Every saved active note reserved a slot in the total identifier
            # budget, so this tombstone cannot exceed that bound.
            db.execute("INSERT INTO company_deleted VALUES (?,?,?)",
                       (owner, identifier, int(self.clock())))
            db.execute("DELETE FROM company_notes WHERE owner=? AND id=?", (owner, identifier))
            return "deleted"

    def claim_delivery(self, owner, identifier):
        with self._transaction() as db:
            self._purge(db)
            return db.execute("UPDATE company_notes SET delivery_state='sending' WHERE owner=? AND id=? "
                              "AND delivery_state='not_sent'", (str(owner), identifier)).rowcount == 1

    def delivery_finished(self, owner, identifier, *, sent):
        with self._transaction() as db:
            db.execute("UPDATE company_notes SET delivery_state=? WHERE owner=? AND id=? AND delivery_state='sending'",
                       ("sent" if sent else "failed", str(owner), identifier))
