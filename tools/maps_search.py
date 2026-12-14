"""Find indexed public Yandex Maps and 2GIS business-card pages."""

import re
from html import unescape
from urllib.parse import quote, urlparse

import httpx


SEARCH_URL = "https://puri.li/api/search"
MAX_RESULTS = 20
USER_AGENT = "NOVA-AI/1.0 (maps-card search)"


def parse_map_search_request(raw):
    """Parse the explicit format: niche | city | result count."""
    parts = [part.strip() for part in (raw or "").split("|")]
    if len(parts) != 3:
        return None
    niche, city, count_text = parts
    if not niche or not city or not count_text.isdigit():
        return None
    count = int(count_text)
    if not 1 <= count <= MAX_RESULTS:
        return None
    if len(niche) > 80 or len(city) > 80:
        return None
    return niche, city, count


def _clean(value):
    value = unescape(re.sub(r"<[^>]+>", " ", str(value or "")))
    return re.sub(r"\s+", " ", value).strip()


def _provider(url):
    parsed = urlparse(str(url or ""))
    host = (parsed.hostname or "").lower()
    path = parsed.path.lower()
    if parsed.scheme != "https":
        return None
    if (host == "yandex.ru" or host.endswith(".yandex.ru")) and "/maps/" in path:
        return "Яндекс Карты"
    if (host == "2gis.ru" or host.endswith(".2gis.ru")) and "/firm/" in path:
        return "2ГИС"
    return None


def _query_provider(client, provider, niche, city):
    if provider == "Яндекс Карты":
        query = f"site:yandex.ru {niche} {city}"
    else:
        query = f"site:2gis.ru {niche} {city}"

    matches = []
    seen = set()
    for page in (1, 2):
        response = client.get(SEARCH_URL, params={"q": query, "page": page})
        response.raise_for_status()
        items = response.json().get("results", [])
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url", "")).strip()
            if _provider(url) != provider:
                continue
            canonical_url = url.split("#", 1)[0].split("?", 1)[0].rstrip("/")
            if canonical_url in seen:
                continue
            title = _clean(item.get("title"))
            if not title:
                continue
            seen.add(canonical_url)
            matches.append({
                "provider": provider,
                "title": title[:140],
                "description": _clean(item.get("description"))[:180],
                "url": url[:700],
            })
    return matches


def find_map_cards(niche, city, count):
    """Return source-linked map-card pages; no Maps data is scraped or fabricated."""
    niche = re.sub(r"\s+", " ", (niche or "")).strip()
    city = re.sub(r"\s+", " ", (city or "")).strip()
    if not niche or not city or len(niche) > 80 or len(city) > 80:
        return "Укажи нишу и город, например: салон красоты | Уфа | 20."
    try:
        count = int(count)
    except (TypeError, ValueError):
        return "Количество должно быть числом от 1 до 20."
    if not 1 <= count <= MAX_RESULTS:
        return "За один поиск можно запросить от 1 до 20 карточек."

    yandex, gis = [], []
    failed_sources = []
    try:
        with httpx.Client(
            headers={"User-Agent": USER_AGENT},
            timeout=httpx.Timeout(10.0, connect=5.0),
            follow_redirects=True,
        ) as client:
            for provider in ("Яндекс Карты", "2ГИС"):
                try:
                    matches = _query_provider(client, provider, niche, city)
                except (httpx.HTTPError, ValueError, TypeError):
                    failed_sources.append(provider)
                    continue
                if provider == "Яндекс Карты":
                    yandex = matches
                else:
                    gis = matches
    except httpx.HTTPError:
        failed_sources = ["Яндекс Карты", "2ГИС"]

    # Keep both map sources represented, then use any remaining relevant cards.
    target_yandex = (count + 1) // 2
    target_gis = count // 2
    selected = yandex[:target_yandex] + gis[:target_gis]
    seen = {item["url"] for item in selected}
    for item in yandex[target_yandex:] + gis[target_gis:]:
        if len(selected) >= count:
            break
        if item["url"] not in seen:
            seen.add(item["url"])
            selected.append(item)

    yandex_url = "https://yandex.ru/maps/?text=" + quote(f"{niche} {city}")
    gis_url = "https://2gis.ru/search/" + quote(f"{niche} {city}")
    lines = [
        f"🔎 Карточки по запросу: {niche} · {city}",
        f"Нашлось: {len(selected)} из {count} (Яндекс Карты: {sum(x['provider'] == 'Яндекс Карты' for x in selected)}, 2ГИС: {sum(x['provider'] == '2ГИС' for x in selected)})",
    ]
    if failed_sources:
        lines.append("Часть источников сейчас недоступна: " + ", ".join(failed_sources) + ".")
    for index, item in enumerate(selected, 1):
        lines.append(f"{index}. [{item['provider']}] {item['title']}")
        if item["description"]:
            lines.append(f"   {item['description']}")
        lines.append(f"   Карточка: {item['url']}")

    if not selected:
        lines.append("В поисковом индексе карточки не нашлись. Открой прямой поиск:")
    lines.extend([
        f"Яндекс Карты: {yandex_url}",
        f"2ГИС: {gis_url}",
        "Это ссылки на публичные карточки, найденные в веб-индексе; полноту официальной базы карт они не гарантируют.",
    ])
    return "\n".join(lines)

