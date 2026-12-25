"""Small, user-initiated organization lookup using authorized map providers.

The default mode only links to the official provider interfaces. A 2GIS demo
key is for testing the integration, not commercial use. Licensed mode is an
explicit operator opt-in, to be enabled ONLY if the license permits this exact
form of display/processing in NOVA. Never treat map records as open orders;
do not save, export, forward to an LLM, or send messages using them.

Official references:
  https://docs.2gis.com/platform-manager/demo-key
  https://docs.2gis.com/api/search/places/reference/3.0/items
  https://law.2gis.ru/webapi-offer
  https://yandex.ru/dev/tariffs/doc/ru/geosearch/terms/
  https://yandex.ru/support/uslugi-masters/ru/orders
  https://yandex.ru/legal/uslugi_termsofuse/ru/
"""
import json
import os
import re
import socket
import time
from urllib.error import HTTPError, URLError
from datetime import date
from core.source_status import configured_demo_expiry
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

PLACES_URL = 'https://catalog.api.2gis.com/3.0/items'
MAX_RESULTS = 5
MAX_BYTES = 500_000
TIMEOUT = 8.0
ATTRIBUTION_URL = 'https://dev.2gis.ru'
SOURCES = {
    '2gis': '2gis', '2гис': '2gis', 'дубльгис': '2gis',
    'yandex': 'yandex_maps', 'yandex_maps': 'yandex_maps',
    'яндекс карты': 'yandex_maps', 'яндекс.карты': 'yandex_maps',
    'yandex_services': 'yandex_services', 'yandex_uslugi': 'yandex_services',
    'яндекс исполнители': 'yandex_services', 'яндекс услуги': 'yandex_services',
}
_CONTACT = re.compile(
    r'(?:https?://|www\.|t\.me/|(?<!\w)@\w+|\b[\w.+-]+@[\w.-]+\.[a-zа-я]{2,}|'
    r'(?<!\w)\+?\d(?:[ ()-]*\d){6,}(?!\w))', re.I,
)


