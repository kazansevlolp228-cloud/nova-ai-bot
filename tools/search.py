import httpx
import re
from html import unescape
from urllib.parse import quote, urlparse
from bs4 import BeautifulSoup


BLOCKED = (
    "порнография", "эротика", "porn", "xxx",
    "фильм", "кино", "сериал", "свадеб",
    "реклама", "купить", "бесплатно",
    "генератор фотографий", "романтическ"
)


def clean(text):
    text = re.sub(r"<[^>]+>", "", unescape(text or ""))
    return " ".join(text.split())


def words(text):
    return set(re.findall(r"[а-яёa-z0-9]+", text.lower()))


def relevant(title, description, query):
    combined = (title + " " + description).lower()
    query_words = words(query)
    title_words = words(title)
    all_words = words(combined)

    if not query_words:
        return False

    if any(word in combined for word in BLOCKED):
        return False

    title_matches = len(query_words & title_words)
    total_matches = len(query_words & all_words)

    return (
        title_matches / len(query_words) >= 0.6
        or total_matches / len(query_words) >= 0.8
    )


def search_web(query, max_results=5):
    results = []
    seen = set()

    try:
        response = httpx.get(
            "https://ru.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": query,
                "srlimit": 10,
                "format": "json"
            },
            headers={"User-Agent": "NOVA-AI/1.0"},
            timeout=30
        )
        response.raise_for_status()

        items = response.json().get("query", {}).get("search", [])

        for item in items:
            title = clean(item.get("title", ""))
            description = clean(item.get("snippet", ""))

            if not relevant(title, description, query):
                continue

            url = (
                "https://ru.wikipedia.org/wiki/"
                + quote(title.replace(" ", "_"))
            )

            if url not in seen:
                seen.add(url)
                results.append((title, description, url))

    except Exception as error:
        print("Wikipedia:", error)

    try:
        response = httpx.get(
            "https://puri.li/api/search",
            params={"q": query, "page": 1},
            headers={"User-Agent": "NOVA-AI/1.0"},
            timeout=30
        )
        response.raise_for_status()

        for item in response.json().get("results", []):
            title = clean(item.get("title", ""))
            description = clean(item.get("description", ""))
            url = item.get("url", "")

            if not relevant(title, description, query):
                continue

            parsed = urlparse(url)

            if parsed.scheme != "https" or not parsed.hostname:
                continue

            if url not in seen:
                seen.add(url)
                results.append((title, description, url))

    except Exception as error:
        print("Purili:", error)

    if not results:
        return "По запросу подходящих результатов не найдено."

    return "\n\n".join(
        f"Заголовок: {title}\n"
        f"Описание: {description}\n"
        f"Источник: {url}"
        for title, description, url in results[:max_results]
    )


def read_page(url, max_chars=5000):
    """Безопасно извлекает текст публичной веб-страницы."""

    parsed = urlparse(url)

    if parsed.scheme != "https" or not parsed.hostname:
        return "Ошибка: разрешены только HTTPS-страницы."

    try:
        response = httpx.get(
            url,
            headers={"User-Agent": "NOVA-AI/1.0"},
            timeout=20,
            follow_redirects=True
        )
        response.raise_for_status()

        final_url = urlparse(str(response.url))

        if final_url.scheme != "https" or not final_url.hostname:
            return "Ошибка: недопустимый адрес страницы."

        content_type = response.headers.get("content-type", "")

        if "text/html" not in content_type:
            return "Страница не содержит HTML-текст."

        soup = BeautifulSoup(response.text, "html.parser")

        for element in soup([
            "script", "style", "nav", "footer",
            "header", "aside", "noscript"
        ]):
            element.decompose()

        title = soup.title.get_text(" ", strip=True) if soup.title else "Без названия"
        content = soup.get_text(" ", strip=True)
        content = re.sub(r"\s+", " ", content)

        return (
            f"Заголовок: {title}\n"
            f"Адрес: {response.url}\n\n"
            f"{content[:max_chars]}"
        )

    except Exception as error:
        return "Ошибка чтения страницы: " + str(error)
