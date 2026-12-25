"""Private, read-only lookup in an operator-provisioned ODbL city snapshot.

No public Nominatim or Overpass API calls: Nominatim forbids systematic POI
queries and public Overpass is not a suitable non-mapper app backend.
Source policy: https://operations.osmfoundation.org/policies/nominatim/
https://dev.overpass-api.de/overpass-doc/en/preface/commons.html
Open data, attribution and share-alike:
https://www.openstreetmap.org/copyright
https://osmfoundation.org/wiki/Licence/Attribution_Guidelines
https://www.geofabrik.de/en/data/download.html

NOVA_OSM_SNAPSHOT_DIR points to a local, operator-reviewed, private directory.
Its manifest.json maps city names to an OSM XML filename, snapshot date and
coverage label. The operator must obtain the extract independently under ODbL.
Manifest example (only after the operator obtains and checks a real file):
  {"cities":{"уфа":{"license":"ODbL-1.0","file":"ufa.osm",
   "date":"2026-12-23","coverage":"Точный описанный участок города"}}}
Use a local OSM XML extract under 20 MB, not PBF. Do not treat a partial
snapshot as city-wide. Keep the original data and source information under
ODbL; if distributed, comply with ODbL attribution and share-alike.

No automated download, exports, crawling, account records or contact details.
Only public business premises with a name and a supported place category.
"""
from datetime import date
import io
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

ATTRIBUTION_URL = "https://www.openstreetmap.org/copyright"
MAX_RESULTS = 5
MAX_XML = 20_000_000
MAX_MANIFEST = 20_000
_CONTACT = re.compile(r"https?://|www\.|t\.me/|(?<!\w)@\w+|\b[\w.+%-]+@[\w.-]+\.[a-zа-я]{2,}|(?<!\w)\+?\d(?:[ ()-]*\d){6,}(?!\w)", re.I)
_FILTERS = {"all": "all", "any": "all", "listed": "listed", "present": "listed", "missing": "missing"}
_NICHES = {
    "шиномонтаж": ("Шиномонтаж", (("shop", "tyres"), ("craft", "tyres"))),
    "автосервис": ("Автосервис", (("shop", "car_repair"), ("craft", "car_repair"))),
    "автомойка": ("Автомойка", (("amenity", "car_wash"),)),
    "салон красоты": ("Салон красоты", (("shop", "beauty"),)),
    "парикмахерская": ("Парикмахерская", (("shop", "hairdresser"),)),
    "кафе": ("Кафе", (("amenity", "cafe"),)),
    "ресторан": ("Ресторан", (("amenity", "restaurant"),)),
    "клининг": ("Клининговая организация", (("office", "cleaning"), ("craft", "cleaning"))),
    "магазин одежды": ("Магазин одежды", (("shop", "clothes"),)),
    "магазин мебели": ("Магазин мебели", (("shop", "furniture"),)),
    "продуктовый магазин": ("Продуктовый магазин", (("shop", "supermarket"), ("shop", "convenience"))),
    "рынок": ("Рынок", (("amenity", "marketplace"),)),
}
_ALIASES = {"шиномонтажка": "шиномонтаж", "шиномонтажи": "шиномонтаж", "автосервисы": "автосервис",
            "салоны красоты": "салон красоты", "парикмахерские": "парикмахерская",
            "рестораны": "ресторан", "автомойки": "автомойка", "рынки": "рынок",
            "клининговая компания": "клининг", "клининговые компании": "клининг"}


def _safe_label(value, limit=120):
    if not isinstance(value, str) or not 1 <= len(value) <= limit or _CONTACT.search(value):
        return ""
    if any(ord(c) < 32 or ord(c) == 127 or c in "<>\u202e\u202d\u2066\u2067" for c in value):
        return ""
    return " ".join(value.split())


def _canonical(value):
    return value.casefold().replace("ё", "е").strip()


def _answer(summary, note="", cards=()):
    return {"summary": summary, "note": note, "cards": list(cards), "manual_links": [],
            "warnings": [], "attribution_url": ATTRIBUTION_URL, "source": "OpenStreetMap"}


def _load_snapshot(city):
    base = os.getenv("NOVA_OSM_SNAPSHOT_DIR", "").strip()
    if not base:
        return None
    root = Path(base).resolve(strict=True)
    manifest_path = (root / "manifest.json").resolve(strict=True)
    if manifest_path.parent != root or manifest_path.stat().st_size > MAX_MANIFEST:
        raise ValueError("manifest")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    item = manifest.get("cities", {}).get(_canonical(city), {})
    if not item:
        return None
    if not isinstance(item, dict) or item.get("license") != "ODbL-1.0":
        raise ValueError("license")
    name = item.get("file")
    # File names never derived from user input, no arbitrary path traversal.
    if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9._-]{1,100}\.osm", name):
        raise ValueError("file")
    path = (root / name).resolve(strict=True)
    if path.parent != root or not path.is_file() or path.stat().st_size > MAX_XML:
        raise ValueError("file")
    stamp = date.fromisoformat(item.get("date", ""))
    coverage = _safe_label(item.get("coverage"), 180)
    if stamp > date.today() or not coverage:
        raise ValueError("date or coverage")
    raw = path.read_bytes()
    if len(raw) > MAX_XML or re.search(br"<!\s*(?:DOCTYPE|ENTITY)", raw, re.I):
        raise ValueError("xml")
    return raw, stamp.isoformat(), coverage


