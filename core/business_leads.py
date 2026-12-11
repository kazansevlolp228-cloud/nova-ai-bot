"""Small, user-triggered lookups of public business listings from OpenStreetMap."""

import json
import logging
import re
import threading
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx

OVERPASS = "https://overpass.private.coffee/api/interpreter"
logger = logging.getLogger(__name__)
HEADERS = {"User-Agent": "NOVA-LeadDirectory/1.0 (+https://github.com/kazansevlolp228-cloud/nova-ai-bot)"}
MAX_COUNT = 15
_FETCH_LOCK = threading.Lock()
_LAST_FETCH = 0.0
_CACHE_TTL = 300.0
_CACHE = {}
_CITY_ALT = {"казани": "Казань", "москве": "Москва", "санкт-петербурге": "Санкт-Петербург"}
_USER = re.compile(r"[A-Za-z][A-Za-z0-9_]{3,30}[A-Za-z0-9]")
_RESERVED = {"share", "iv", "proxy", "socks", "joinchat", "addstickers", "setlanguage",
             "confirmphone", "edit", "login", "premium", "boost", "contact"}


class LeadSearchError(RuntimeError):
    """The source is unavailable or the city is ambiguous."""


@dataclass(frozen=True)
class BusinessLead:
    name: str
    address: str
    telegram: str | None
    source: str
    facts: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class LeadResult:
    city: str
    checked_at: datetime
    requested: int
    telegram_only: bool
    leads: tuple[BusinessLead, ...]
    category: str = "beauty"


def _city_name(value):
    if not isinstance(value, str):
        raise ValueError("Укажи название города.")
    value = " ".join(unicodedata.normalize("NFC", value).split())
    if not (2 <= len(value) <= 64 and any(ch.isalpha() for ch in value)
            and all(ch.isalpha() or ch in " .-'’" for ch in value)):
        raise ValueError("Укажи только название города, без адреса, номера и ссылок.")
    return _CITY_ALT.get(value.casefold(), value[:1].upper() + value[1:])


def _literal(s):
    return json.dumps(s, ensure_ascii=False)


def _query(city, telegram_only, category="beauty"):
    name = _literal(city)
    extra = '["contact:telegram"]' if telegram_only else ""
    pairs = (("amenity", "restaurant"), ("amenity", "cafe"), ("amenity", "fast_food")) if category == "food" else (
        ("shop", "beauty"), ("shop", "hairdresser"))
    selectors = "\n".join(f'  nwr["{key}"="{value}"]["name"]{extra}(area.cityareas);' for key, value in pairs)
    return f"""[out:json][timeout:18][maxsize:33554432];
(
  rel["boundary"="administrative"]["name"={name}];
  rel["boundary"="administrative"]["name:ru"={name}];
  rel["boundary"="administrative"]["name:en"={name}];
)->.cities;
.cities out tags 8;
.cities map_to_area -> .cityareas;
(
{selectors}
)->.shops;
.shops out tags 200;
"""


def _fetch(query):
    global _LAST_FETCH
    if not _FETCH_LOCK.acquire(timeout=1):
        raise LeadSearchError("Другой поиск ещё выполняется. Попробуй чуть позже.")
    try:
        now = time.monotonic()
        cached = _CACHE.get(query)
        if cached and now - cached[0] < _CACHE_TTL:
            return cached[1], cached[2]
        if _LAST_FETCH and now - _LAST_FETCH < 2:
            time.sleep(2 - (now - _LAST_FETCH))
        _LAST_FETCH = time.monotonic()
        try:
            with httpx.Client(timeout=httpx.Timeout(24, connect=5), follow_redirects=False) as client:
                # Read only a bounded response, even if an upstream endpoint misbehaves.
                parts = bytearray()
                with client.stream("GET", OVERPASS, params={"data": query}, headers=HEADERS) as response:
                    response.raise_for_status()
                    for chunk in response.iter_bytes():
                        parts.extend(chunk)
                        if len(parts) > 2_500_000:
                            raise LeadSearchError("Источник вернул слишком большой ответ.")
                payload = json.loads(parts)
        except httpx.HTTPStatusError as error:
            logger.warning("NOVA directory source HTTP %s", error.response.status_code)
            raise LeadSearchError("Источник OpenStreetMap отклонил запрос. Попробуй позже.") from None
        except (httpx.HTTPError, ImportError, ValueError) as error:
            logger.warning("NOVA directory source error: %s", type(error).__name__)
            raise LeadSearchError("Источник OpenStreetMap сейчас недоступен. Попробуй позже.") from None
        if not isinstance(payload, dict) or payload.get("remark") or not isinstance(payload.get("elements"), list):
            raise LeadSearchError("OpenStreetMap не вернула полный результат. Попробуй позже.")
        checked = datetime.now(timezone.utc)
        # Discard contact details we never use before putting anything into the cache.
        keep = ("boundary", "shop", "name", "contact:telegram", "addr:street",
                "addr:place", "addr:housenumber", "amenity", "cuisine", "delivery", "takeaway", "disused", "abandoned", "closed",
                "demolished", "vacant")
        entries = [
            {"type": e.get("type"), "id": e.get("id"), "tags": {k: e["tags"][k] for k in keep if k in e["tags"]}}
            for e in payload["elements"] if isinstance(e, dict) and isinstance(e.get("tags"), dict)
        ]
        if len(_CACHE) >= 48:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[query] = (_LAST_FETCH, entries, checked)
        return entries, checked
    finally:
        _FETCH_LOCK.release()


