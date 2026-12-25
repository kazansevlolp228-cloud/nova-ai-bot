"""Read public, first-party project lists. Never request user-supplied URLs.

Workspace lists publication dates, deadlines and bid status. Freelance.ru lists
publicly visible open tasks with dates. Optional FL.ru RSS provides publication
dates but not current availability. No profiles, link-following, or API keys.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
import os
import re
import threading
import time
from urllib.parse import urljoin, urlsplit
from urllib.request import getproxies, proxy_bypass
import xml.etree.ElementTree as ET

import httpx
from bs4 import BeautifulSoup


FL_RSS = 'https://www.fl.ru/rss/all.xml'
FR_TASKS = 'https://freelance.ru/task'
WS_BASE = 'https://workspace.ru'
WS_WEB = WS_BASE + '/tenders/web-development/'
WS_CRM = WS_BASE + '/tenders/crm/'
WS_APPS = WS_BASE + '/tenders/apps-development/'
WS_ALL = WS_BASE + '/tenders/'
ENDPOINTS = frozenset((FL_RSS, FR_TASKS, WS_ALL, WS_WEB, WS_CRM, WS_APPS))
MAX_BYTES = 2_000_000
MOSCOW = timezone(timedelta(hours=3))
MONTHS = 'января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split()
_WS_PATH = re.compile(r'/tenders/[a-z\d][a-z\d-]*-\d+/?', re.ASCII)
_FL_PATH = re.compile(r'/projects/\d+/(?:[\w.%\-]+(?:\.html)?/?)?', re.ASCII)
_CACHE, _LOCKS = {}, {url: threading.Lock() for url in ENDPOINTS}


class OrderSourceError(RuntimeError):
    """Only a bounded, user-safe status leaves the provider."""
    def __init__(self, message):
        super().__init__(message)
        self.user_message = message


class Candidates(list):
    """List-compatible result carrying nonfatal source failures to the caller."""
    def __init__(self, rows=(), warnings=()):
        super().__init__(rows)
        self.warnings = tuple(warnings)


def _fetch(url):
    if url not in ENDPOINTS:
        raise ValueError('Неизвестный источник')
    proxies = getproxies()
    proxy = None if proxy_bypass(urlsplit(url).hostname) else proxies.get('https') or proxies.get('all')
    with httpx.Client(proxy=proxy, trust_env=bool(proxy), follow_redirects=False,
                      timeout=httpx.Timeout(15, connect=10),
                      headers={'User-Agent':'NOVA/1.0 (public project reader)'}) as client:
        with client.stream('GET', url) as response:
            response.raise_for_status()
            buf = bytearray()
            stop = time.monotonic() + 20
            for block in response.iter_bytes(32_768):
                if time.monotonic() > stop:
                    raise ValueError('Медленный ответ')
                if len(buf) + len(block) > MAX_BYTES:
                    raise ValueError('Слишком большой ответ')
                buf.extend(block)
            return bytes(buf)


def _plain(text, limit=900):
    # Strip markup and strip contact details before displaying or forwarding to a model.
    s = ' '.join(unescape(re.sub(r'<[^>]{0,800}>', ' ', text or '')).split())
    s = re.sub(r'(?:\b(?:https?://|www\.|t\.me/)\S+|\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|(?<!\w)@[\w]{3,}|(?<!\w)(?:\+7|8)[ ()\-]*\d{3}[ ()\-]*\d{3}[ \-]*\d{2}[ \-]*\d{2}(?!\d))', '', s, flags=re.I)
    return ' '.join(s.split())[:limit]


def _ru_date(text):
    bits = text.casefold().split()
    try:
        return date(int(bits[2]), MONTHS.index(bits[1])+1, int(bits[0])) if len(bits) == 3 else None
    except (ValueError, IndexError, OverflowError):
        return None


def _workspace(raw):
    soup = BeautifulSoup(raw, 'html.parser', from_encoding='utf-8')
    listing = soup.select_one('[data-tender-public-list]')
    if listing is None:
        raise ValueError('Формат каталога Workspace не распознан')
    rows = []
    for card in listing.select('[data-tender-card]')[:80]:
        badge = card.select_one('[data-change-status-text="open"]')
        pub = card.select_one('.reference._public')
        link = card.select_one('.b-tender__title a[href]')
        if badge is None or pub is None or link is None:
            continue
        status_text = _plain(badge.get_text(' ', strip=True), 120)
        norm = status_text.casefold().replace('ё','е')
        if norm != 'идет прием заявок' or pub.get_text(strip=True).lower() != 'публичный':
            continue
        path = link['href']
        if not _WS_PATH.fullmatch(path):
            continue
        dates = {}
        for item in card.select('.b-tender__info-item'):
            label = item.select_one('.b-tender__info-item-title')
            value = item.select_one('.b-tender__info-item-text')
            if label and value:
                dates[label.get_text(strip=True).casefold().rstrip(':')] = _ru_date(value.get_text(' ',strip=True))
        published = dates.get('опубликован'); deadline = dates.get('крайний срок приема заявок')
        title = _plain(link.get_text(' ', strip=True), 240)
        if not (title and published and deadline and deadline >= published):
            continue
        rows.append(dict(title=title, excerpt=title, url=urljoin(WS_BASE, path), published_at=published.isoformat(),
                         deadline=deadline.isoformat(), source='Workspace', date_source='publisher',
                         source_verified=True, status='open', status_basis='publisher_catalog',
                         evidence=status_text, eligibility=''))
    return rows


def _rss(raw):
    if b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
        raise ValueError('Неподдерживаемая RSS-лента')
    root = ET.fromstring(raw); channel = root.find('channel')
    if channel is None:
        raise ValueError('Формат RSS не распознан')
    rows = []
    for item in channel.findall('item')[:100]:
        url = urlsplit((item.findtext('link') or '').strip())
        if url.scheme not in ('http','https') or url.netloc.lower() not in ('fl.ru','www.fl.ru') or not _FL_PATH.fullmatch(url.path):
            continue
        try:
            dt = parsedate_to_datetime(item.findtext('pubDate') or '')
            if dt.tzinfo is None:
                continue
            published = dt.astimezone(timezone.utc).isoformat()
        except (ValueError, TypeError, OverflowError):
            continue
        title = _plain(item.findtext('title'), 240); excerpt = _plain(item.findtext('description'))
        if not title or not excerpt:
            continue
        rows.append(dict(title=title, excerpt=excerpt, url='https://www.fl.ru'+url.path,
                         published_at=published, source='FL.ru', date_source='publisher',
                         source_verified=False, status='unknown', status_basis='publisher_feed',
                         evidence=excerpt[:300], eligibility=''))
    return rows


def _freelance_ru(raw):
    soup = BeautifulSoup(raw, 'html.parser', from_encoding='utf-8')
    # Only the public catalog of currently open tasks. Reject changed layouts,
    # gated/premium cards and unlinked previews, rather than inventing a URL.
    heading = soup.select_one('.task-feed-toolbar-title h2')
    listing = soup.select_one('.task-feed-list')
    if not heading or heading.get_text(' ',strip=True).lower() != 'открытые задания' or not listing:
        raise ValueError('Формат каталога Freelance.ru не распознан')
    rows = []
    for card in listing.select('article.task-card')[:80]:
        badges = [b.get_text(' ', strip=True).casefold() for b in card.select('.task-card__badges .task-badge')]
        if badges != ['видно всем']:
            continue
        link = card.select_one('a.task-card__title-link[href]')
        stamp = card.select_one('.task-card__foot-item[title]')
        description = card.select_one('.task-card__desc')
        if not (link and stamp and description and re.fullmatch(r'/task/view/[1-9]\d*/?',link['href'],re.ASCII)):
            continue
        try:
            # Time zone is not specified in the published tag; retain the
            # calendar date exactly rather than inventing a UTC timestamp.
            pub = datetime.strptime(stamp['title'],'%d.%m.%Y %H:%M').date()
        except ValueError:
            continue
        title = _plain(link.get_text(' ',strip=True),240)
        excerpt = _plain(description.get_text(' ',strip=True))
        if title and excerpt:
            rows.append(dict(title=title, excerpt=excerpt, url='https://freelance.ru'+link['href'],
                published_at=pub.isoformat(), source='Freelance.ru', date_source='publisher',
                source_verified=True, status='open', status_basis='publisher_catalog',
                evidence='Открытые задания · Видно всем', deadline='', eligibility=''))
    return rows


def _load(url):
    # Per-endpoint lock + two-minute immutable cache avoids duplicate fetches.
    with _LOCKS[url]:
        cached = _CACHE.get(url)
        if cached and time.monotonic() < cached[0]:
            if cached[2]:
                raise OrderSourceError(cached[2])
            return cached[1]
        label = 'FL.ru' if url == FL_RSS else 'Freelance.ru' if url == FR_TASKS else 'Workspace'
        try:
            raw = _fetch(url)
            rows = _rss(raw) if url == FL_RSS else _freelance_ru(raw) if url == FR_TASKS else _workspace(raw)
        except (ValueError, ImportError, OSError, httpx.HTTPError, ET.ParseError) as err:
            status = err.response.status_code if isinstance(err,httpx.HTTPStatusError) else None
            message = f'{label}: ' + ('доступ ограничен.' if status in {401,403} else 'лимит запросов.' if status == 429 else 'источник временно недоступен.')
            _CACHE[url] = (time.monotonic()+120, (), message)
            raise OrderSourceError(message) from None
        _CACHE[url] = (time.monotonic()+120, rows, '')
        return rows


def _urls(query):
    enabled = {s.strip() for s in os.getenv('NOVA_ORDER_SOURCES','workspace,freelance_ru').lower().split(',') if s.strip()}
    if not enabled or enabled - {'workspace','fl_rss','freelance_ru'}:
        raise OrderSourceError('Проверь настройку NOVA_ORDER_SOURCES: доступны workspace, freelance_ru и fl_rss.')
    urls = []
    if 'workspace' in enabled:
        matched = []
        for pat, endpoint in [(r'сайт|лендинг|landing|сайтостр|wordpress|веб|tilda|website|каталог',WS_WEB),
                              (r'crm|срм|автомати|интеграц|amo|битрикс|n8n',WS_CRM),
                              (r'бот|бота|ботов|телеграм|telegram|mini.?app|приложени',WS_APPS)]:
            if re.search(pat, query,re.I): matched.append(endpoint)
        # Mixed projects can be listed under a different category (e.g. site + app).
        # Reserve one request each for optional feeds; never exceed four sources.
        budget = 4 - len(enabled - {'workspace'})
        urls += matched[:max(0,budget-1)] + [WS_ALL]
    if 'freelance_ru' in enabled: urls.append(FR_TASKS)
    if 'fl_rss' in enabled: urls.append(FL_RSS)
    return urls


def search_order_candidates(query:str, limit:int=20)->list[dict]:
    """Recover <=limit raw candidates, not promises of eligibility or a reply.

    Search topic chooses the catalog(s); caller conducts detailed topic matching.
    A failure is never reported as a successful empty search. Partial failures
    are in the returned list's ``warnings`` attribute.
    """
    if not isinstance(query,str) or len(query)>500: raise ValueError('Некорректный запрос')
    if isinstance(limit,bool) or not isinstance(limit,int) or limit < 1: raise ValueError('Некорректный лимит')
    limit = min(limit,100); urls = _urls(query)
    failures, merged = [], {}
    today = datetime.now(MOSCOW).date()
    terms = [w[:5] for w in re.findall(r'[а-яёa-z0-9]{3,}',query.lower())]
    with ThreadPoolExecutor(max_workers=min(4,len(urls))) as pool:
        futures = [(url,pool.submit(_load,url)) for url in urls]
        for url, future in futures:
            try:
                rows = future.result()
            except OrderSourceError as e:
                failures.append(e.user_message); continue
            for row in rows:
                pub = datetime.fromisoformat(row['published_at'])
                day = pub.astimezone(MOSCOW).date() if pub.tzinfo else pub.date()
                if not 0 <= (today-day).days <= 7: continue
                if row.get('deadline') and date.fromisoformat(row['deadline']) < today: continue
                merged.setdefault(row['url'],row)
    if len(failures) == len(urls):
        raise OrderSourceError('Поиск не выполнен. '+' '.join(dict.fromkeys(failures)))
    def priority(row):
        text = (row['title']+' '+row['excerpt']).casefold()
        return (sum(t in text for t in terms),row['status']=='open',row['published_at'])
    ordered=sorted(merged.values(),key=priority,reverse=True)
    return Candidates([dict(r) for r in ordered[:limit]],dict.fromkeys(failures))
