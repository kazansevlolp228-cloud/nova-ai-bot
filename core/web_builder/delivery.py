import re
import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from core.web_builder.builder import NovaWebBuilder
from core.model_config import ZVENO_KEY_MISSING


# Match an explicit build request at the start. Only bounded, known modifiers
# may precede the site noun: do not mistake "создай текст о сайте" or a question
# for a paid generation request. The complete original brief is preserved.
_BUILD_START = (
    r"(?:создай|сделай|сгенерируй|собери|разработай|напиши|сверстай|"
    r"давай\s+(?:создадим|сделаем|разработаем)|"
    r"(?:(?:мне|нам)\s+)?(?:нужно|надо|хочу)\s+(?:создать|сделать|собрать|разработать|сгенерировать|сверстать)|"
    r"(?:(?:мне|нам)\s+)?(?:хочу|нужен|нужна|нужно))"
)
_SITE_MODIFIER = (
    r"(?:мне|нам|для\s+(?:меня|нас)|пожалуйста|с\s+нуля|"
    r"полностью|очень|максимально|и|"
    r"не\s+(?:шаблонный|типовой)|"
    r"простой|новый|современный|адаптивный|красивый|премиальный|уникальный|"
    r"тестовый|пробный|демонстрационный|демо|"
    r"одностраничный|многостраничный|полноценный|рабочий|готовый|"
    r"продающий|корпоративный|персональный|экспериментальный|реальный|интерактивный|"
    r"минималистичный|необычный|светлый|т[её]мный|русскоязычный|настоящий|"
    r"визитный|собственный|мобильный)"
)
_SITE_NOUN = r"(?:веб[- ]?сайт|сайт|лендинг|интернет[- ]магазин|портфолио)"
SITE_COMMAND = re.compile(
    r"^(?:пожалуйста[, ]+)?" + _BUILD_START + r"[,\s]+"
    + r"(?:" + _SITE_MODIFIER + r"[,\s]+){0,8}" + _SITE_NOUN + r"\b",
    re.I,
)
# Russian requests often put the customer's niche/name before the object:
# «Сделай для мастерской Вектор сайт». Only an explicit build verb + «для»
# + a bounded recipient phrase qualifies; other deliverables stay in chat.
SITE_TARGET_COMMAND = re.compile(
    r"^(?:пожалуйста[, ]+)?" + _BUILD_START + r"[,\s]+"
    + r"(?:" + _SITE_MODIFIER + r"[,\s]+){0,4}для\s+"
    + r"(?P<target>(?:[\w«\"'][\w«»\"'&-]{0,40}\s+){1,8}?)"
    + r"(?:" + _SITE_MODIFIER + r"[,\s]+){0,5}" + _SITE_NOUN + r"\b(?![-–])",
    re.I,
)
_TARGET_OTHER_TASK = re.compile(
    r"(?<!\w)(?:не|текст\w*|описани\w*|пост\w*|промпт\w*|план\w*|"
    r"макет\w*|дизайн\w*|сценари\w*|логотип\w*|стать\w*|реклам\w*|"
    r"структур\w*|презентаци\w*|ссылк\w*|бот\w*|зада\w*|"
    r"аудит\w*|анализ\w*|обзор\w*|инструкци\w*|список|"
    r"задани\w*|о|об|про|как|на|для)(?!\w)", re.I,
)
APP_PREFIXES = (
    "Помоги придумать и спланировать сайт. Сначала уточни цель и аудиторию:",
    "Помоги продумать веб-сайт под мою задачу. Сначала задай один вопрос:",
    "Помоги придумать структуру лендинга для этой идеи:",
)


def site_request(text, from_app=False):
    text = text.strip()
    if re.match(r"^/site(?:\s|$)", text, re.I):
        return text[5:].strip()
    if from_app:
        for prefix in APP_PREFIXES:
            if text.casefold().startswith(prefix.casefold()):
                return text[len(prefix):].strip()
    if SITE_COMMAND.match(text):
        return text
    target = SITE_TARGET_COMMAND.match(text)
    if target and not _TARGET_OTHER_TASK.search(target.group("target")):
        return text
    return None


def build_attachment(prompt):
    if ZVENO_KEY_MISSING:
        raise RuntimeError("ИИ-провайдер не настроен: сайт нельзя сгенерировать без модели.")
    archive = BytesIO()
    with TemporaryDirectory(prefix="nova-site-") as directory:
        builder = NovaWebBuilder(directory)
        result = builder.create_site(prompt, return_folder=True)
        if not isinstance(result, Path):
            detail = str(result).strip() if result else "модель вернула пустой результат"
            raise RuntimeError(f"Модель не создала файлы сайта: {detail[:280]}")
        names = ("index.html", "style.css", "script.js")
        if not all((result / name).is_file() and (result / name).stat().st_size for name in names):
            raise RuntimeError("Модель не создала все три файла сайта; архив не отправлен.")
        with ZipFile(archive, "w", ZIP_DEFLATED) as package:
            for name in names:
                package.write(result / name, name)
        report_note = ""
        report_path = result / "quality_report.json"
        if report_path.is_file():
            try:
                report = json.loads(report_path.read_text(encoding="utf-8"))
                warnings = report.get("warnings", [])
                if isinstance(warnings, list) and warnings:
                    report_note = f" Статические замечания: {len(warnings)} (проверь адаптивность и доступность вручную)."
            except (OSError, ValueError, TypeError, AttributeError):
                report_note = " Подробности статической проверки недоступны."
        caption = (
            "Сайт сгенерирован по согласованному описанию. "
            "Проведена статическая проверка файлов; внешний вид и функции в браузере не проверены."
            + report_note + " Распакуй архив и открой index.html."
        )
    return archive.getvalue(), caption
