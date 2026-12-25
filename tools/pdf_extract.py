"""Bounded local extraction, isolated process; no model, persistence or network."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unicodedata

MAX_BYTES = 5 * 1024 * 1024
MAX_PAGES = 10
MAX_CHARS = 12_000
# JSON escapes a supplementary Unicode character into two six-byte surrogates.
# Bound the worker payload without incorrectly rejecting an otherwise valid document.
MAX_WORKER_BYTES = 12 * MAX_CHARS + 4096
TIMEOUT = 15


class PdfInputError(ValueError):
    """User-safe, fixed error message."""


class BoundedPdfBuffer(io.BytesIO):
    def write(self, data):
        if self.tell() + len(data) > MAX_BYTES:
            raise PdfInputError("PDF больше 5 МБ.")
        return super().write(data)


_MESSAGES = {
    "encrypted": "PDF защищён паролем. Сними защиту самостоятельно, если имеешь право, и отправь копию.",
    "invalid": "Не удалось прочитать PDF. Проверь, что это корректный PDF-файл.",
    "empty": "В просмотренных страницах нет извлекаемого текста. Вероятно, это скан или фото. OCR пока не подключён.",
    "unavailable": "Локальный обработчик PDF недоступен. Обнови зависимости и попробуй позже.",
    "limited": "PDF требует слишком много памяти или времени. Попробуй разделить документ на небольшие части.",
}


def extract_pdf_text(data: bytes) -> dict:
    if not isinstance(data, bytes) or not 1 <= len(data) <= MAX_BYTES:
        raise PdfInputError("Пришли PDF размером до 5 МБ.")
    if not data.startswith(b"%PDF-"):
        raise PdfInputError(_MESSAGES["invalid"])
    # Hard memory/CPU caps require POSIX; do not silently run an unbounded
    # extraction on unsupported platforms.
    if os.name != "posix":
        raise PdfInputError("Безопасный обработчик PDF доступен на Linux-хостинге NOVA.")
    env = {"LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
    try:
        completed = subprocess.run(
            [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--worker"],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=TIMEOUT, check=False, env=env,
        )
        if completed.returncode != 0 or len(completed.stdout) > MAX_WORKER_BYTES:
            raise PdfInputError(_MESSAGES["limited"])
        result = json.loads(completed.stdout)
    except subprocess.TimeoutExpired:
        raise PdfInputError(_MESSAGES["limited"]) from None
    except (OSError, ValueError, UnicodeError) as exc:
        if isinstance(exc, PdfInputError):
            raise
        raise PdfInputError(_MESSAGES["unavailable"]) from None
    if not isinstance(result, dict):
        raise PdfInputError(_MESSAGES["invalid"])
    if "error" in result:
        code = result["error"]
        raise PdfInputError(_MESSAGES.get(code, _MESSAGES["invalid"]) if isinstance(code, str) else _MESSAGES["invalid"])
    text = result.get("text")
    total = result.get("total_pages")
    processed = result.get("processed_pages")
    empty = result.get("empty_pages")
    truncated = result.get("truncated")
    # Never allow malformed worker metadata to break a private Telegram handler
    # or imply that more pages were actually read.
    if (not isinstance(text, str) or not text.strip() or len(text) > MAX_CHARS
            or type(total) is not int or type(processed) is not int or type(empty) is not int
            or type(truncated) is not bool
            or not 1 <= processed <= min(total, MAX_PAGES)
            or not 0 <= empty < processed
            or (processed < total and not truncated)):
        raise PdfInputError(_MESSAGES["invalid"])
    try:
        text.encode("utf-8")
    except UnicodeError:
        raise PdfInputError(_MESSAGES["invalid"]) from None
    return {"text": text, "total_pages": total, "processed_pages": processed,
            "empty_pages": empty, "truncated": truncated}


def _worker():
    try:
        import resource
        # Set limits before importing or parsing the PDF package.
        resource.setrlimit(resource.RLIMIT_AS, (384*1024*1024, 384*1024*1024))
        resource.setrlimit(resource.RLIMIT_CPU, (8, 10))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ImportError, OSError, ValueError):
        return {"error":"unavailable"}
    try:
        import logging
        logging.disable(logging.CRITICAL)
        from pypdf import PdfReader
    except ImportError:
        return {"error":"unavailable"}
    try:
        data = sys.stdin.buffer.read(MAX_BYTES + 1)
        if not 1 <= len(data) <= MAX_BYTES or not data.startswith(b"%PDF-"):
            return {"error":"invalid"}
        reader = PdfReader(io.BytesIO(data), strict=True)
        if reader.is_encrypted:
            return {"error":"encrypted"}
        total = len(reader.pages)
        pages = []
        used = 0
        processed = 0
        truncated = total > MAX_PAGES
        empty_pages = 0
        for index in range(min(total, MAX_PAGES)):
            raw = reader.pages[index].extract_text() or ""
            processed += 1
            text = "".join(ch for ch in raw if ch in "\n\t" or unicodedata.category(ch)[0] != "C").strip()
            if not text:
                empty_pages += 1
                continue
            block = f"Страница {index+1}\n{text}"
            available = MAX_CHARS - used - (2 if pages else 0)
            if available <= 0:
                truncated = True
                break
            if len(block) > available:
                block = block[:available].rstrip()
                truncated = True
            pages.append(block)
            used += len(block) + (2 if len(pages)>1 else 0)
            if used >= MAX_CHARS:
                truncated = truncated or index+1<total
                break
        if not pages:
            return {"error":"empty"}
        return {"text":"\n\n".join(pages),"total_pages":total,"processed_pages":processed,
                "empty_pages":empty_pages,"truncated":truncated}
    except MemoryError:
        return {"error":"limited"}
    except Exception:
        return {"error":"invalid"}


if __name__ == "__main__" and sys.argv[1:] == ["--worker"]:
    # No raw parser exceptions or document content are logged.
    print(json.dumps(_worker(), ensure_ascii=True))