class _NoRedirect(HTTPRedirectHandler):
    """Do not transmit a key on a redirect to any other endpoint."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = build_opener(_NoRedirect())


class _ProviderFailure(RuntimeError):
    """A fixed, sanitized provider state, never a URL or upstream error."""
    def __init__(self, status):
        self.status = status


def _request_places(params):
    # urllib does not emit httpx's INFO request logs (which include query keys).
    # Construct only the documented API endpoint, never a user-supplied URL.
    url = PLACES_URL + '?' + urlencode(params)
    req = Request(url, headers={'Accept': 'application/json',
                               'User-Agent': 'NOVA/1.0 (authorized Places API)'})
    start = time.monotonic()
    try:
        with _OPENER.open(req, timeout=TIMEOUT) as response:
            if response.status != 200:
                raise _ProviderFailure(response.status)
            raw = bytearray()
            while True:
                block = response.read(16_384)
                if time.monotonic() - start > 20:
                    raise _ProviderFailure(408)
                if not block:
                    break
                if len(raw) + len(block) > MAX_BYTES:
                    raise _ProviderFailure('format')
                raw.extend(block)
            return json.loads(raw)
    except HTTPError as exc:
        # Never stringify HTTPError, request URL, response body or API key.
        status = exc.code
        exc.close()
        raise _ProviderFailure(status) from None
    except (TimeoutError, socket.timeout):
        raise _ProviderFailure(408) from None
    except (URLError, OSError):
        raise _ProviderFailure('network') from None
    except (ValueError, UnicodeError, RecursionError):
        raise _ProviderFailure('format') from None


def _safe_input(value):
    if not isinstance(value, str) or len(value) > 160:
        return ''
    value = ' '.join(value.split())
    if not (1 <= len(value) <= 80) or _CONTACT.search(value):
        return ''
    if not re.fullmatch(r"[\w\s.,/()'«»&+–—-]+", value, re.UNICODE):
        return ''
    if not any(ch.isalpha() for ch in value):
        return ''
    return value


def _display(value, limit=180):
    # A branch name/category is a public business label, not a contact field.
    # Skip if a purported label embeds contacts or active markup.
    if not isinstance(value, str) or len(value) > limit:
        return ''
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return ''
    value = value.strip()
    if not value or _CONTACT.search(value) or '<' in value or '>' in value:
        return ''
    return value


def _canonical(value):
    return ' '.join(value.casefold().replace('ё', 'е').split())


def _list(obj):
    return obj if isinstance(obj, list) else []


def _mapping(obj):
    return obj if isinstance(obj, dict) else {}


def _manual_links(source, niche, city):
    query = quote(f'{niche} {city}', safe='')
    if source == '2gis':
        return [
            {'label': 'Поиск в 2ГИС', 'url': 'https://2gis.ru/search/' + query},
            {'label': '2ГИС: личный кабинет API', 'url': 'https://platform.2gis.ru/ru'},
            {'label': '2ГИС: создать демо-ключ', 'url': 'https://docs.2gis.com/platform-manager/demo-key'},
        ]
    if source == 'yandex_maps':
        return [
            {'label': 'Поиск в Яндекс Картах', 'url': 'https://yandex.ru/maps/?text=' + query},
            {'label': 'Условия API Яндекс Карт', 'url': 'https://yandex.ru/dev/tariffs/doc/ru/geosearch/terms/'},
        ]
    return [
        {'label': 'Яндекс Исполнители', 'url': 'https://uslugi.yandex.ru/'},
        {'label': 'Как искать заказы исполнителю', 'url': 'https://yandex.ru/support/uslugi-masters/ru/orders'},
    ]


def _result(note, links=None, cards=None):
    return {'cards': cards if cards is not None else [], 'note': note,
            'manual_links': links if links is not None else []}


def _status_note(status):
    if status in (401, 403, '401', '403'):
        return '2ГИС отклонил API-ключ или доступ к методу. Проверь подписку и разрешения в кабинете 2ГИС.'
    if status in (429, '429'):
        return 'Достигнут лимит запросов 2ГИС. Проверь лимиты в кабинете; автоматических повторов нет.'
    if status in (400, '400'):
        return '2ГИС отклонил параметры запроса. Проверь доступ к Places API и уточни город или категорию.'
    if status in (408, 504, '408', '504'):
        return '2ГИС не ответил вовремя. Сейчас можно открыть поиск вручную.'
    if status == 'format':
        return '2ГИС вернул неожиданный формат. Непроверенные результаты не показываем.'
    return '2ГИС временно недоступен. Сейчас можно открыть поиск вручную.'


def _cards(items, city, count, missing_site):
    cards, seen = [], set()
    for item in items[:count]:
        if not isinstance(item, dict) or item.get('type') != 'branch':
            continue
        if item.get('is_deleted'):
            continue
        # The provider must identify this object as being in the requested city.
        # Do not silently use the input city as though the API verified it.
        locations = [
            _display(part.get('name'), 80)
            for part in _list(item.get('adm_div'))
            if isinstance(part, dict) and part.get('type') in ('city', 'settlement')
        ]
        city_match = next((name for name in locations if name and _canonical(name) == _canonical(city)), '')
        if not city_match:
            continue
        identifier = item.get('id')
        if not isinstance(identifier, str) or not re.fullmatch(r'[0-9]{1,24}', identifier):
            continue
        name = _display(item.get('name'))
        if not name or identifier in seen:
            continue
        category_names = [
            _display(part.get('name'), 100)
            for part in _list(item.get('rubrics'))
            if isinstance(part, dict)
        ]
        category = ', '.join(dict.fromkeys(category for category in category_names if category)) or 'Категория не указана'
        # Filter semantics describe what 2GIS has listed, not the actual web
        # presence of an organization. No contact field is requested/returned.
        status = 'Сайт не указан в 2ГИС' if missing_site else 'Наличие сайта не проверено'
        seen.add(identifier)
        cards.append({'name': name, 'category': category[:300], 'city': city_match,
                      'source': '2ГИС', 'status': status,
                      'url': 'https://2gis.ru/firm/' + identifier,
                      'attribution_url': ATTRIBUTION_URL})
    return cards


def find_business_candidates(niche, city, count=5, source='2gis', missing_site=True, *, status_only=False, website_filter=None):
    """Read-only directory lookup; no persistence or automatic outreach.

    Modes (operator environment only): manual (default), test (technical
    connectivity check without showing records), licensed (only where the
    license expressly permits showing these records here; never subscribe
    or upgrade automatically). Providers other than 2GIS are manual-only.
    """
    niche, city = _safe_input(niche), _safe_input(city)
    if not niche or not city:
        return _result('Укажи название категории и город, без контактных данных: «Автосервис | Уфа».')
    if isinstance(count, str) and re.fullmatch(r'[1-5]', count.strip()):
        count = int(count)
    if type(count) is not int or not 1 <= count <= MAX_RESULTS:
        return _result('За один запрос можно открыть от 1 до 5 карточек.')
    if type(missing_site) is not bool:
        return _result('Нужно явно выбрать, проверять ли наличие сайта.')
    if website_filter is None:
        website_filter = 'missing' if missing_site else 'all'
    if website_filter not in ('all', 'missing', 'listed'):
        return _result('Выбери фильтр сайта.')
    # This additional filter is used only for the authorized technical test;
    # normal licensed displays retain their existing safe status labels.
    if not status_only and website_filter == 'listed':
        return _result('Этот фильтр доступен в режиме проверки интеграции.')
    provider = SOURCES.get(source.strip().casefold()) if isinstance(source, str) else None
    if provider is None:
        return _result('Выбери 2ГИС, Яндекс Карты или Яндекс Исполнители.')
    links = _manual_links(provider, niche, city)

    if provider == 'yandex_maps':
        return _result('В Яндекс Картах можно вручную открыть карточки организаций. '
                       'Условия API требуют показывать результаты на карте Яндекса; автоматического списка здесь нет.', links)
    if provider == 'yandex_services':
        return _result('Открой личный кабинет Яндекс Исполнителей и вкладку «Поиск заказов» — «Новые». '
                       'Сервис подбирает объявления по твоим категориям и районам; NOVA не копирует профили '
                       'и не отправляет отклики автоматически.', links)

    key = os.getenv('NOVA_2GIS_API_KEY', '').strip()
    mode = os.getenv('NOVA_2GIS_MODE', 'manual').strip().casefold()
    if not key:
        return _result('API-ключ 2ГИС не подключён. Демо-ключ выдаётся в личном кабинете один раз на месяц '
                       'для тестирования. Пока открой официальный поиск вручную.', links)
    if mode == 'test':
        expiry = configured_demo_expiry()
        if expiry and expiry < date.today():
            return _result('По указанной в настройках дате срок демо-ключа 2ГИС истёк. '
                           'Проверка API остановлена. Открой кабинет 2ГИС.', links)
    if mode not in ('test', 'licensed'):
        return _result('2ГИС доступен вручную. API включается только в явно выбранном тестовом режиме '
                       'или при лицензии, разрешающей такой показ данных в NOVA.', links)
    if status_only and mode == 'licensed':
        # The Mini App is a new presentation surface. Restrict its use to an
        # integration status and official links until separately authorized.
        return _result('Ключ 2ГИС настроен. В Mini App доступен официальный поиск вручную; '
                       'автоматическая выдача требует подходящей лицензии для этого приложения.', links)
    params = {'q': f'{niche} {city}', 'key': key, 'type': 'branch', 'page': 1,
              'page_size': count, 'fields': 'items.rubrics,items.adm_div',
              'locale': 'ru_RU', 'search_type': 'one_branch'}
    if website_filter != 'all':
        params['has_site'] = 'false' if website_filter == 'missing' else 'true'
    try:
        payload = _mapping(_request_places(params))
        code = _mapping(payload.get('meta')).get('code')
        if code not in (200, '200'):
            raise _ProviderFailure(code if isinstance(code, (str, int)) else 'format')
        result = payload.get('result')
        if not isinstance(result, dict):
            raise _ProviderFailure('format')
        items = result.get('items')
        if items is None and result.get('total') == 0:
            items = []
        if not isinstance(items, list):
            raise _ProviderFailure('format')
    except _ProviderFailure as exc:
        return _result(_status_note(exc.status), links)
    # Tests can substitute the request seam; never disclose exception details.
    except HTTPError as exc:
        status = exc.code
        exc.close()
        return _result(_status_note(status), links)
    except (URLError, OSError, ValueError, TypeError, RecursionError):
        return _result('Не удалось получить проверенный ответ 2ГИС. Открой официальный поиск вручную.', links)

    if mode == 'test':
        return _result('Тест Places API 2ГИС прошёл: получен корректный ответ. '
                       'Демо-доступ предназначен для проверки интеграции, поэтому карточки не выводятся. '
                       'Для рабочей выдачи потребуется подходящая лицензия.', links)
    cards = _cards(items, city, count, missing_site)
    if not cards:
        return _result('В этом ответе 2ГИС нет проверенных карточек для выбранного города и фильтра. '
                       'Это не означает, что таких организаций нет.', links)
    return _result(
        'Это справочные карточки организаций 2ГИС, не заявки на разработку и не подтверждённые клиенты. '
        'Отсутствие сайта в карточке не означает, что у бизнеса нет сайта или что ему нужны услуги.',
        links, cards
    )
