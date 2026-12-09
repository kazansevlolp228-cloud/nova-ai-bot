"""Small, confirmation-gated Windows actions for NOVA.

This module intentionally accepts only fixed action names. It never evaluates
model output as a command, starts a shell, or accepts executable paths/arguments.
"""

import os
import subprocess
from pathlib import Path


_ACTIONS = {
    "calculator": {"label": "Открыть Калькулятор", "exe": "calc.exe", "location": "system32"},
    "notepad": {"label": "Открыть Блокнот", "exe": "notepad.exe", "location": "system32"},
    "explorer": {"label": "Открыть Проводник", "exe": "explorer.exe", "location": "windows"},
    "paint": {"label": "Открыть Paint", "exe": "mspaint.exe", "location": "windowsapps"},
}

_ALIASES = {
    "открой калькулятор": "calculator",
    "запусти калькулятор": "calculator",
    "открой блокнот": "notepad",
    "запусти блокнот": "notepad",
    "открой проводник": "explorer",
    "запусти проводник": "explorer",
    "открой paint": "paint",
    "открой паинт": "paint",
    "запусти paint": "paint",
}


def action_from_text(text):
    """Return a fixed action key only for an exact, allow-listed request."""
    normalized = " ".join(str(text).strip().lower().split()).rstrip(".!?")
    action_key = _ALIASES.get(normalized)
    if not action_key:
        return None
    return {"key": action_key, "label": _ACTIONS[action_key]["label"]}


def execute_approved_action(action_key):
    """Run one fixed Windows application after an external confirmation step."""
    action = _ACTIONS.get(action_key)
    if action is None:
        return "Это действие отсутствует в разрешённом списке."
    if os.name != "nt":
        return "Управление приложениями доступно только на Windows-компьютере."

    windows_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    if action["location"] == "system32":
        executable = windows_root / "System32" / action["exe"]
    elif action["location"] == "windows":
        executable = windows_root / action["exe"]
    else:
        local_app_data = os.environ.get("LOCALAPPDATA")
        if not local_app_data:
            return f"Не удалось найти приложение: {action['label'].removeprefix('Открыть ')}."
        executable = Path(local_app_data) / "Microsoft" / "WindowsApps" / action["exe"]

    if not executable.is_file():
        return f"Приложение недоступно: {action['label'].removeprefix('Открыть ')}."

    try:
        subprocess.Popen([str(executable)], shell=False, close_fds=True)
    except OSError:
        return f"Не удалось открыть приложение: {action['label'].removeprefix('Открыть ')}."
    return f"Готово: {action['label'].removeprefix('Открыть ')} открыт."


def available_actions():
    return [item["label"] for item in _ACTIONS.values()]
