"""Private, configuration-only source status for NOVA's Mini App.

No network probes, provider calls, user data or secrets in this response.
An available search route is configured, not a guarantee of matching results.
"""
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re


def configured_demo_expiry(today=None):
    """Optional operator-confirmed calendar date; never infer from a key."""
    today = today or date.today()
    raw = os.getenv("NOVA_2GIS_DEMO_EXPIRES_AT", "").strip()
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", raw):
        return None
    try:
        expiry = date.fromisoformat(raw)
    except ValueError:
        return None
    # The documented demo is one month. An unexpectedly far future date is
    # not a credible demo expiry. Historical dates still explain expiration.
    if expiry > today + timedelta(days=31):
        return None
    return expiry


def _link(label, url):
    return {"label": label, "url": url}


def _source(name, state, label, detail, action, links, *, available=False, expires_at=None):
    value = {"name": name, "state": state, "label": label, "detail": detail,
             "action": action, "available": available, "manual_links": links}
    if expires_at is not None:
        value["expires_at"] = expires_at.isoformat()
    return value


def _orders():
    known = {"workspace", "freelance_ru", "fl_rss"}
    enabled = {value.strip() for value in os.getenv(
        "NOVA_ORDER_SOURCES", "workspace,freelance_ru").casefold().split(",") if value.strip()}
    links = [_link("Workspace — тендеры", "https://workspace.ru/tenders/"),
             _link("Freelance.ru — задачи", "https://freelance.ru/task")]
    confirmed = enabled.intersection({"workspace", "freelance_ru"}) if enabled <= known else set()
    if not confirmed:
        return _source("Открытые заказы", "not_configured", "Поиск не настроен",
                       "Нужны опубликованные заявки с подтверждённым приёмом откликов. "
                       "RSS без подтверждения статуса не заменяет такой источник.", "open", links)
    labels = [label for key, label in (("workspace", "Workspace"), ("freelance_ru", "Freelance.ru")) if key in confirmed]
    return _source("Открытые заказы", "configured", "Поиск подключён",
                   "Настроены источники: " + ", ".join(labels) +
                   ". Доступность и подходящие открытые заявки проверяются при запуске поиска.",
                   "search", links, available=True)


def _gis(today):
    links = [_link("Открыть 2ГИС", "https://2gis.ru/"),
             _link("Кабинет API 2ГИС", "https://platform.2gis.ru/ru"),
             _link("Как получить демо-ключ", "https://docs.2gis.com/platform-manager/demo-key")]
    key_configured = bool(os.getenv("NOVA_2GIS_API_KEY", "").strip())
    mode = os.getenv("NOVA_2GIS_MODE", "manual").strip().casefold()
    if not key_configured:
        return _source("2ГИС", "not_configured", "API не подключён",
                       "Демо-ключ нужен для проверки интеграции. Организации доступны в официальном поиске.", "open", links)
    if mode == "test":
        expiry = configured_demo_expiry(today)
        if expiry and expiry < today:
            return _source("2ГИС", "test_expired", "Срок теста истёк",
                           "По указанной оператором дате срок демо закончился. "
                           "Проверка API остановлена; открой кабинет 2ГИС.", "open", links, expires_at=expiry)
        if expiry:
            timing = f"Дата окончания в настройках: {expiry.isoformat()}."
        else:
            timing = "Подтверждённая дата окончания не указана."
        return _source("2ГИС", "test_configured", "Настроен тест API",
                       f"{timing} Ключ проверяется только по кнопке. Демо предназначено для тестирования, "
                       "поэтому выдача компаний из 2ГИС в NOVA не включена.", "check", links, expires_at=expiry)
    if mode == "licensed":
        return _source("2ГИС", "license_required", "В Mini App только ручной поиск",
                       "Для выдачи карточек в этом приложении нужна лицензия, разрешающая такой показ. "
                       "Настроенный ключ сам по себе не подтверждает разрешение.", "open", links)
    return _source("2ГИС", "manual", "Ручной поиск",
                   "Автоматическая выдача в NOVA выключена. Используй официальный поиск.", "open", links)


def _valid_local_snapshot(today):
    """Cheap manifest/metadata validation, not a search or XML-data export."""
    raw = os.getenv("NOVA_OSM_SNAPSHOT_DIR", "").strip()
    if not raw:
        return False
    try:
        root = Path(raw).resolve(strict=True)
        manifest = (root / "manifest.json").resolve(strict=True)
        if manifest.parent != root or not manifest.is_file() or manifest.stat().st_size > 20_000:
            return False
        with manifest.open("rb") as stream:
            content = stream.read(20_001)
        if len(content) > 20_000:
            return False
        cities = json.loads(content).get("cities")
        if not isinstance(cities, dict):
            return False
        for item in list(cities.values())[:100]:
            if not isinstance(item, dict) or item.get("license") != "ODbL-1.0":
                continue
            filename = item.get("file")
            if not isinstance(filename, str) or not re.fullmatch(r"[a-zA-Z0-9._-]{1,100}\.osm", filename):
                continue
            stamp = item.get("date")
            coverage = item.get("coverage")
            if not isinstance(stamp, str) or not isinstance(coverage, str) or not coverage.strip():
                continue
            try:
                if date.fromisoformat(stamp) > today:
                    continue
                path = (root / filename).resolve(strict=True)
                if path.parent == root and path.is_file() and 0 < path.stat().st_size <= 20_000_000:
                    return True
            except (OSError, ValueError, RuntimeError):
                continue
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
        return False
    return False


def source_status(*, today=None):
    today = today or date.today()
    sources = {"orders": _orders(), "2gis": _gis(today)}
    sources["yandex_maps"] = _source(
        "Яндекс Карты", "license_required", "Ожидает лицензии и подключения",
        "Поиск организаций пока только на Яндекс Картах. API требует разрешённого показа на карте Яндекса; "
        "автоматической выдачи в NOVA нет.", "open",
        [_link("Открыть Яндекс Карты", "https://yandex.ru/maps/"),
         _link("Условия API", "https://yandex.ru/dev/tariffs/doc/ru/geosearch/terms/")],
    )
    sources["yandex_services"] = _source(
        "Яндекс Исполнители", "manual", "Ручной поиск заявок",
        "Открой личный кабинет исполнителя, вкладку «Поиск заказов» — «Новые». "
        "NOVA не копирует профили и не отправляет автоматические отклики.", "open",
        [_link("Открыть Яндекс Исполнители", "https://uslugi.yandex.ru/"),
         _link("Как искать заказы", "https://yandex.ru/support/uslugi-masters/ru/orders")],
    )
    osm = _valid_local_snapshot(today)
    sources["osm"] = _source(
        "OpenStreetMap", "snapshot_configured" if osm else "snapshot_missing",
        "Подключён локальный снимок" if osm else "Локальные данные не подключены",
        ("Есть локальный снимок с указанной лицензией ODbL. Покрытие города и наличие нужных "
         "компаний проверяются при поиске; актуальность сайтов не подтверждена.")
        if osm else ("Для поиска нужен разрешённый локальный снимок нужного города. "
                     "Сейчас выдача компаний из OpenStreetMap недоступна."),
        "search" if osm else "open",
        [_link("Открыть OpenStreetMap", "https://www.openstreetmap.org/"),
         _link("Лицензия ODbL", "https://www.openstreetmap.org/copyright")],
        available=osm,
    )
    return {"sources": sources, "note": (
        "Это состояние настроек, не результат онлайн-проверки. "
        "Справочная организация не является подтверждённым заказчиком. "
        "Карточки организаций не сохраняются и не пересылаются в чат."
    )}
