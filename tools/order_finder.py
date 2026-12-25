"""Fresh, explicitly requested freelance work. No contact or outbound messaging."""
from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from html import unescape
from urllib.parse import urlsplit, urlunsplit

DEFAULT_LIMIT = 5
MAX_LIMIT = 10
WINDOW_DAYS = 7
_PUBLISHER_TZ = timezone(timedelta(hours=3))
DEFAULT_TOPIC = "сайты, Telegram-боты и автоматизация"
_COMMAND = re.compile(r"^/leads(?:@[a-zA-Z0-9_]+)?(?=\s|$)\s*", re.I)
_INTENT = re.compile(
    r"^(?:пожалуйста[, ]+)?(?:найди|поищи|подбери|ищи|покажи|найти|поиск)\s+"
    r"(?:(?:мне|нам|пожалуйста|до|ещ[её]|настоящих|публичные|потенциальных|"
    r"новых|свежих|свежие|открытые|открытых|\d{1,4})\s+){0,6}"
    r"(?:клиент(?:а|ов|ы)?|лид(?:а|ов|ы)?|заказчик(?:а|ов|и)?|заказ(?:ы|а|ов)?)\b", re.I
)
_TOPICS = {
    "web": re.compile(r"сайт|лендинг|лэндинг|landing|интернет[- ]магазин|PWA|веб[- ]?(?:дизайн|сервис|разраб|платформ|приложени|портал)|веб(?=[- ]+и[- ])|вордпресс|wordpress|тильд|tilda|website|web[- ]?site", re.I),
    "bot": re.compile(r"(?<![а-яa-z])(?:[а-яa-z]+[- ])?бот(?:ы|ов|а|у|ом|е|ам|ами|ах)?\b|чатбот|telegram[- ]?bot|mini[- ]?app|мини[- ]?(?:апп|приложени)", re.I),
    "calc": re.compile(r"калькулятор|калькуляци[яию]|calculator", re.I),
    "auto": re.compile(r"автоматизац|автоматизир|автоворонк|интеграц|интегрир|\bcrm\b|\bn8n\b|автоматик", re.I),
}
_REQUEST = re.compile(
    r"\b(?:ищ[уе]м?|требует(?:ся|ься)|требуются|нуж(?:ен|на|но|ны)|необходим[аоы]?|"
    r"надо|нужно|подбираем|хотим|заказываю|закажу|ищем подрядчика|рассмотрим предложения|"
    r"сделать|настроить|создать|разработать|реализовать|собрать|доработать|"
    r"want to hire|looking for|we need|need (?:a|an|help))\b", re.I
)
_EXCLUDE = re.compile(
    r"исполнител[ья] (?:уже )?найден|(?:нашли|наш[её]л) исполнител|отклики? (?:не принима|закры)|"
    r"(?:при[её]м|сбор) (?:откликов|заявок|предложений) (?:заверш|закры|останов)|"
    r"(?:проект|заказ|задание|тендер|вакансия|конкурс) (?:уже )?(?:закрыт|отмен|заверш|в архиве)|"
    r"не\s*актуальн|не (?:ищем|ищу|нужен|нужна)\b|ваканси[ияю]|в штат\b|резюме|"
    r"предлага[юе]м? (?:свои )?услуги|(?:создам|сделаю|разработаю) (?:для вас |вам )?(?:сайт|бот|лендинг)|ищу (?:работу|заказы|заказчиков)|"
    r"ставк[аи] на спорт|онлайн[- ]?казино|18\+|adult[- ]|взлом|фишинг|стилер|фишингов|"
    r"рассылк[аиу] спама|массов[а-я]+ (?:нежелательн[а-я]+ )?рассылк|"
    r"project (?:is )?(?:closed|cancelled)|no longer accepting|accepting no more", re.I
)
# A website mentioned as the place of manual work isn't a development request.
# This guards broad search terms such as «сайты» against unrelated vacancies,
# promotion services, and low-signal job listings that merely mention a site.
_MANUAL_TITLE = re.compile(
    r"^(?:помощник|ассистент|сотрудник|оператор|куратор|менеджер|специалист по проверке)\b|"
    r"провер[кя]\w* (?:скидок|промокод)|заполнени[ея] (?:товарных|карточек)|"
    r"перепечатк|прослушивани|подработк", re.I)
_MARKETING_TITLE = re.compile(
    r"(?:^|\b)(?:seo|сео|smm|смм)[- ]|"
    r"продвижени|рекламн|ведение групп|ведение рекламы|лидогенераци|"
    r"контекстн\w* реклам|таргет|маркетинг", re.I)
