"""Build a real static page from facts provided in the site brief, without AI."""
import json
import re

from core.web_builder.hosted_page import render_site
from core.web_builder.themes import DEFAULT_THEME

_TITLE = re.compile(r'[«"]([^»"\r\n]{1,110})[»"]')
_TYPE = re.compile(r"\b(?:веб[- ]?сайт|сайт|лендинг|портфолио|интернет[- ]магазин)\b", re.I)
_FIELDS = re.compile(
    r"(?<![\w-])(?P<label>часы(?: работы)?|график(?: работы)?|режим работы|"
    r"меню|каталог|товары|услуги|адрес|телефон|контакты|галерея|работы|проекты|кейсы|этапы|"
    r"описание|о нас|слоган|подзаголовок|преимущества|цены)"
    r"(?:\s*[:=]\s*|(?<=часы)\s+(?=\d)|(?<=работы)\s+(?=\d))",
    re.I,
)
_HOURS = re.compile(r"(?<!\d)([01]?\d|2[0-3]):[0-5]\d\s*[-–—]\s*([01]?\d|2[0-3]):[0-5]\d(?!\d)")
_CLEAN_END = re.compile(
    r"(?:[.;]\s*|\s+)(?:это (?:вымышленный |проверочный )?тест\b|(?:без\s+)?вымышленн\w*\s+адрес\w*|"
    r"(?:и\s+)?(?:не\s+)?(?:выдумывай|придумывай)\b|(?:и\s+)?пришли\s+ZIP\b)",
    re.I,
)


def _tidy(value, limit):
    v = _CLEAN_END.split(value, maxsplit=1)[0].strip(" \t\r\n.;,–—")
    return " ".join(v.split())[:limit].rstrip()


def _menu_items(text):
    parts = re.split(r"\s*[,;]\s*|\s+и\s+(?!.*\sи\s)", text)
    vals = [p.strip(" ,.").strip() for p in parts if p.strip(" ,.")]
    return "\n".join("• " + p[:120] for p in vals[:15]) if len(vals) >= 2 else text


def make_page(brief, folder, theme=DEFAULT_THEME):
    fields = list(_FIELDS.finditer(brief))
    leading = brief[:fields[0].start()] if fields else brief
    name = _TITLE.search(leading)
    leading = _TYPE.split(leading, maxsplit=1)[-1].lstrip(" :,.-")
    leading = re.split(r"[.;\n]|\s+(?:и пришли|добавь|добавить|с меню|и покажи)\b",
                       leading, maxsplit=1, flags=re.I)[0].strip(" ,")
    title = name[1].strip() if name else _tidy(leading, 110)
    if not title:
        title = "Новый проект"
    else:
        title = title[:1].upper() + title[1:]
    sections = {}
    tagline = ""
    for i, match in enumerate(fields):
        value = _tidy(brief[match.end():fields[i+1].start() if i+1 < len(fields) else len(brief)], 900)
        value = re.split(r"(?:[.!?]\s+|;\s+)(?:добавь|сделай|пришли|используй|убери|без\s+(?:меню|навигации|анимации|3[dд])|на первом экране)\b", value,
                         maxsplit=1, flags=re.I)[0].strip(" .")
        if not value:
            continue
        label = match["label"].casefold()
        if label in {"описание", "слоган", "подзаголовок"}:
            tagline = tagline or value[:420]
            continue
        heading = ("Часы работы" if label.startswith(("часы", "график", "режим"))
                   else "Контакты" if label in {"телефон", "контакты"} else label.capitalize())
        if heading in {"Меню", "Услуги", "Товары", "Каталог"}:
            value = _menu_items(value)
        sections.setdefault(heading, value[:1050])
    if "Часы работы" not in sections and re.search(r"\b(?:часы|график|работает)\b", brief, re.I):
        hours = _HOURS.search(brief)
        if hours:
            sections["Часы работы"] = hours[0]
    coffee = bool(re.search(r"кофейн|кафе", brief, re.I))
    salon = bool(re.search(r"салон\w* красоты|парикмахер", brief, re.I))
    if not tagline:
        tagline = ("Меню и информация о кофейне." if coffee else
                   "Услуги и информация о салоне." if salon else "Информация о проекте.")
    if not sections:
        sections["О проекте"] = tagline
    if len(sections) == 1:
        if "О проекте" not in sections:
            sections["О проекте"] = tagline
        else:
            sections["Что известно"] = (
                "В описании не указаны часы работы, адрес и контакты."
                if coffee or salon else "Подробности не указаны в описании."
            )
    payload = {"title": title, "tagline": tagline,
               "sections": [{"heading": k, "body": v} for k, v in list(sections.items())[:5]]}
    return render_site(json.dumps(payload, ensure_ascii=False), folder, theme, brief=brief)
