"""Small, plain-text lead cards and manual drafting helpers.

No search, network, extraction of contact details or automated sending occurs
here. Source facts are separated from a suggested service. A directory listing
is not a request for work.
"""
import re
from collections.abc import Mapping
from urllib.parse import urlsplit


COPY_LIMIT = 256
_DRAFT_PREFIX = re.compile(
    r"^\s*(?:Черновик без ИИ, по тексту заявки|Черновик отклика|Черновик для согласования|Черновик)\s*:\s*",
    re.I,
)
_CONTROL = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
_CONTACT = re.compile(
    r"(?<!\w)@[\w]{3,}|[\w.+%-]+@[\w.-]+\.[a-zа-я]{2,}|"
    r"(?:https?://|t\.me/|www\.)\S+|(?<!\w)(?:\+?7|8)[ ()\d.-]{9,}\d(?!\w)", re.I
)


def _text(value, limit=280):
    if not isinstance(value, str):
        return ""
    # Inputs are known structured records, but public source excerpts can contain
    # personal contacts and formatting; only the relevant non-contact text is shown.
    safe = " ".join(_CONTROL.sub(" ", _CONTACT.sub("", value[: 4 * limit])).split())
    if len(safe) > limit:
        cut = safe[:limit - 1].rsplit(" ", 1)[0].strip(" ,;:")
        return (cut or safe[:limit - 1]) + "…"
    return safe


def _link(value):
    """Render a supplied public HTTPS reference, never discover a new one."""
    if not isinstance(value, str) or not value or len(value) > 1000 or re.search(r"\s|[\\\x00-\x1f]", value):
        return ""
    try:
        parts = urlsplit(value)
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
            return ""
        if parts.port not in (None, 443):
            return ""
        return value
    except (ValueError, UnicodeError):
        return ""


def copy_text_from_draft(draft):
    """Return a full copy-ready draft only if it fits Telegram CopyTextButton.

    Accept either text or a card dict; the caller can still render the
    original full draft in a separate bubble when this returns an empty str.
    Never silently truncate a message that the user might send.
    """
    if isinstance(draft, Mapping):
        draft = draft.get("draft")
    if not isinstance(draft, str):
        return ""
    draft = _DRAFT_PREFIX.sub("", draft).strip()
    if not draft or len(draft.encode("utf-16-le", errors="surrogatepass")) // 2 > COPY_LIMIT or _CONTACT.search(draft) or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]", draft):
        return ""
    return draft


def _offer_hint(card):
    """Use Artur's stated service-rate orientation only for narrow scope."""
    content = " ".join(_text(card.get(k), 700) for k in ("title", "evidence", "excerpt"))
    # Complex or underspecified implementations must follow a real brief.
    complex_ = re.search(
        r"pwa|backend|б[эе]кенд|кабинет|crm|битрикс|api|интеграц|"
        r"интернет[- ]магазин|оплат|корзин|каталог товар|маркетплейс|многостранич|"
        r"мобильное приложение|админ[- ]?панел|тендер|личные данн|систем[аыуе]",
        content, re.I,
    )
    simple = re.search(r"лендинг|landing|сайт[- ]визитк|одностраничн", content, re.I)
    auto = re.search(r"автоматическ\w* запись|онлайн[- ]запись|онлайн[- ]бронирован|автоматизац\w* заяв|при[её]м заявок в Telegram", content, re.I)
    bot = re.search(r"(?:Telegram[- ]?|телеграм[- ]?|чат[- ]?)бот\w*|мини[- ]?апп|mini app", content, re.I)
    if not complex_ and simple and auto:
        return "30 000 ₽ за простой сайт с автоматизацией; объём и цена после ТЗ."
    if not complex_ and simple and not auto and not bot:
        return "20 000 ₽ за простой сайт; объём и цена после ТЗ."
    return "После уточнения ТЗ и объёма."


