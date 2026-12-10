import re
import logging

import httpx
from html import escape
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from core.web_builder.builder import NovaWebBuilder
from core.model_config import ZVENO_KEY_MISSING
from core.web_builder.offline_brief import make_page
from core.web_builder.themes import resolve_theme

logger = logging.getLogger(__name__)


SITE_COMMAND = re.compile(
    r"^(?:пожалуйста[, ]+)?(?:создай|сделай|сгенерируй|собери|разработай|напиши|сверстай)"
    r"\s+(?:(?:мне|нам|простой|новый|современный|адаптивный|красивый|премиальный)\s+)*"
    r"(?:веб[- ]?сайт|сайт|лендинг|интернет[- ]магазин|портфолио)\b", re.I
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
    return None


def starter_page(prompt, kind):
    quoted_name = re.search(r'[«"]([^»"]{1,90})[»"]', prompt)
    if quoted_name:
        title = quoted_name[1]
    else:
        subject = SITE_COMMAND.sub("", prompt).strip(" .,:—-")
        title = re.sub(r"^для\s+", "", subject, flags=re.I).splitlines()[0][:90] if subject else kind
    sections = {
        "Интернет-магазин": ("Каталог", "Доставка", "Контакты"),
        "Портфолио": ("Работы", "Обо мне", "Контакты"),
        "Блог или медиа": ("Публикации", "Темы", "Об авторе"),
    }.get(kind, ("О проекте", "Предложения", "Контакты"))
    links = " ".join(f'<a href="#s{i}">{name}</a>' for i, name in enumerate(sections))
    cards = "".join(
        f'<section id="s{i}"><h2>{name}</h2><p>Добавьте содержание раздела «{name}».</p></section>'
        for i, name in enumerate(sections)
    )
    return f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title><style>
*{{box-sizing:border-box}}html{{scroll-padding-top:2rem}}body{{margin:0;background:#f8f6f1;color:#182722;font:1rem/1.6 system-ui,sans-serif}}
header,main,footer{{width:min(94%,64rem);margin:auto}}nav{{display:flex;flex-wrap:wrap;gap:1.4rem;padding:1.4rem 0}}
a{{color:#205847}}h1{{line-height:1.04;font-size:clamp(2.4rem,8vw,5.5rem);margin:.3em 0;overflow-wrap:anywhere}}
article{{padding:clamp(1.5rem,5vw,4rem);background:#dcebdd;border-radius:1.4rem}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,14rem),1fr));gap:1rem;margin:1rem 0}}
section{{background:white;border-radius:1rem;padding:1.3rem}}footer{{padding:1rem 0;color:#43594f}}
</style></head><body><header><nav>{links}</nav></header><main><article><small>{escape(kind)}</small>
<h1>{escape(title)}</h1><p>{escape(prompt)}</p><a href="#s0">{sections[0]} ↓</a></article>
<div class="cards">{cards}</div></main><footer>Черновик для редактирования · NOVA</footer></body></html>"""


def _build_with_model(prompt):
    if ZVENO_KEY_MISSING:
        raise RuntimeError("ИИ-провайдер не настроен: сайт нельзя сгенерировать без модели.")
    archive = BytesIO()
    with TemporaryDirectory(prefix="nova-site-") as directory:
        builder = NovaWebBuilder(directory)
        result = builder.create_site(prompt, return_folder=True)
        if not isinstance(result, Path):
            detail = str(result).strip() if result else "модель вернула пустой результат"
            raise RuntimeError(f"Модель не создала файлы сайта: {detail[:280]}")
        with ZipFile(archive, "w", ZIP_DEFLATED) as package:
            for name in ("index.html", "style.css", "script.js"):
                path = result / name
                if path.is_file():
                    package.write(path, name)
            if not (result / "index.html").is_file():
                raise RuntimeError("Модель не создала index.html; архив не отправлен.")
            caption = "Сайт создан по согласованному описанию. Распакуй архив и открой index.html."
    return archive.getvalue(), caption

_STYLE_CLAUSE = re.compile(
    r"(?<![\w\[])стиль\s*:\s*(studio|editorial|minimal|dark|студийный|журнальный|"
    r"минималистичный|тёмный|темный)(?=\s*[.;\n]|\s*$)\s*[.;]?", re.I
)
_FIELDS_WORTH_PUBLISHING = re.compile(
    r"\b(?:меню|каталог|товары|услуги|адрес|телефон|контакты|"
    r"часы(?: работы)?|график(?: работы)?|описание|о нас|слоган|цены)\s*:\s*[^\s;.,]", re.I
)


def _styled_brief(prompt):
    group = _STYLE_CLAUSE.search(prompt)
    original, theme = resolve_theme(prompt)
    if original != prompt.strip():
        return original, theme
    if group:
        clean = (prompt[:group.start()] + prompt[group.end():]).strip()
        return resolve_theme(clean + " [стиль: " + group[1] + "]")
    if re.search(r"кофейн|кафе|ресторан|салон красоты|фотограф", original, re.I):
        return resolve_theme(original + " [стиль: editorial]")
    if re.search(r"гаджет|компьютер|электроник|кибер|игров", original, re.I):
        return resolve_theme(original + " [стиль: dark]")
    return original, theme


def build_attachment(prompt):
    try:
        return _build_with_model(prompt)
    except (RuntimeError, ValueError, httpx.HTTPError) as error:
        logger.warning("NOVA site model path fell back: %s", type(error).__name__)
        brief, theme = _styled_brief(prompt)
        # A brief with no substantive fields is not a finished site.
        if not _FIELDS_WORTH_PUBLISHING.search(brief):
            raise RuntimeError("Укажи меню, услуги, часы, адрес или описание проекта.") from None
        archive = BytesIO()
        with TemporaryDirectory(prefix="nova-static-site-") as directory:
            result = make_page(brief, directory, theme)
            with ZipFile(archive, "w", ZIP_DEFLATED) as package:
                for name in ("index.html", "style.css"):
                    package.write(result / name, name)
        return archive.getvalue(), (
            "Сайт собран без ИИ из твоих данных: модель сейчас недоступна. "
            "Распакуй архив и открой index.html."
        )
