"""Shared, secret-safe settings for local or hosted OpenAI-compatible models."""

import os
from urllib.parse import urlparse


MODEL_API_URL = os.getenv(
    "NOVA_MODEL_API_URL",
    "http://127.0.0.1:11434/v1/chat/completions",
).strip()
MODEL_NAME = os.getenv("NOVA_MODEL_NAME", "qwen3:8b-q4_K_M").strip()
MODEL_API_KEY = os.getenv("NOVA_MODEL_API_KEY", "").strip()
if not MODEL_NAME:
    raise ValueError("NOVA_MODEL_NAME не может быть пустым.")

_parsed_model_url = urlparse(MODEL_API_URL)
_is_loopback = _parsed_model_url.hostname in {"localhost", "127.0.0.1", "::1"}
if (
    not _parsed_model_url.hostname
    or _parsed_model_url.username
    or _parsed_model_url.password
    or _parsed_model_url.query
    or _parsed_model_url.fragment
    or not (
        _parsed_model_url.scheme == "https"
        or (_parsed_model_url.scheme == "http" and _is_loopback)
    )
):
    raise ValueError(
        "NOVA_MODEL_API_URL должен быть HTTPS-адресом без ключей в URL; "
        "для локального Ollama разрешён HTTP только на localhost."
    )

MODEL_IS_LOCAL = _is_loopback
MODEL_HOST = _parsed_model_url.hostname
ZVENO_KEY_MISSING = MODEL_HOST == "api.zveno.ai" and not MODEL_API_KEY
RUNNING_ON_BOTHOST = all(os.getenv(name) for name in ("BOT_ID", "USER_ID", "TEMPLATE"))


def model_connection_message():
    if MODEL_IS_LOCAL and RUNNING_ON_BOTHOST:
        return ("Бот на Bothost пытается обратиться к модели внутри контейнера. "
                "Проверь NOVA_MODEL_API_URL в настройках бота и примени изменения.")
    if MODEL_IS_LOCAL:
        return f"Не удалось подключиться к локальной модели {MODEL_NAME}. Проверь, запущен ли её сервер."
    return f"Не удалось установить соединение с {MODEL_HOST}. Попробуй ещё раз через минуту."


MODEL_API_HEADERS = (
    {"Authorization": f"Bearer {MODEL_API_KEY}"}
    if MODEL_API_KEY
    else {}
)

try:
    MODEL_TIMEOUT_SECONDS = min(
        300.0,
        max(10.0, float(os.getenv("NOVA_MODEL_TIMEOUT_SECONDS", "120"))),
    )
except (TypeError, ValueError):
    MODEL_TIMEOUT_SECONDS = 120.0

_truthy = {"1", "true", "yes", "on", "да"}
SEND_PERSONAL_CONTEXT_TO_MODEL = os.getenv(
    "NOVA_SEND_PERSONAL_CONTEXT_TO_MODEL",
    "true" if MODEL_IS_LOCAL else "false",
).strip().lower() in _truthy

