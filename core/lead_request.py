"""Recognize bounded, owner-requested business searches independent of the model."""
import re
from dataclasses import dataclass

_TG = r"(?:телеграм(?:мом|ом|у)?|telegram|тг)"
_HINT = 'Пример: «Найди 15 салонов красоты в городе Казань с Telegram» или /leads рестораны 10 Казань.'
_TRIGGER = re.compile(r"^(?:пожалуйста[, ]+)?(?:найди|поищи|ищи|подбери)\b", re.I)
_SALON = re.compile(r"\bсалон(?:ы|ов|ам|ами|е|ом|а)?\s+красоты\b", re.I)
_FOOD = re.compile(r"\b(?:ресторан\w*|кафе|бургерн\w*)\b", re.I)
_CITY = re.compile(r"\b(?:в\s+(?:городе\s+)?|город\s*[:=]?\s+)([^,;.!?]+)", re.I)


@dataclass(frozen=True)
class LeadRequest:
    city: str
    count: int
    telegram_only: bool
    category: str = "beauty"


def lead_request(text, *, slash=False):
    """Return None for a different intent; raise ValueError for a missing city."""
    text = " ".join((text or "").split()).strip()
    category = "food" if (not slash and _FOOD.search(text)) else "beauty"
    if not slash and not (_TRIGGER.match(text) and (_SALON.search(text) or category == "food")):
        return None
    telegram_only = bool(re.search(rf"(?:\bс\s+{_TG}\b|\bпо\s+{_TG}\b|\btelegram\b)", text, re.I))
    if slash:
        mode = re.match(r"^(?:рестораны|кафе|food)\s+(.*)$", text, re.I)
        if mode:
            category, text = "food", mode[1]
        match = re.fullmatch(r"(?:(\d{1,4})\s+)?(.+)", text)
        if not match:
            raise ValueError("Укажи город. " + _HINT)
        n, city = match.groups()
    else:
        nmatch = re.match(r"^(?:пожалуйста[, ]+)?(?:найди|поищи|ищи|подбери)\s+(\d{1,4})\b", text, re.I)
        n = nmatch[1] if nmatch else None
        match = _CITY.search(text)
        if not match:
            raise ValueError("В каком городе искать? " + _HINT)
        city = match[1]
    count = int(n or 15)
    if not 1 <= count <= 15:
        raise ValueError("За один поиск можно запросить от 1 до 15 компаний.")
    city = re.split(rf"\s+(?:с\s+{_TG}\b|по\s+{_TG}\b|\btelegram\b)", city, maxsplit=1, flags=re.I)[0].strip(" ,.!?«»")
    if not city:
        raise ValueError("Укажи город. " + _HINT)
    return LeadRequest(city, count, telegram_only, category)
