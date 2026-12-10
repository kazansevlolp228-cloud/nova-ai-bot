import re
from html import escape
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from core.web_builder.builder import NovaWebBuilder
from core.model_config import ZVENO_KEY_MISSING
from core.web_builder.offline_catalog import catalog_page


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


def build_attachment(prompt):
    archive = BytesIO()
    with TemporaryDirectory(prefix="nova-site-") as directory:
        builder = NovaWebBuilder(directory)
        result = None if ZVENO_KEY_MISSING else builder.create_site(prompt, return_folder=True)
        with ZipFile(archive, "w", ZIP_DEFLATED) as package:
            if isinstance(result, Path):
                for name in ("index.html", "style.css", "script.js"):
                    package.write(result / name, name)
                caption = "Сайт готов. Распакуй архив и открой index.html в браузере."
            else:
                kind, _ = builder.detect_site_type(prompt)
                catalog = catalog_page(prompt, kind)
                package.writestr("index.html", catalog or starter_page(prompt, kind))
                reason = "Ключ ZvenoAI ещё не подключён." if ZVENO_KEY_MISSING else "ИИ не завершил генерацию."
                caption = f"{reason} Сайт собран по шаблону. Распакуй ZIP и открой index.html."
    return archive.getvalue(), caption