_DEV_ACTION = re.compile(
    r"разработ|созда(?:ть|ни)|сдела(?:ть|ни)|внедр|интегр|настрой|настрои|"
    r"собра(?:ть|ни)|передел|доработ|реализ|редизайн|верст(?:к|а)|"
    r"в[её]рст|исправ|почин|перенос|перенес|программир|разработчик|веб-дизайн|"
    r"build|develop|implement|design|automate", re.I)
_ARTIFACT_START = re.compile(
    r"^(?:новый |нужен |нужна |необходим[аоы]? )?"
    r"(?:сайт\b|лендинг\b|интернет[- ]магазин\b|(?:чат[- ]?|телеграм[- ]?|telegram[- ]?)бот\b|"
    r"веб[- ]|приложение\b|(?:AI,? )?веб\b|калькулятор\b|CRM\b|автоматизация\b)", re.I)
# Keep data going to the drafter scoped to the task, not to people's contact details.
_CONTACT = re.compile(r"[\w.+%-]+@[\w.-]+\.[a-zа-я]{2,}|(?<!\w)@[\w]{3,}|"
                      r"(?:https?://|t\.me/)\S+|(?<!\w)(?:\+?7|8)[ ()\d.-]{9,}\d(?!\w)", re.I)
_CONTROL = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
# Primary, single-project links only. No search pages, organisation cards or arbitrary websites.
_POST_PATH = {
    "workspace.ru": r"/tenders/[a-zA-Z0-9][a-zA-Z0-9_-]*-\d+/?",
    "fl.ru": r"/projects/\d+(?:/[^/]*)?/?",
    "freelancehunt.com": r"/(?:[a-z]{2}/)?project/[^/]+/\d+\.html/?",
    "freelance.ru": r"/(?:task/view/[1-9]\d*/?|projects/[^/]+/[^/]+[-/]\d+\.html/?)",
    "kwork.ru": r"/projects/\d+(?:/[^/]*)?/?",
    "weblancer.net": r"/(?:[a-z]{2}/)?freelance/[^/]+/[^/]+-\d+/?",
    "freelansim.ru": r"/tasks/\d+/?",
    "freelance.habr.com": r"/tasks/\d+/?",
}
_STOP = set("и или а мне для на по в во от из за к до поищи найти есть нужны надо подбери "
            "сделай сделают делать сделать создание создают создание нужен нужен хотят хочу которые "
            "которым которым нужен заказ заказчик проект разработка разработку услуги услугу услуг "
            "проектов потенциальных россии россия россию всей всему пожалуйста под сайт сайтов ищут бизнес для по каждый каждого "
            "найди для по несколько меня новые новый новые свежие открытые заказы заявки работа "
            "текст тексты каждому каждого с откликом откликами отклик сгенерируй "
            "телеграм telegram мини app веб web landing page".split())


def search_order_candidates(query, limit=20):
    from tools.order_sources import search_order_candidates as search
    return search(query, limit=limit)


def generate_order_drafts(query, leads):
    from tools.order_drafts import generate_order_drafts as draft
    return draft(query, leads)


def parse_order_request(text) -> bool:
    """Only explicit lead/order-search imperatives, never general chat or /search."""
    if not isinstance(text, str):
        return False
    return bool(_COMMAND.match(text.strip()) or _INTENT.match(text.strip()))


def _clean(value, size):
    if not isinstance(value, str):
        return ""
    value = unescape(value[: size * 4])
    value = re.sub(r"<[^>]{0,255}>", " ", value)
    value = _CONTACT.sub("", value)
    return " ".join(_CONTROL.sub(" ", value).split())[:size].strip()


