"""Bounded filename search and confirmation-ready text notes for NOVA projects."""

import re
import os
from pathlib import Path
from memory.database import DATA_DIR


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_WORKSPACE_ROOT = PROJECT_ROOT / "projects" / "nova_workspace"
_configured_workspace = os.getenv("NOVA_WORKSPACE_ROOT", "").strip()
if _configured_workspace:
    WORKSPACE_ROOT = Path(_configured_workspace).expanduser()
    if not WORKSPACE_ROOT.is_absolute():
        WORKSPACE_ROOT = DATA_DIR / WORKSPACE_ROOT
else:
    WORKSPACE_ROOT = DEFAULT_WORKSPACE_ROOT
MAX_NOTE_LENGTH = 1500
_FILENAME_PATTERN = re.compile(r"[\w][\w .-]{0,75}\.txt", re.IGNORECASE)
_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_SKIP_DIRS = {".git", ".venv", "venv", "models", "backups", "__pycache__"}
_SKIP_SUFFIXES = {
    ".db", ".sqlite", ".sqlite3", ".pem", ".key", ".p12", ".pfx",
    ".token", ".secret", ".log", ".pyc", ".bak",
}
MAX_SEARCHED_FILES = 20000


def find_project_files(query, limit=10):
    """Search filenames under projects/ without opening file contents."""
    query = " ".join(str(query).split())
    if not query:
        raise ValueError("Напиши часть имени файла для поиска.")
    if len(query) > 100 or any(char in query for char in ("/", "\\", ":", "\0")):
        raise ValueError("Для поиска укажи только имя или часть имени файла.")

    project_root = Path(__file__).resolve().parents[1]
    projects_dir = project_root / "projects"
    if projects_dir.resolve() != projects_dir:
        raise ValueError("Папка проектов NOVA перенаправлена; поиск остановлен.")
    if not projects_dir.is_dir():
        return []

    needle = query.casefold()
    max_results = max(1, min(int(limit), 10))
    results = []
    scanned = 0
    for current, directories, filenames in os.walk(projects_dir, topdown=True, followlinks=False):
        current_path = Path(current)
        directories[:] = sorted(
            name for name in directories
            if not name.startswith(".")
            and name.casefold() not in _SKIP_DIRS
            and not (current_path / name).is_symlink()
        )
        for filename in sorted(filenames, key=str.casefold):
            scanned += 1
            if scanned > MAX_SEARCHED_FILES:
                return results
            path = current_path / filename
            if filename.startswith(".") or path.is_symlink() or path.suffix.casefold() in _SKIP_SUFFIXES:
                continue
            if needle in filename.casefold():
                results.append(path.relative_to(projects_dir).as_posix())
                if len(results) >= max_results:
                    return results
    return results


def parse_note_request(text):
    """Parse an explicit command; return None for all other messages."""
    match = re.fullmatch(
        r"\s*создай заметку\s+([^:/\\\r\n]+\.txt)\s*:\s*([\s\S]+?)\s*",
        str(text),
        flags=re.IGNORECASE,
    )
    if not match:
        return None

    filename = match.group(1).strip()
    content = match.group(2).strip()
    if (
        not _FILENAME_PATTERN.fullmatch(filename)
        or filename.endswith((".", " "))
        or Path(filename).stem.rstrip(" .").upper() in _RESERVED_NAMES
    ):
        return {"error": "Имя файла должно быть простым названием и оканчиваться на .txt."}
    if not content:
        return {"error": "Добавь текст заметки после двоеточия."}
    if len(content) > MAX_NOTE_LENGTH:
        return {"error": f"Заметка слишком длинная. Максимум — {MAX_NOTE_LENGTH} символов."}

    return {"filename": filename, "content": content}


def create_workspace_text_file(filename, content):
    """Create a new UTF-8 text file without overwriting an existing file."""
    request = parse_note_request(f"создай заметку {filename}: {content}")
    if not request or "error" in request:
        return request.get("error", "Не удалось проверить имя заметки.") if request else "Некорректная заметка."

    project_root = Path(__file__).resolve().parents[1]
    projects_dir = project_root / "projects"
    if projects_dir.resolve() != projects_dir:
        return "Папка проектов NOVA перенаправлена; заметка не создана."

    allowed_roots = {
        projects_dir / "nova_workspace",
        DATA_DIR / "nova_workspace",
    }
    if WORKSPACE_ROOT not in allowed_roots:
        return "Рабочая папка NOVA не совпадает с разрешённым местом; заметка не создана."

    root = WORKSPACE_ROOT
    root.mkdir(parents=True, exist_ok=True)
    if root.resolve() != root:
        return "Рабочая папка NOVA перенаправлена; заметка не создана."

    destination = root / request["filename"]
    try:
        destination.resolve(strict=False).relative_to(root)
    except ValueError:
        return "Можно создавать заметки только в папке NOVA."

    try:
        with destination.open("x", encoding="utf-8", newline="\n") as note:
            note.write(request["content"])
    except FileExistsError:
        return f"Файл {request['filename']} уже существует. NOVA его не перезаписывала."
    except OSError:
        return "Не удалось создать заметку в рабочей папке NOVA."

    return f"Заметка создана: projects/nova_workspace/{request['filename']}"
