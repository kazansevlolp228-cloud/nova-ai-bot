"""Find public business pages as prospecting leads; never contact them."""

import re
from html import unescape
from urllib.parse import urlparse

import httpx


MAX_LEADS = 20
SEARCH_URL = "https://puri.li/api/search"
USER_AGENT = "NOVA-AI/1.0 (public business search)"


def parse_lead_request(text):
    """Return (count, search phrase), or None when this is not a lead request."""
    normalized = (text or "").strip()
    start = re.match(
        r"^(?:найди|поищи|подбери)\s+(?:(?:мне|пожалуйста)\s+)?"
        r"(?:(?:\d{1,2}\s+)?(?:потенциальных\s+)?клиент(?:а|ов)?|"
        r"(?:\d{1,2}\s+)?лид(?:а|ов)?|(?:\d{1,2}\s+)?заказчик(?:а|ов)?)\b",
        normalized,
        re.IGNORECASE,
    )
    if not start:
        return None

    count_match = re.search(
        r"\b(\d{1,2})\s*(?:клиент(?:а|ов)?|лид(?:а|ов)?|заказчик(?:а|ов)?)\b"
        r"|\b(?:клиент(?:а|ов)?|лид(?:а|ов)?|заказчик(?:а|ов)?)\s+(\d{1,2})\b",
        normalized,
        re.IGNORECASE,
    )
    count = int(next(group for group in count_match.groups() if group)) if count_match else 10
    count = max(1, min(MAX_LEADS, count))

    phrase = normalized[start.end():]
    phrase = re.sub(
        r"\b\d{1,2}\s*(?:клиент(?:а|ов)?|лид(?:а|ов)?|заказчик(?:а|ов)?)\b"
        r"|\b(?:клиент(?:а|ов)?|лид(?:а|ов)?|заказчик(?:а|ов)?)\s+\d{1,2}\b",
        " ", phrase, flags=re.IGNORECASE,
    )
    phrase = re.sub(r"\b(?:например|примерно|около|штук|компаний|организаций)\b", " ", phrase, flags=re.IGNORECASE)
    phrase = re.sub(r"\bсаллон\b", "салон", phrase, flags=re.IGNORECASE)
    phrase = re.sub(r"\s+", " ", phrase).strip(" ,.;:-")
    if not phrase:
        return count, ""
    return count, phrase[:160]


def _clean(value):
    value = unescape(re.sub(r"<[^>]+>", " ", str(value or "")))
    return re.sub(r"\s+", " ", value).strip()


def _valid_public_url(value):
    parsed = urlparse(str(value or ""))
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    return not (
        host in {"localhost", "127.0.0.1", "::1"}
        or host.endswith((".local", ".internal", ".localhost"))
    )


def _search(query, page, client):
    response = client.get(SEARCH_URL, params={"q": query, "page": page})
    response.raise_for_status()
    payload = response.json()
    items = payload.get("results", [])
    if not isinstance(items, list):
        return []
    return items


def find_business_leads(phrase, limit=10):
    """Search public web results and return a source-linked, bounded lead list."""
    phrase = re.sub(r"\s+", " ", (phrase or "")).strip()
    if not phrase:
        return "Укажи нишу и город, например: «найди клиентов 20 салон красоты Уфа»."
    limit = max(1, min(MAX_LEADS, int(limit)))

    queries = [
        phrase,
        f"{phrase} контакты",
        f"{phrase} официальный сайт",
    ]
    found = []
    seen = set()

    try:
        with httpx.Client(
            headers={"User-Agent": USER_AGENT},
            timeout=httpx.Timeout(15.0, connect=7.0),
            follow_redirects=True,
        ) as client:
            for query in queries:
                for page in (1, 2):
                    for item in _search(query, page, client):
                        title = _clean(item.get("title"))
                        description = _clean(item.get("description"))
                        url = str(item.get("url", "")).strip()
                        if not title or not _valid_public_url(url):
                            continue
                        parsed = urlparse(url)
                        canonical = f"{parsed.hostname.lower()}{parsed.path.rstrip('/') or '/'}"
                        if canonical in seen:
                            continue
                        seen.add(canonical)
                        found.append({
                            "title": title[:140],
                            "description": description[:260],
                            "url": url[:500],
                        })
                        if len(found) >= limit:
                            break
                    if len(found) >= limit:
                        break
                if len(found) >= limit:
                    break
    except (httpx.HTTPError, ValueError, TypeError):
        if not found:
            return (
                "Не получилось выполнить публичный веб-поиск сейчас. "
                "Попробуй ещё раз позже или напиши нишу и город короче."
            )

    if not found:
        return f"По запросу «{phrase}» публичные бизнес-страницы не нашлись. Попробуй изменить формулировку."

    lines = [f"🔎 Потенциальные клиенты: {len(found)} из {limit}", f"Запрос: {phrase}", ""]
    for index, lead in enumerate(found, 1):
        lines.append(f"{index}. {lead['title']}")
        if lead["description"]:
            lines.append(f"   {lead['description']}")
        lines.append(f"   Источник: {lead['url']}")

    lines.extend([
        "",
        "Это найденные публичные страницы организаций; актуальность и соответствие запросу проверь перед обращением.",
        "NOVA не отправляла им сообщения и не собирала личные контакты.",
    ])
    return "\n".join(lines)

