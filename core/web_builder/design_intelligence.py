"""Prompt-first art direction: explicit requirements, never category templates."""
from dataclasses import dataclass
import re


_REVISION = re.compile(r"\n\s*Правка к описанию:\s*", re.I)
_HEX = re.compile(r"(?<![\w#])#(?:[\da-f]{6}|[\da-f]{3})(?![\da-f])", re.I)
_LANG = {
    "ru": r"русск(?:ий|ом)|russian|ru",
    "en": r"английск(?:ий|ом)|english|en",
    "de": r"немецк(?:ий|ом)|german|de",
    "fr": r"французск(?:ий|ом)|french|fr",
    "es": r"испанск(?:ий|ом)|spanish|es",
}
_LANG_CUES = re.compile(
    r"(?:(?:весь\s+)?(?:сайт|контент|текст\w*|интерфейс|страниц[аыу])\s+на\s+"
    r"|(?:язык\w*|language)\s*[:=]\s*|(?:all\s+)?(?:content|copy|website)\s+in\s+)"
    r"([^.;!?\n]{1,90})", re.I
)
_COLOR_CUES = re.compile(r"палитр|цвет|фон|акцент|контраст|текст|графит|белый|чёрный|черный|оттен|background|color|colour", re.I)
_NEG = re.compile(r"(?:\bбез\s+|\bне\s+(?:использу\w*|нуж\w*|добав\w*|дела\w*)|\bзапрет\w*|\bavoid\b|\bno\b|\bnot\b)", re.I)
_HINTS = (
    ("Палитра и типографика", re.compile(r"цвет|палитр|фон|шрифт|типограф|контраст|акцент|т[её]мн|светл|rgb\(|#[\da-f]{3}|font|color|colour", re.I)),
    ("Композиция и разделы", re.compile(r"блок|раздел|секци|располож|сетк|первый экран|hero|подвал|шапк|галере|меню|layout|section|header", re.I)),
    ("Текст, язык и тон", re.compile(r"язык|на английском|на русском|текст|заголов|подпись|тон|слоган|названи|кнопк|copy|title|language", re.I)),
    ("Функции и ограничения", re.compile(r"калькулятор|форма|корзин|запис|анимац|переход|мобил|адапт|доступн|клавиат|(?:^|\s)без\s|не\s+(?:использ|добав|нужн)|booking|responsive|mobile", re.I)),
)


def _clauses(prompt):
    # Keep clauses, not just keywords: the polarity of "без карточек" matters.
    return [s.strip() for s in re.split(r"\n+|(?<=[.!?;])\s+", prompt) if s.strip()]


def normalize_hex(value):
    value = value.lower()
    return "#" + "".join(c * 2 for c in value[1:]) if len(value) == 4 else value


@dataclass(frozen=True)
class DesignContract:
    lang: str = ""
    colors: tuple[str, ...] = ()


_LANG_CHANGE = re.compile(r"язык|билингв|двуязыч|multi[- ]?language|bilingual|(?:на|и)\s+двух языках|перевед\w*|перевод|locali[sz]", re.I)
_COLOR_CHANGE = re.compile(r"(?<!\w)(?:палитр\w*|цвет\w*|фон\w*|акцент\w*|контраст\w*|оттен\w*|background|color|colour|palette)(?!\w)", re.I)


def _contract_segment(latest: str) -> DesignContract:
    """Extract explicit constraints from a single brief or revision."""
    languages = set()
    for match in _LANG_CUES.finditer(latest):
        phrase = match[1]
        for code, pattern in _LANG.items():
            if re.search(r"(?<![\w-])(?:" + pattern + r")(?![\w-])", phrase, re.I):
                languages.add(code)
    if not languages:
        for code, pattern in _LANG.items():
            if re.search(r"(?:^|[.!?;\n]\s*)(?:сделай|пиши|напиши|всё|все|создай|переведи)\s+на\s+(?:" + pattern + r")(?:\s*языке)?(?=[.!?;,\s]|$)", latest, re.I):
                languages.add(code)
    if len(languages) != 1 or re.search(r"двуязыч|билингв|переключател\w* язык|multi[- ]?language|bilingual|(?:на|и)\s+двух языках", latest, re.I):
        languages.clear()  # multilingual or ambiguous
    if re.search(r"\b(?:вместо|замен\w*)\b", latest, re.I):
        colors = ()
    else:
        colors = tuple(dict.fromkeys(
            normalize_hex(m.group()) for clause in _clauses(latest)
            if _COLOR_CUES.search(clause) and not _NEG.search(clause)
            for m in _HEX.finditer(clause)
        ))[:8]
    return DesignContract(next(iter(languages), ""), colors)