def _text(value, size):
    if not isinstance(value, str):
        return ""
    return " ".join("".join(ch for ch in value if not unicodedata.category(ch).startswith("C")).split())[:size]


def _telegram(value):
    if not isinstance(value, str) or len(value) > 110:
        return None
    v = value.strip()
    if v.startswith("@"):
        user = v[1:]
    else:
        if v.lower().startswith(("t.me/", "telegram.me/")):
            v = "https://" + v
        try:
            u = urlsplit(v)
            if u.scheme != "https" or u.netloc.lower() not in {"t.me", "telegram.me"} or u.query or u.fragment:
                return None
            user = u.path.removeprefix("/").removesuffix("/")
        except ValueError:
            return None
    if not _USER.fullmatch(user) or user.casefold() in _RESERVED:
        return None
    return "https://t.me/" + user


def find_leads(city, count=15, *, telegram_only=False, category="beauty"):
    """Fetch up to 15 beauty businesses; Telegram is source-tagged, not ownership-checked."""
    city = _city_name(city)
    if type(count) is not int or not 1 <= count <= MAX_COUNT:
        raise ValueError(f"Количество салонов должно быть от 1 до {MAX_COUNT}.")
    if category not in {"beauty", "food"}:
        raise ValueError("Неизвестный тип поиска.")
    elements, checked = _fetch(_query(city, telegram_only, category))
    boundaries = set()
    for e in elements:
        if not isinstance(e, dict):
            continue
        tags = e.get("tags")
        if (e.get("type") == "relation" and type(e.get("id")) is int
                and isinstance(tags, dict) and tags.get("boundary") == "administrative"):
            boundaries.add(e["id"])
    if not boundaries:
        raise LeadSearchError("Не нашла границы этого города в OpenStreetMap. Проверь название.")
    if len(boundaries) != 1:
        raise LeadSearchError("В OpenStreetMap несколько границ с таким названием; не смешиваю их.")
    candidates = []
    for e in elements:
        if not isinstance(e, dict):
            continue
        tags = e.get("tags")
        kind, eid = e.get("type"), e.get("id")
        if not isinstance(tags, dict):
            continue
        if category == "food":
            if tags.get("amenity") not in {"restaurant", "cafe", "fast_food"}:
                continue
        elif tags.get("shop") not in {"beauty", "hairdresser"}:
            continue
        if kind not in {"node", "way", "relation"} or type(eid) is not int or not 0 < eid < (1 << 63):
            continue
        if any(str(tags.get(k, "")).lower() in {"yes", "true", "1"}
               for k in ("disused", "abandoned", "closed", "demolished", "vacant")):
            continue
        name = _text(tags.get("name"), 92)
        if not name:
            continue
        telegram = _telegram(tags.get("contact:telegram"))
        if telegram_only and not telegram:
            continue
        street = _text(tags.get("addr:street") or tags.get("addr:place"), 72)
        house = _text(tags.get("addr:housenumber"), 24)
        address = " ".join(x for x in (street, house) if x)
        facts = []
        if category == "food":
            cuisine = _text(tags.get("cuisine"), 100)
            if cuisine:
                facts.append(("кухня по карточке", cuisine))
            if tags.get("delivery") in ("yes", "only"):
                facts.append(("доставка по карточке", "указана"))
            if tags.get("takeaway") in ("yes", "only"):
                facts.append(("заказ навынос по карточке", "указан"))
        candidates.append(BusinessLead(name, address, telegram, f"https://www.openstreetmap.org/{kind}/{eid}", tuple(facts)))
    candidates.sort(key=lambda x: (not x.telegram, not x.address, x.name.casefold(), x.source))
    leads, seen_sources, seen_businesses = [], set(), set()
    for lead in candidates:
        identity = (lead.name.casefold(), lead.address.casefold())
        if lead.source in seen_sources or identity in seen_businesses:
            continue
        seen_sources.add(lead.source)
        seen_businesses.add(identity)
        leads.append(lead)
        if len(leads) == count:
            break
    return LeadResult(city, checked, count, telegram_only, tuple(leads), category)


def format_leads(result):
    stamp = result.checked_at.strftime("%d.%m.%Y %H:%M UTC")
    label = "Рестораны и кафе" if result.category == "food" else "Салоны и парикмахерские"
    lines = [f"{label} · {result.city}", f"Найдено: {len(result.leads)} из {result.requested} · Проверка источника: {stamp}"]
    for i, lead in enumerate(result.leads, 1):
        lines.extend(("", f"{i}. {lead.name[:72]}" + (f" — {lead.address[:58]}" if lead.address else ""),
                      "Telegram: " + lead.telegram if lead.telegram else "Telegram в карточке не указан",
                      lead.source))
    if result.telegram_only and not result.leads:
        lines += ["", "В проверенной выборке нет карточек с публичной ссылкой Telegram. Можно поискать без этого фильтра."]
    lines += ["", "© Участники OpenStreetMap: https://www.openstreetmap.org/copyright",
              "Данные карточек и ссылки не подтверждают, что бизнес сейчас открыт или отвечает."]
    return "\n".join(lines)