def _parse(raw):
    if not isinstance(raw, str) or len(raw) > 400:
        raise ValueError("Сократи запрос до 400 символов.")
    raw = raw.strip()
    start = _COMMAND.match(raw) or _INTENT.match(raw)
    if not start:
        raise ValueError("Напиши, например: /leads 5 Telegram-боты.")
    # Only numbers immediately in the command, not budgets or technology names (1С).
    prefix = start.group(0)
    tail = raw[start.end():].strip(" ,:|")
    count = re.search(r"\b(\d{1,4})\b", prefix)
    if not count:
        count = re.match(r"^(\d+)(?=\s|[,:|]|$)", tail)
        if count:
            tail = tail[count.end():].lstrip(" ,:|")
    count = int(count.group(1)) if count else DEFAULT_LIMIT
    if not 1 <= count <= MAX_LIMIT:
        raise ValueError(f"За один поиск можно запросить от 1 до {MAX_LIMIT} заказов.")
    if _CONTACT.search(tail):
        raise ValueError("Для поиска достаточно темы без телефонов, ссылок или адресов почты.")
    tail = re.sub(r"^(?:для|на|по)\s+", "", tail.strip(), flags=re.I)
    # Drafts are always included. Conversational instructions about the reply
    # itself must not accidentally become search filters.
    tail = re.split(
        r"[,;]?\s+(?:и\s+)?(?:(?:для\s+кажд(?:ого|ой)|кажд(?:ому|ой)|к\s+каждому)\s+)?"
        r"(?:напиши|составь|подготовь|с?генери(?:руй|ровать)|с?генераци[яю]|"
        r"написать|подготовить|составить)\b|[,;]?\s+и\s+(?:тексты?|черновики?|отклики?)\b",
        tail, maxsplit=1, flags=re.I)[0].strip(" ,.")
    tail = _clean(tail, 150)
    return count, tail or DEFAULT_TOPIC


def _link(value):
    if not isinstance(value, str) or len(value) > 1000 or re.search(r"\s|[\\\x00-\x1f]", value):
        return ""
    try:
        p = urlsplit(value)
        host = (p.hostname or "").lower().removeprefix("www.")
        if p.scheme != "https" or p.username or p.password or p.port not in (443, None):
            return ""
        if re.fullmatch(_POST_PATH.get(host, r"(?!)"), p.path, re.I):
            return urlunsplit(("https", p.hostname.lower(), p.path, "", ""))
    except (ValueError, UnicodeError):
        return ""
    return ""


def _day(value):
    if isinstance(value, datetime):
        return value.astimezone(_PUBLISHER_TZ).date() if value.tzinfo else value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or len(value) > 50:
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return parsed.astimezone(_PUBLISHER_TZ).date() if parsed.tzinfo else parsed.date()
    except ValueError:
        return None


def _tags(text):
    return {key for key, pattern in _TOPICS.items() if pattern.search(text)}


def _development_tags(title, excerpt, publisher_call):
    """Require a build/change deliverable, not simply presence of a topic word."""
    if _MANUAL_TITLE.search(title):
        return set()
    title_tags = _tags(title)
    # A primary promotion brief is intentionally unsupported. A mixed brief may
    # qualify only when its own title clearly also asks for development.
    if _MARKETING_TITLE.search(title) and not (_DEV_ACTION.search(title) and title_tags):
        return set()
    tags = set()
    if title_tags and (_DEV_ACTION.search(title)
                       or (_ARTIFACT_START.search(title) and (publisher_call or _REQUEST.search(excerpt)))):
        tags.update(title_tags)
    for clause in re.split(r"(?<=[.!?;])\s+|\s*\|\s*", excerpt):
        # A development action and intended artifact must both be in this
        # clause. Never accept mere terms about job location or a used tool.
        if _DEV_ACTION.search(clause):
            tags.update(_tags(clause))
    return tags


def _specific_terms(query):
    if not query or query == DEFAULT_TOPIC:
        return []
    tokens = re.findall(r"[a-zа-яё][a-zа-яё0-9]{2,}", query.lower())
    return [t[:max(3, len(t)-2)] for t in tokens
            if t not in _STOP and not _tags(t)
            and not t.startswith(("клиент", "заказ", "разработ", "программист", "исполнител"))][:8]