def extract_contract(prompt: str) -> DesignContract:
    """Preserve unchanged explicit language/palette requests across revisions.

    A later revision only supersedes the part it actually addresses. If a
    revision explicitly changes a language or palette but is ambiguous, drop
    the old machine-check for that aspect rather than failing a valid edit.
    The complete original brief is still sent to every generation stage.
    """
    first, *revisions = _REVISION.split(prompt)
    contract = _contract_segment(first)
    for revision in revisions:
        new = _contract_segment(revision)
        language_changed = bool(new.lang or _LANG_CUES.search(revision) or _LANG_CHANGE.search(revision))
        palette_changed = bool(new.colors or _HEX.search(revision) or _COLOR_CHANGE.search(revision))
        contract = DesignContract(new.lang if language_changed else contract.lang,
                                  new.colors if palette_changed else contract.colors)
    return contract


class NovaDesignIntelligence:
    def create_brief(self, site_type, prompt):
        # site_type retained for compatibility; no fixed profiles or default palette.
        contract = extract_contract(prompt)
        evidence = []
        for label, rule in _HINTS:
            clauses = [line[:180] for line in _clauses(prompt) if rule.search(line)][:3]
            if clauses:
                evidence.append(label + ": " + " | ".join(clauses))
        facts = "\n".join(evidence) if evidence else "Конкретные параметры не заданы — опирайся на задачу."
        checks = []
        if contract.lang:
            checks.append(f"Явно заданный основной язык HTML: {contract.lang}.")
        if contract.colors:
            checks.append("Явно заданные HEX-цвета в действующих стилях: " + ", ".join(contract.colors) + ".")
        check_text = "\n".join(checks) or "Неоднозначные требования не превращай в обязательные по одному ключевому слову."
        return f"""ЗАПРОС ПОЛЬЗОВАТЕЛЯ (приоритет над любой общей рекомендацией):
{prompt}

ВЫДЕЛЕННЫЕ ИЗ ЗАПРОСА ФРАГМЕНТЫ (подсказки, не замена исходного текста):
{facts}
ПРОВЕРЯЕМЫЕ ОГРАНИЧЕНИЯ:
{check_text}

АРТ-ДИРЕКЦИЯ:
- Последняя явная правка отменяет прежнее конфликтующее требование; остальное сохрани.
- Сначала мысленно определи конкретное назначение, аудиторию и нужное посетителю действие. Выбери композицию и визуальную иерархию для этого запроса, а не для категории.
- Сохрани явно заданные цвета, порядок и число разделов, язык, стиль, тексты, формы и запреты. При неизвестных фактах оставляй честные, обозначенные пользователю пропуски.
- Если описание короткое, самостоятельно выбери обоснованные масштаб типографики, композицию, палитру и функции. Не подставляй универсальное меню/hero/три карточки, градиенты или бейджи.
- Секции должны иметь разный ритм там, где это уместно, и содержать только нужную посетителю информацию. На узком экране меняй композицию, а не просто уменьшай десктоп.
- Не придумывай реальные отзывы, цены, стаж, адреса, бренды или контакты. Не обещай подтверждённую запись или отправку форм.
- Укажи фактический язык видимого текста в html lang. Сделай понятные названия кнопок, alt, label, клавиатурный фокус, контраст, уменьшенное движение и гибкие размеры без горизонтальной прокрутки.
- ZIP — автономная статическая демоверсия. Не подключай аналитику, внешние скрипты, CDN, внешние шрифты или изображения, не отправляй данные. Не имитируй подтверждённую запись/оплату.
"""
