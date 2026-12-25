"""Honest, local replies for unsupported Telegram attachments.

Only attachment type metadata is inspected. No download, model call, storage,
transcription, or recognition occurs. Filenames are not echoed or logged.
"""
from pathlib import PurePath


_PRIVACY = "Вложение не скачивала и внешней модели не передавала."
_PHOTO = (
    "Распознавание фото пока не подключено (OCR). Если на изображении текст, "
    "скопируй его через функцию распознавания на телефоне, если она доступна, и пришли сообщением. "
    "Можно прислать PDF с текстовым слоем до 5 МБ; простое сохранение фото в PDF не поможет."
)
_VOICE = (
    "Расшифровка голосовых и аудио пока не подключена. "
    "Если Telegram или телефон показывает расшифровку, скопируй её сюда. "
    "Иначе напиши текст или основные фразы, с которыми нужна помощь."
)
_VIDEO = (
    "Пока не умею читать кадры или звук видео. "
    "Пришли текст, расшифровку либо опиши нужный момент обычным сообщением."
)
_DOCUMENT = (
    "Этот тип файла пока не читаю. Пришли нужный фрагмент обычным текстом "
    "или PDF с текстовым слоем до 5 МБ (не скан)."
)
_STICKER = "Стикеры и анимации пока не анализирую. Напиши словами, с чем помочь."


def _document_category(document):
    mime = str(getattr(document, "mime_type", "") or "").lower()
    # Extension is an advisory display hint only. Never open or trust this path.
    filename = str(getattr(document, "file_name", "") or "")[:512]
    try:
        suffix = PurePath(filename).suffix.lower()
    except (ValueError, TypeError):
        suffix = ""
    if mime.startswith("image/") or suffix in {".jpg", ".jpeg", ".png", ".webp", ".heic", ".bmp", ".tif", ".tiff"}:
        return "photo"
    if mime.startswith("audio/") or suffix in {".ogg", ".oga", ".mp3", ".wav", ".m4a", ".flac", ".aac", ".opus"}:
        return "voice"
    if mime.startswith("video/") or suffix in {".mp4", ".mov", ".webm", ".mkv", ".avi", ".3gp"}:
        return "video"
    return "document"


def unsupported_attachment_reply(message):
    """Return one type-specific explanation, or generic help for non-media."""
    document = getattr(message, "document", None)
    if getattr(message, "photo", None):
        kind = "photo"
    elif getattr(message, "voice", None) or getattr(message, "audio", None):
        kind = "voice"
    elif getattr(message, "video", None) or getattr(message, "video_note", None):
        kind = "video"
    elif getattr(message, "sticker", None) or getattr(message, "animation", None):
        kind = "sticker"
    elif document is not None:
        kind = _document_category(document)
    else:
        return "Отправь обычный текст или PDF с текстовым слоем до 5 МБ. Фото, сканы и голосовые пока не распознаю."

    return {"photo": _PHOTO, "voice": _VOICE, "video": _VIDEO,
            "document": _DOCUMENT, "sticker": _STICKER}[kind] + " " + _PRIVACY