def qualify_orders(candidates, query="", limit=DEFAULT_LIMIT, *, today=None, confirmed_only=False):
    """Filter supplied metadata; dates and evidence are never inferred from when we searched."""
    today = today or datetime.now(_PUBLISHER_TZ).date()  # publisher local calendar
    wanted = set(_TOPICS) if query == DEFAULT_TOPIC else _tags(query)
    specific = _specific_terms(query)
    selected, urls, titles = [], set(), set()
    for c in candidates:
        if not isinstance(c, Mapping):
            continue
        url = _link(c.get("url"))
        day = _day(c.get("published_at"))
        if not url or not day or not today - timedelta(days=WINDOW_DAYS - 1) <= day <= today:
            continue
        title = _clean(c.get("title"), 150)
        excerpt = _clean(c.get("excerpt") or c.get("description"), 800)
        summary = (title + ". " + excerpt).strip()
        is_open = c.get("source_verified") is True and c.get("status") == "open"
        deadline = _day(c.get("deadline"))
        publisher_call = (is_open and urlsplit(url).hostname in {"workspace.ru", "www.workspace.ru"}
                          and c.get("status_basis") == "publisher_catalog" and deadline is not None
                          and deadline >= today)
        tags = _development_tags(title, excerpt, publisher_call)
        if ((confirmed_only and not is_open) or not title or not tags or (wanted and not tags & wanted)
                or any(stem not in summary.lower() for stem in specific)
                or _EXCLUDE.search(summary)
                or str(c.get("status", "")).lower() in {"closed", "archived", "cancelled", "completed"}
                or (deadline is not None and deadline < today)
                or (not publisher_call and not _REQUEST.search(summary))):
            continue
        # Same FL project may be indexed under different slugs / tracking parameters.
        parts = urlsplit(url)
        path_ids = re.findall(r"(?<!\d)(\d{3,})(?!\d)", parts.path)
        identity = (parts.hostname.removeprefix("www."), path_ids[0] if parts.hostname.endswith("fl.ru") and path_ids else parts.path.rstrip("/"))
        title_key = re.sub(r"\W+", " ", title.casefold()).strip()
        if identity in urls or title_key in titles:
            continue
        urls.add(identity)
        titles.add(title_key)
        sentences = [s.strip() for s in re.split(r"(?<=[.!?;])\s+|\s*\|\s*", summary) if s.strip()]
        quote = next((s for s in sentences if _REQUEST.search(s) and _tags(s)), None)
        quote = quote or next((s for s in sentences if _REQUEST.search(s)), title)
        selected.append(dict(title=title, excerpt=excerpt, evidence=quote[:230], url=url,
                             source=parts.hostname.removeprefix("www."), published_at=day.isoformat(),
                             deadline=deadline.isoformat() if deadline else "",
                             eligibility=_clean(c.get("eligibility"), 180),
                             budget=_budget(c.get("budget"), is_open and c.get("budget_source") == "publisher"),
                             status="open" if is_open else "unknown"))
    selected.sort(key=lambda c: (c["status"] == "open", c["published_at"]), reverse=True)
    return selected[:max(0, min(int(limit), MAX_LIMIT))]


def _budget(value, verified):
    """Only publisher-stated budget; never estimate a price from a title."""
    unknown = "Не указан; нужна оценка после уточнения ТЗ."
    if not verified or not isinstance(value, str):
        return unknown
    money = _clean(value, 95)
    if re.fullmatch(r"(?:по договор[её]нности|договорная(?: цена| стоимость)?|договорной(?: бюджет)?)", money, re.I):
        return "В объявлении: " + money
    if not re.fullmatch(
        r"(?:(?:бюджет:|от|до|около) )?[\d ]{1,15}(?:[.,]\d{1,2})?"
        r"(?:(?:[–—-]| до ) *[\d ]{1,15}(?:[.,]\d{1,2})?)? *(?:₽|руб(?:\.|лей)?|RUB|USD|EUR|\$|€)",
        money, re.I,
    ):
        return unknown
    return "Указан в объявлении: " + money


def _card_analysis(lead):
    """Explicit task scope, followed by proposed actions and conditional value."""
    evidence = lead["evidence"].rstrip(".;: ")
    source_text = (lead["title"] + " " + lead["excerpt"]).casefold()
    problem = f"Что просит заказчик (по объявлению): «{evidence}». Необходимость других изменений не установлена."
    tags = _tags(source_text)
    if re.search(r"прокат|аренд[аыу]", source_text) and "web" in tags:
        solution = ("Предложение: согласовать каталог, параметры аренды и сценарий бронирования; "
                    "после этого сделать сайт и необходимые интерфейсы.")
        value = "Может упростить выбор, бронирование и обработку заявок на аренду."
    elif "calc" in tags:
        tasks = ["выяснить исходные данные и правила расчёта",
                 "проверить прототип калькулятора на примерах заказчика"]
        if re.search(r"кабинет", source_text):
            tasks.append("согласовать сценарии кабинетов и доступ пользователей")
        if re.search(r"(?:смс|\bsms\b)", source_text):
            tasks.append("уточнить назначение СМС-модуля")
        solution = "Предложение: " + "; ".join(tasks) + "."
        value = "Может сократить ручные расчёты; точность зависит от согласованных формул."
    elif "bot" in tags:
        solution = "Предложение: уточнить сценарии диалога, действия бота и необходимые интеграции, затем собрать прототип."
        value = "Может упростить повторяющиеся действия и обработку типовых запросов."
    elif "auto" in tags:
        solution = ("Предложение: описать текущий процесс, источник данных и правила исключений, "
                    "проверить небольшую автоматизацию на примерах.")
        value = "Может уменьшить объём ручной работы в согласованном процессе."
    else:
        solution = ("Предложение: уточнить страницы, пользовательские действия, содержание и технические требования; "
                    "затем подготовить прототип интерфейса.")
        value = "Может сделать заказанный продукт понятнее пользователям; результат проверяется на реальных сценариях."
    return problem, solution, value


