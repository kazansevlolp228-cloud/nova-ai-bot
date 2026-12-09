import sqlite3
from memory.database import DB

MAX_TITLE_LENGTH = 300


def _owner(user_id):
    if user_id is None:
        raise ValueError("Личные задачи доступны только в личном чате с NOVA.")
    return str(user_id)


class NovaTaskManager:

    def __init__(self):
        DB.parent.mkdir(parents=True, exist_ok=True)

        with sqlite3.connect(DB, timeout=5) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS nova_tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'В работе',
                    user_id TEXT NOT NULL DEFAULT ''
                )
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(nova_tasks)")}
            if "user_id" not in columns:
                db.execute("ALTER TABLE nova_tasks ADD COLUMN user_id TEXT NOT NULL DEFAULT ''")
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_nova_tasks_user_id_id "
                "ON nova_tasks(user_id, id DESC)"
            )

    def add(self, title, user_id=None):
        title = " ".join(str(title).split())

        if not title:
            return "Укажи название задачи."
        if len(title) > MAX_TITLE_LENGTH:
            return f"Название задачи слишком длинное. Максимум — {MAX_TITLE_LENGTH} символов."

        try:
            owner = _owner(user_id)
        except ValueError as error:
            return str(error)

        with sqlite3.connect(DB, timeout=5) as db:
            cursor = db.execute(
                "INSERT INTO nova_tasks (title, user_id) VALUES (?, ?)",
                (title, owner)
            )
            task_id = cursor.lastrowid

        return f"Задача #{task_id} добавлена: {title}"

    def list_tasks(self, user_id=None):
        try:
            owner = _owner(user_id)
        except ValueError as error:
            return str(error)

        with sqlite3.connect(DB, timeout=5) as db:
            tasks = db.execute(
                "SELECT id, title, status FROM nova_tasks "
                "WHERE user_id = ? ORDER BY id DESC LIMIT 50",
                (owner,),
            ).fetchall()

        if not tasks:
            return "📋 Список задач пуст."

        lines = ["📋 ЗАДАЧИ NOVA", ""]
        for task in tasks:
            line = f"#{task[0]} — {task[1]} [{task[2]}]"
            if sum(map(len, lines)) + len(lines) + len(line) > 3500:
                lines.append("… Список сокращён. Выполненные задачи не удалены.")
                break
            lines.append(line)
        return "\n".join(lines)

    def complete(self, task_id, user_id=None):
        try:
            owner = _owner(user_id)
        except ValueError as error:
            return str(error)

        with sqlite3.connect(DB, timeout=5) as db:
            cursor = db.execute(
                "UPDATE nova_tasks SET status = 'Выполнена' "
                "WHERE id = ? AND user_id = ?",
                (task_id, owner),
            )

        if cursor.rowcount == 0:
            return f"Задача #{task_id} не найдена."

        return f"✅ Задача #{task_id} выполнена!"