def order_card_text(card, index, total):
    """Render one qualified public posting. Draft is displayed separately."""
    if not isinstance(card, Mapping):
        return "Карточка заказа недоступна."
    title = _text(card.get("title"), 180) or "Заказ без заголовка"
    source = _text(card.get("source"), 100) or "Источник не указан"
    published = _text(card.get("published_at"), 45) or "Не указана"
    # The qualified status, not a model's inferred likelihood, decides the badge.
    status_label = (_text(card.get("status_label"), 180)
                    or ("Приём открыт по источнику" if card.get("status") == "open" else "Приём откликов не подтверждён"))
    if card.get("status") != "open":
        status_label = "Приём откликов не подтверждён"
    lines = [
        f"📌 ЗАКАЗ {index}/{total}", title, "",
        f"Источник: {source} • опубликован: {published}",
        f"Статус: {status_label}",
    ]
    deadline = _text(card.get("deadline"), 50)
    if deadline:
        lines.append(f"Срок по источнику: {deadline}")
    evidence = _text(card.get("evidence") or card.get("excerpt"), 340)
    if evidence:
        lines.extend(["", "Что заказчик указал:", f"«{evidence}»"])
    problem = _text(card.get("problem"), 220)
    solution = _text(card.get("solution"), 240)
    value = _text(card.get("value"), 220)
    if problem:
        lines.extend(["", f"Задача: {problem}"])
    if solution:
        lines.append(f"Что можно предложить: {solution}")
    if value:
        lines.append(f"Потенциальная польза: {value}")
    budget = _text(card.get("budget"), 150)
    if budget:
        lines.append(f"Бюджет в объявлении: {budget}")
    lines.append(f"Ориентир Артура: {_offer_hint(card)}")
    eligibility = _text(card.get("eligibility"), 180)
    if eligibility:
        lines.append(f"Условия участия: {eligibility}")
    url = _link(card.get("url"))
    if url:
        lines.extend(["", f"Объявление: {url}"])
    if isinstance(card.get("draft"), str) and card["draft"].strip():
        label = _text(card.get("draft_label"), 140) or "Черновик отклика"
        lines.extend(["", f"{label} ниже. Проверь условия перед ручной отправкой."])
    return "\n".join(lines)


def _organization_url(value):
    if not _link(value):
        return False
    parts = urlsplit(value)
    host = parts.hostname.lower().removeprefix("www.")
    return bool(
        (host == "2gis.ru" and re.fullmatch(r"/firm/\d+/?", parts.path))
        or (host in {"yandex.ru", "yandex.com"} and re.fullmatch(r"/maps/(?:\d+/[^/]+/)?org/(?:[^/]+/)?\d+/?", parts.path))
    )


def business_review_draft(card):
    """Generate an opt-in B2B inquiry only from expressly permitted user data.

    Public licensed-directory records are viewing-only by default and cannot
    feed a draft, even if a website happens not to be shown there. An explicit
    allowed call must come from verified public organization (not a profile)
    data, supplied by the user or a permitted transformation source.
    """
    if not isinstance(card, Mapping) or not _organization_url(card.get("url")):
        return ""
    if not (card.get("user_provided") is True or card.get("draft_allowed") is True):
        return ""
    source = str(card.get("source", "")).casefold()
    if ("2гис" in source or "2gis" in source or "яндекс" in source or "yandex" in source) and card.get("draft_allowed") is not True:
        # User-supplied organization facts should be separately marked origin
        # rather than repurposing the licensed listing object.
        return ""
    category = _text(card.get("category") or card.get("niche"), 100)
    intro = "Здравствуйте! Я занимаюсь разработкой сайтов для бизнеса."
    if re.search(r"салон|красот|барбер|шиномонтаж|автосервис|клинин|ремонт", category, re.I):
        issue = "Подскажите, актуально ли для вашей компании улучшить онлайн-запись или приём заявок?"
    elif re.search(r"кафе|ресторан|кофейн|магазин", category, re.I):
        issue = "Актуально ли для вашей компании улучшить сайт с меню или каталогом?"
    else:
        issue = "Подскажите, актуальны ли для вашей компании сайт или улучшение приёма заявок?"
    return f"{intro} {issue} Если да, можно обсудить варианты?"


def business_card_text(card, index, total):
    """Read-only organization listing; never present it as an open order."""
    if not isinstance(card, Mapping):
        return "Карточка организации недоступна."
    name = _text(card.get("name") or card.get("title"), 180) or "Название не указано"
    category = _text(card.get("category") or card.get("niche"), 110)
    city = _text(card.get("city"), 80)
    source = _text(card.get("source") or card.get("provider"), 80) or "Источник не указан"
    status = _text(card.get("status"), 180).casefold()
    site = card.get("site")
    # Only a provider's explicit indicator or separately verified supplied site
    # is reported. No inference of "no website" or "no automation".
    if isinstance(site, str) and _link(site):
        website = "Указан в источнике (доступность не проверялась)"
    elif "не указан" in status:
        website = "Не указан в источнике"
    else:
        website = "Не удалось подтвердить по источнику"
    lines = [
        f"🏢 ОРГАНИЗАЦИЯ {index}/{total}", name,
        " • ".join(filter(None, (category, city))), "",
        f"Источник: {source}", f"Сайт: {website}",
        "Автоматизация: неизвестно",
        "Статус: это не заказ; интерес к услугам не подтверждён.",
    ]
    url = _link(card.get("url"))
    if url:
        lines.extend(["", f"Карточка организации: {url}"])
    attribution = _link(card.get("attribution_url"))
    if attribution:
        lines.append(f"Данные: {source} • {attribution}")
    return "\n".join(line for i, line in enumerate(lines) if line or (i and lines[i-1]))