def _website_status(tags):
    supplied = False
    for key in ("website", "contact:website"):
        value = tags.get(key)
        if isinstance(value, str) and value.strip():
            supplied = True
            # Only expose status, not the potentially stale/user-supplied link.
            for link in value.split(";"):
                try:
                    p = urlsplit(link.strip())
                    if p.scheme.lower() in {"http", "https"} and p.hostname and not p.username and not p.password:
                        return "listed"
                except ValueError:
                    pass
    return "unknown" if supplied else "missing"


def _extract(raw, niche, city, count, filter_value):
    category, allowed = _NICHES[niche]
    cards, names = [], set()
    started = False
    for event, elem in ET.iterparse(io.BytesIO(raw), events=("start", "end")):
        if not started:
            if event != "start" or elem.tag != "osm":
                raise ValueError("root")
            started = True
        if event != "end" or elem.tag not in {"node", "way", "relation"}:
            continue
        tags = {t.get("k"): t.get("v") for t in elem.findall("tag")
                if t.get("k") in {"name", "shop", "amenity", "office", "craft", "website",
                                  "contact:website", "access", "building", "disused", "abandoned", "brand", "operator"}}
        if (tags.get("access") in {"private", "no"} or tags.get("building") in {"house", "residential", "apartments"}
                or tags.get("disused") == "yes" or tags.get("abandoned") == "yes"
                or not any(tags.get(k) == v for k, v in allowed)):
            elem.clear()
            continue
        name = _safe_label(tags.get("name"), 100)
        # Exclude labels that look like identified private practitioners.
        if (not name or re.search(r"^(?:ИП|самозанят\w*|мастер)\s+", name, re.I)
                or re.fullmatch(r"[А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]+(?:\s+[А-ЯЁ][а-яё-]+)?", name)
                or _canonical(name) in names):
            elem.clear()
            continue
        website_status = _website_status(tags)
        oid = elem.get("id", "")
        if not re.fullmatch(r"[1-9]\d{0,18}", oid) or (filter_value != "all" and website_status != filter_value):
            elem.clear()
            continue
        names.add(_canonical(name))
        cards.append({"name": name, "category": category, "city": city,
                      "source": "OpenStreetMap", "website_status": website_status, "site": "",
                      "status": ({"listed": "Ссылка сайта указана в OSM; актуальность не проверена",
                                  "missing": "Сайт не указан в OSM; отсутствие не доказано",
                                  "unknown": "В поле сайта OSM есть значение; корректная ссылка не подтверждена"}[website_status]),
                      "url": f"https://www.openstreetmap.org/{elem.tag}/{oid}",
                      "attribution_url": ATTRIBUTION_URL, "outreach_allowed": True})
        elem.clear()
        if len(cards) >= count:
            break
    return cards


def find_osm_business_candidates(niche, city, count=5, website_filter="all"):
    """Read up to five records from one approved local city snapshot; no web calls."""
    niche_label = _safe_label(niche, 80)
    city = _safe_label(city, 80)
    niche = _ALIASES.get(_canonical(niche_label), _canonical(niche_label))
    filter_value = _FILTERS.get(website_filter) if isinstance(website_filter, str) else None
    if not city or type(count) is not int or not 1 <= count <= MAX_RESULTS or not filter_value:
        return _answer("Укажи город, нишу, фильтр сайта и от 1 до 5 организаций.")
    if niche not in _NICHES:
        return _answer("Локальная карта не поддерживает эту нишу. Доступно: " + ", ".join(_NICHES) + ".")
    try:
        snapshot = _load_snapshot(city)
        if snapshot is None:
            return _answer("Для этого города не загружен проверенный локальный снимок OpenStreetMap. "
                           "Живой поиск не подключён. Ничего не найдено и не придумано.")
        raw, stamp, coverage = snapshot
        cards = _extract(raw, niche, city, count, filter_value)
    except (OSError, ValueError, TypeError, AttributeError, ET.ParseError):
        return _answer("Локальный снимок карты недоступен или не прошёл проверку формата и лицензии. Поиск не выполнен.")
    return _answer(f"Справочные организации: {len(cards)} из {count}; снимок {stamp}.",
                   "Покрытие: " + coverage + ". Данные могут устареть и не подтверждают наличие потребности "
                   "или отсутствие сайта. © OpenStreetMap contributors, ODbL 1.0: " + ATTRIBUTION_URL, cards)