_NO_SEND = "Никому не писал. Перед откликом проверь условия участия на странице заказа."
_LOCAL_DRAFT_PREFIX = "Черновик без ИИ, по тексту заявки:\n"


def _split_draft(value):
    """Separate the status label from the full copy-ready draft."""
    draft = value.strip()[:850] if isinstance(value, str) else ""
    if draft.startswith(_LOCAL_DRAFT_PREFIX):
        return draft[len(_LOCAL_DRAFT_PREFIX):].strip(), "Черновик без ИИ, по тексту заявки"
    if draft.startswith("Черновик отклика:\n"):
        draft = draft[len("Черновик отклика:\n"):].strip()
    return (draft, "Черновик отклика") if draft else ("", "Черновик недоступен")


def _run_cards(raw, *, confirmed_only):
    result = {"summary": "", "cards": [], "note": _NO_SEND, "warnings": []}
    try:
        count, phrase = _parse(raw)
    except ValueError as exc:
        result.update(summary=str(exc), note="")
        return result
    try:
        candidates = search_order_candidates(phrase, limit=min(30, max(16, 3 * count)))
    except RuntimeError as err:
        public = getattr(err, "user_message", "")
        result["summary"] = public if isinstance(public, str) and public else "Поиск заказов не выполнен: источник недоступен. Попробуй позже."
        result["note"] = ""
        return result
    warnings = [w[:240] for w in getattr(candidates, "warnings", ()) if isinstance(w, str) and w.strip()][:3]
    partial = ("\nЧасть источников недоступна: " + " ".join(warnings)) if warnings else ""
    result["warnings"] = warnings
    qualifies = qualify_orders(candidates, phrase, count, confirmed_only=confirmed_only)
    if not qualifies:
        detail = " с подтверждённым приёмом откликов" if confirmed_only else ""
        result["summary"] = (
            f"По теме «{phrase}» за последние {WINDOW_DAYS} дней подходящих публичных заказов{detail} не нашлось. "
            "Объявления без даты, закрытые проекты и предложения самих исполнителей не включены. "
            "Попробуй другую тему, например /leads 5 сайты." + partial
        )
        result["note"] = ""
        return result
    drafts = generate_order_drafts(phrase, qualifies)
    result["summary"] = f"По теме «{phrase}»: {len(qualifies)} из {count} запрошенных. Окно поиска: {WINDOW_DAYS} дней.{partial}"
    for idx, lead in enumerate(qualifies):
        status_label = "приём откликов подтверждён источником" if lead["status"] == "open" else "проверь, ещё ли принимают отклики"
        draft, draft_label = _split_draft(drafts[idx] if idx < len(drafts) else "")
        problem, solution, value = _card_analysis(lead)
        result["cards"].append(dict(lead, status_label=status_label, draft=draft, draft_label=draft_label,
                                    problem=problem, solution=solution, value=value))
    return result


def run_order_search_cards(raw: str) -> dict:
    """Detailed grounded cards only for confirmed open, public project requests."""
    return _run_cards(raw, confirmed_only=True)


def run_order_search(raw: str) -> str:
    """Legacy text interface. Explicit unverified orders remain clearly marked."""
    found = _run_cards(raw, confirmed_only=False)
    result = [found["summary"]]
    for idx, lead in enumerate(found["cards"]):
        details = ""
        if lead["deadline"]:
            details += f"Срок приёма: {lead['deadline']}\n"
        if lead["eligibility"]:
            details += f"Условия участия: {lead['eligibility']}\n"
        result.append(f"{idx+1}. {lead['title']}\nОпубликовано: {lead['published_at']} · {lead['status_label']}\n"
                      f"{details}Из запроса: «{lead['evidence']}»\nИсточник: {lead['url']}\n"
                      + (lead["draft_label"] + ":\n" + lead["draft"] if lead["draft"] else "Черновик недоступен."))
    if found["note"]:
        result.append(found["note"])
    return "\n\n".join(result)
