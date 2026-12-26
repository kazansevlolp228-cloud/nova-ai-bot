import asyncio
import os
import secrets
import time
from collections import defaultdict, deque

from aiogram import Bot, Dispatcher
from aiogram import F
from aiogram.exceptions import TelegramNetworkError
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    Message,
    BufferedInputFile,
    CallbackQuery,
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    WebAppInfo,
    BotCommand,
)
from dotenv import load_dotenv
from urllib.parse import urlparse
import re
import json

load_dotenv()

from core.agent import NovaAgent
from core.web_builder.delivery import build_attachment, site_request
from core.model_usage import get_usage_summary, reset_usage_owner, set_usage_owner
from core.model_config import MODEL_IS_LOCAL, MODEL_NAME, SEND_PERSONAL_CONTEXT_TO_MODEL
from memory.database import clear_user_memory, contains_sensitive_secret, DATA_DIR
from tools.computer_control import action_from_text, execute_approved_action
from tools.workspace_files import create_workspace_text_file, find_project_files, parse_note_request
from tools.order_finder import parse_order_request, run_order_search_cards, _link as verified_order_url
from tools.lead_cards import order_card_text, business_card_text, copy_text_from_draft
from tools.business_sources import find_business_candidates
from core.mini_api import MiniApiError, create_mini_api
from core.lead_history import LeadHistory
from core.company_notebook import CompanyNotebook
from tools.pdf_extract import BoundedPdfBuffer, MAX_BYTES as PDF_MAX_BYTES, PdfInputError, extract_pdf_text
from tools.attachment_help import unsupported_attachment_reply
from tools.maps_search import find_map_cards, parse_map_search_request

TOKEN = os.getenv("BOT_TOKEN")
ALLOWED_USER_IDS = frozenset(
    int(value.strip())
    for value in os.getenv("NOVA_ALLOWED_USER_IDS", "").split(",")
    if value.strip().isdigit()
)
MINI_API_PORT = os.getenv("NOVA_MINI_API_PORT", "").strip()
MINI_APP_URL = os.getenv("NOVA_MINI_APP_URL", "").strip()
parsed_mini_app_url = urlparse(MINI_APP_URL)
if parsed_mini_app_url.scheme != "https" or not parsed_mini_app_url.netloc:
    MINI_APP_URL = ""

if not TOKEN:
    raise RuntimeError("BOT_TOKEN не найден в .env")

bot = Bot(token=TOKEN)
dp = Dispatcher()
nova = NovaAgent()
PENDING_PC_ACTIONS = {}
PENDING_MEMORY_CLEAR = {}
PENDING_WORKSPACE_FILES = {}
PENDING_SITE_GENERATIONS = {}
PENDING_MAP_SEARCH = set()
PDF_TASKS = {}
PDF_LAST = {}
PDF_MAX_ACTIVE = 2
# No Telegram recipients, drafts, or order contents are persisted here.
ORDER_SEARCH_TASKS = {}
ORDER_SEARCH_LAST = {}
ORDER_SEARCH_COOLDOWN = 3
ORDER_SEARCH_MAX_ACTIVE = 2
ORDER_SEARCH_WAIT_SECONDS = 120
SITE_REVISE_USERS = {}
SITE_GENERATION_TASKS = {}
PC_CONFIRM_TTL_SECONDS = 90
SITE_BRIEF_TTL_SECONDS = 10 * 60
MODEL_REQUESTS_PER_MINUTE = 12
MODEL_REQUEST_WINDOW_SECONDS = 60
MODEL_REQUEST_TIMES = defaultdict(deque)
MODEL_REQUEST_SEMAPHORE = asyncio.Semaphore(2)


def main_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="🧠 Память",
                callback_data="memory"
            ),
            InlineKeyboardButton(
                text="⚙️ Настройки",
                callback_data="settings"
            )
        ],
        [
            InlineKeyboardButton(
                text="ℹ️ Помощь",
                callback_data="help"
            ),
            InlineKeyboardButton(
                text="🎭 Стикеры NOVA",
                url="https://t.me/addstickers/NOVAAIMotion"
            )
        ],
        [InlineKeyboardButton(text="🔎 Найти заказы", callback_data="leads")],
        [InlineKeyboardButton(text="🏢 Найти компании", callback_data="business")],
        [InlineKeyboardButton(text="📊 Лимиты и токены", callback_data="limits")],
        [InlineKeyboardButton(text="💻 Управление ПК", callback_data="computer_help")]
    ])


def mini_app_keyboard():
    if not MINI_APP_URL:
        return None

    return ReplyKeyboardMarkup(
        keyboard=[[
            KeyboardButton(
                text="✨ Открыть NOVA Mini App",
                web_app=WebAppInfo(url=MINI_APP_URL),
            )
        ]],
        resize_keyboard=True,
        is_persistent=True,
    )


def is_allowed(user_id):
    return user_id is not None and user_id in ALLOWED_USER_IDS


def is_private_chat(message):
    return bool(message and message.chat and message.chat.type == "private")


def consume_model_request(user_id):
    """Apply a small per-user cap to protect the bot and API quota from loops."""
    if user_id is None:
        return False
    now = time.monotonic()
    history = MODEL_REQUEST_TIMES[user_id]
    while history and now - history[0] >= MODEL_REQUEST_WINDOW_SECONDS:
        history.popleft()
    if len(history) >= MODEL_REQUESTS_PER_MINUTE:
        return False
    history.append(now)
    return True



async def ensure_search_command_in_menu():
    try:
        commands = await bot.get_my_commands()
        existing = {item.command for item in commands}
        additions = [
            BotCommand(command=name, description=label)
            for name, label in (("search", "Найти компании на картах"),
                                ("leads", "Заказы и черновики откликов"),
                                ("business", "Поиск организаций по нише"))
            if name not in existing
        ]
        if additions:
            await bot.set_my_commands([*commands, *additions])
    except Exception as error:
        print(f"NOVA SEARCH COMMAND MENU ERROR: {type(error).__name__}", flush=True)


async def process_maps_search(message: Message, raw_request: str):
    parsed = parse_map_search_request(raw_request)
    if parsed is None:
        await message.answer(
            "Формат: ниша | город | количество\n"
            "Например: салон красоты | Уфа | 20\n"
            "Количество — от 1 до 20."
        )
        return
    niche, city, count = parsed
    await message.answer("🔎 Ищу публичные карточки организаций…")
    result = await asyncio.to_thread(find_map_cards, niche, city, count)
    await answer_long_text(message, result, reply_markup=main_menu())


async def begin_maps_search(message: Message, raw_request: str = ""):
    user_id = message.from_user.id if message.from_user else None
    if not is_private_chat(message):
        await message.answer("Поиск доступен в личном чате с NOVA.")
        return
    if not raw_request:
        if user_id is not None:
            PENDING_MAP_SEARCH.add(user_id)
        await message.answer(
            "Что ищем? Отправь одной строкой:\n"
            "ниша | город | количество\n"
            "Например: салон красоты | Уфа | 20\n"
            "Отмена: /cancel"
        )
        return
    await process_maps_search(message, raw_request)


@dp.message(Command("search"))
async def search_command(message: Message):
    if not is_allowed(message.from_user.id if message.from_user else None):
        await message.answer("Доступ к NOVA не разрешён.")
        return
    argument = message.text.partition(" ")[2].strip() if message.text else ""
    await begin_maps_search(message, argument)


async def _order_worker(worker, args, kwargs, user_id):
    usage_token = set_usage_owner(user_id)
    try:
        async with MODEL_REQUEST_SEMAPHORE:
            return await asyncio.to_thread(worker, *args, **kwargs)
    finally:
        reset_usage_owner(usage_token)


def _order_done(user_id, task):
    if ORDER_SEARCH_TASKS.get(user_id) is task:
        ORDER_SEARCH_TASKS.pop(user_id, None)
    if not task.cancelled():
        task.exception()  # Observe even if Telegram disconnected or wait timed out.


def _reserve_search(user_id, worker, args, kwargs):
    """Chat and Mini App share a single rate/concurrency guard."""
    if not is_allowed(user_id):
        raise MiniApiError(403, "forbidden", "Доступ к NOVA не разрешён.")
    if user_id in ORDER_SEARCH_TASKS:
        raise MiniApiError(429, "busy", "Поиск уже идёт. Второй не запускаю.")
    if len(ORDER_SEARCH_TASKS) >= ORDER_SEARCH_MAX_ACTIVE:
        raise MiniApiError(429, "busy", "Сейчас обрабатываю другие поиски. Попробуй через минуту.")
    now = time.monotonic()
    if now - ORDER_SEARCH_LAST.get(user_id, -float("inf")) < ORDER_SEARCH_COOLDOWN:
        raise MiniApiError(429, "cooldown", "Подожди 3 секунды перед новым поиском.")
    if not consume_model_request(user_id):
        raise MiniApiError(429, "cooldown", "Слишком много запросов. Попробуй через минуту.")
    ORDER_SEARCH_LAST[user_id] = now
    task = asyncio.create_task(_order_worker(worker, args, kwargs, user_id))
    ORDER_SEARCH_TASKS[user_id] = task
    task.add_done_callback(lambda completed: _order_done(user_id, completed))
    return task


async def _protected_search(message, user_id, worker, *args, progress, **kwargs):
    if not is_private_chat(message):
        await message.answer("Поиск доступен только в личном чате с NOVA.")
        return None
    try:
        task = _reserve_search(user_id, worker, args, kwargs)
    except MiniApiError as err:
        await message.answer(err.public_message)
        return None
    await message.answer(progress)
    try:
        return await asyncio.wait_for(asyncio.shield(task), timeout=ORDER_SEARCH_WAIT_SECONDS)
    except asyncio.TimeoutError:
        await message.answer("Поиск не успел завершиться. Результат не подтверждён. Попробуй позже.")
    except Exception as error:
        print(f"NOVA LEADS ERROR: {type(error).__name__}", flush=True)
        await message.answer("Не удалось закончить поиск. Попробуй позже. Сообщения заказчикам не отправлялись.")
    return None


async def mini_app_search(user_id, kind, params):
    """Run the same bounded order search as chat, returning cards to Mini App."""
    if kind == "orders":
        topic, count = params["query"], params["count"]
        raw = f"/leads {count}" + (" " + topic if topic else "")
        worker, args, kwargs = run_order_search_cards, (raw,), {}
    elif kind == "business":
        if params["source"] == "osm":
            try:
                from tools.osm_business_source import find_osm_business_candidates
            except ImportError:
                return {
                    "summary": "Локальный справочник OpenStreetMap пока не подключён.",
                    "cards": [], "warnings": [],
                    "note": "Нужен разрешённый локальный снимок данных выбранного города. "
                            "Результаты не выдумываю.",
                    "manual_links": [{"label": "Открыть OpenStreetMap", "url": "https://www.openstreetmap.org/"}],
                }
            worker, args, kwargs = find_osm_business_candidates, (params["niche"], params["city"]), {
                "count": params["count"], "website_filter": params["website_filter"],
            }
        else:
            worker, args, kwargs = find_business_candidates, (params["niche"], params["city"]), {
                "count": params["count"], "source": params["source"],
                "missing_site": params["missing_site"], "status_only": True,
                "website_filter": params["website_filter"],
            }
    else:
        raise MiniApiError(400, "invalid_kind", "Выбери официальный режим поиска.")
    task = _reserve_search(user_id, worker, args, kwargs)
    try:
        if kind == "orders":
            return await asyncio.shield(task)
        return await asyncio.wait_for(asyncio.shield(task), timeout=ORDER_SEARCH_WAIT_SECONDS)
    except asyncio.TimeoutError:
        raise MiniApiError(503, "timeout", "Поиск не успел завершиться. Попробуй позже.") from None
    except Exception:
        raise MiniApiError(503, "unavailable", "Не удалось закончить поиск. Попробуй позже.") from None


async def send_order_cards(message, result):
    if not isinstance(result, dict):
        await answer_long_text(message, str(result), reply_markup=main_menu(), disable_link_preview=True)
        return
    cards = result.get("cards", [])[:10]
    summary = str(result.get("summary", "Поиск завершён."))
    warnings = result.get("warnings", [])
    if warnings:
        missing = [str(x) for x in warnings[:5] if str(x) not in summary]
        if missing:
            summary += "\n" + "\n".join(missing)
    await answer_long_text(message, summary, disable_link_preview=True)
    for i, card in enumerate(cards, 1):
        if not isinstance(card, dict):
            continue
        url = verified_order_url(card.get("url"))
        buttons = []
        if url:
            buttons.append([InlineKeyboardButton(text="Открыть заявку", url=url)])
        draft = str(card.get("draft") or "").strip()
        copy = copy_text_from_draft(draft)
        if copy and copy == draft and 1 <= len(copy.encode("utf-16-le")) // 2 <= 256:
            buttons.append([InlineKeyboardButton(text="Скопировать отклик", copy_text=CopyTextButton(text=copy))])
        await answer_long_text(message, order_card_text(card, i, len(cards)),
                              reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None,
                              disable_link_preview=True)
        if draft:
            await answer_long_text(message, draft, disable_link_preview=True)
    note = str(result.get("note") or "Перед откликом проверь исходную заявку. Никому не писал.")
    await answer_long_text(message, note, reply_markup=main_menu(), disable_link_preview=True)


async def deliver_mini_orders(user_id, result):
    """One private-chat delivery attempt; no recipient supplied by the client."""
    if not is_allowed(user_id):
        raise RuntimeError("Private delivery not allowed")
    private = await bot.get_chat(user_id)
    if private.id != user_id or private.type != "private":
        raise RuntimeError("Private delivery not available")
    cards = result.get("cards", [])[:10]
    # One message per card, with its draft together, reducing notification
    # volume. A partial failure is recorded and never re-sent automatically.
    for index, card in enumerate(cards, 1):
        if card.get("status") != "open" or not verified_order_url(card.get("url")):
            continue
        text = f"🔎 NOVA · результаты поиска из Mini App\n\n{order_card_text(card, index, len(cards))}"
        draft = str(card.get("draft") or "").strip()
        if draft:
            text += "\n\n" + draft
        if index == len(cards):
            text += "\n\nСохранено в истории NOVA. Отклики заказчикам не отправлялись."
        rows = [[InlineKeyboardButton(text="Открыть заявку", url=verified_order_url(card["url"]))]]
        copy = copy_text_from_draft(draft)
        if copy and 1 <= len(copy.encode("utf-16-le")) // 2 <= 256:
            rows.append([InlineKeyboardButton(text="Скопировать отклик", copy_text=CopyTextButton(text=copy))])
        # Every public field has bounded length, but protect Telegram's own
        # message size too. The full result remains available in history.
        if len(text) > 3900:
            text = text[:3800] + "\n\nПолный результат в Mini App."
        await bot.send_message(chat_id=user_id, text=text,
                               reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
                               disable_web_page_preview=True)


async def deliver_mini_company(user_id, company):
    """Send only an explicitly selected owner-entered note to its owner."""
    if not is_allowed(user_id):
        raise RuntimeError("Private delivery not allowed")
    private = await bot.get_chat(user_id)
    if private.id != user_id or private.type != "private":
        raise RuntimeError("Private delivery not available")
    observation = {
        "unknown": "Не проверял", "existing": "Сам открыл сайт компании",
        "not_found": "Сам искал, но не нашёл сайт",
    }[company["observation"]]
    text = (f"📒 NOVA · ручная запись компании\n\n{company['name']} · {company['category']}\n"
            f"Моя проверка сайта: {observation}\n\n{company['draft']}\n\n"
            "Черновик для ручной проверки. Сообщение компании не отправлено.")
    await bot.send_message(chat_id=user_id, text=text, disable_web_page_preview=True)


async def offer_order_search(message, raw_request, user_id):
    if not parse_order_request(raw_request):
        return False
    if not is_allowed(user_id):
        await message.answer("Доступ к NOVA не разрешён.")
        return True
    if not is_private_chat(message):
        await message.answer("Заказы и черновики доступны только в личном чате с NOVA.")
        return True
    if len(raw_request) > 400 or contains_sensitive_secret(raw_request):
        await message.answer("Опиши заказ коротко, до 400 символов, без паролей и ключей API.")
        return True
    result = await _protected_search(message, user_id, run_order_search_cards, raw_request,
        progress="Ищу публичные заказы и готовлю черновики. Заказчикам ничего не отправляю.")
    if result is not None:
        await send_order_cards(message, result)
    return True


_BUSINESS_COMMAND = re.compile(r"^/business(?:@[a-zA-Z0-9_]+)?(?=\s|$)\s*", re.I)
_BUSINESS_SOURCES = {"2gis", "yandex", "yandex_maps", "yandex_services", "yandex_uslugi"}
_BUSINESS_FORMAT = (
    "Организации — это не готовые заказы. Для поиска укажи нишу, город и число от 1 до 5:\n"
    "/business шиномонтаж | Уфа | 5\n"
    "Яндекс Карты: /business шиномонтаж | Уфа | 5 | yandex_maps\n"
    "Яндекс Исполнители: /business сайты | Уфа | 5 | yandex_services"
)


def _business_link(value):
    if not isinstance(value, str) or len(value) > 1500 or re.search(r"[\s\\\x00-\x1f]", value):
        return ""
    try:
        p = urlparse(value)
        if p.scheme != "https" or p.username or p.password or p.port not in (443, None):
            return ""
        host = (p.hostname or "").lower()
        if host in {"2gis.ru", "www.2gis.ru"} and (
                re.fullmatch(r"/(?:[a-z0-9-]+/)?firm/\d+/?", p.path) or p.path.startswith("/search/")):
            return value
        if host == "dev.2gis.ru" and p.path in {"", "/"}:
            return value
        if (host, p.path.rstrip("/")) in {
            ("platform.2gis.ru", "/ru"),
            ("docs.2gis.com", "/platform-manager/demo-key"),
            ("yandex.ru", "/dev/tariffs/doc/ru/geosearch/terms"),
            ("yandex.ru", "/support/uslugi-masters/ru/orders"),
            ("uslugi.yandex.ru", ""),
        }:
            return value
        if host in {"yandex.ru", "www.yandex.ru"} and (p.path == "/maps/" or p.path == "/maps"):
            return value
    except (ValueError, UnicodeError):
        pass
    return ""


async def send_business_cards(message, result):
    cards = result.get("cards", [])[:5]
    await message.answer("Организации, не заказы. Отсутствие сайта в карточке не доказывает, что его нет.",
                         disable_web_page_preview=True)
    for i, card in enumerate(cards, 1):
        if not isinstance(card, dict):
            continue
        rows = []
        link = _business_link(card.get("url"))
        if link:
            rows.append([InlineKeyboardButton(text="Открыть организацию", url=link)])
        attribution = _business_link(card.get("attribution_url"))
        if attribution:
            rows.append([InlineKeyboardButton(text="Источник: 2ГИС", url=attribution)])
        # Directory results remain display-only: no outreach, copying of drafts,
        # exporting, or transmission to a model.
        await answer_long_text(message, business_card_text(card, i, len(cards)),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows) if rows else None,
            disable_link_preview=True)
    buttons = []
    for item in result.get("manual_links", [])[:5]:
        if not isinstance(item, dict):
            continue
        link = _business_link(item.get("url"))
        if link:
            buttons.append([InlineKeyboardButton(text=str(item.get("label") or "Открыть источник")[:60], url=link)])
    await answer_long_text(message, result.get("note") or "Проверь данные в исходной карточке.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else main_menu(),
        disable_link_preview=True)


async def offer_business_search(message, raw_request, user_id):
    match = _BUSINESS_COMMAND.match(raw_request.strip())
    if not match:
        return False
    if not is_allowed(user_id):
        await message.answer("Доступ к NOVA не разрешён.")
        return True
    if not is_private_chat(message):
        await message.answer("Поиск доступен только в личном чате с NOVA.")
        return True
    if len(raw_request) > 300 or contains_sensitive_secret(raw_request):
        await message.answer("Укажи нишу и город, без личных контактов и ключей.")
        return True
    args = raw_request.strip()[match.end():].strip()
    if not args:
        await message.answer(_BUSINESS_FORMAT, reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="2ГИС", callback_data="business_2gis")],
            [InlineKeyboardButton(text="Яндекс Карты", callback_data="business_yandex")],
            [InlineKeyboardButton(text="Яндекс Исполнители", callback_data="business_performers")],
        ]))
        return True
    parts = [piece.strip() for piece in args.split("|")]
    if len(parts) not in (3, 4):
        await message.answer(_BUSINESS_FORMAT)
        return True
    niche, city, count = parts[:3]
    source = parts[3].lower() if len(parts) == 4 else "2gis"
    if (not niche or not city or len(niche) > 80 or len(city) > 80
            or not re.fullmatch(r"[1-5]", count) or source not in _BUSINESS_SOURCES
            or re.search(r"https?://|@|[\d() +.-]{9,}", niche + " " + city)):
        await message.answer(_BUSINESS_FORMAT)
        return True
    result = await _protected_search(message, user_id, find_business_candidates,
        niche, city, count=int(count), source=source, missing_site=True,
        progress="Проверяю доступные официальные источники организаций…")
    if result is not None:
        await send_business_cards(message, result)
    return True


@dp.message(Command("business"))
async def business_command(message: Message):
    user_id = message.from_user.id if message.from_user else None
    parts = (message.text or "").split(maxsplit=1)
    await offer_business_search(message, "/business" + (" " + parts[1] if len(parts) == 2 else ""), user_id)


@dp.message(Command("leads"))
async def leads_command(message: Message):
    user_id = message.from_user.id if message.from_user else None
    parts = (message.text or "").split(maxsplit=1)
    raw_request = "/leads" + (" " + parts[1] if len(parts) == 2 else "")
    await offer_order_search(message, raw_request, user_id)


async def answer_long_text(message, text, reply_markup=None, limit=3900, *, disable_link_preview=False):
    """Send long tool results in Telegram-safe chunks, keeping lines together when possible."""
    chunks = []
    current = ""
    for line in str(text).splitlines(keepends=True):
        if len(current) + len(line) > limit and current:
            chunks.append(current.rstrip())
            current = ""
        while len(line) > limit:
            if current:
                chunks.append(current.rstrip())
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        current += line
    if current.strip() or not chunks:
        chunks.append(current.rstrip())
    for index, chunk in enumerate(chunks):
        await message.answer(
            chunk,
            reply_markup=reply_markup if index == len(chunks) - 1 else None,
            **({"disable_web_page_preview": True} if disable_link_preview else {}),
        )


def _new_site_brief_keyboard(user_id, brief, *, retry=False):
    """Offer one expiring, owner-bound confirmation; never start the model here."""
    now = time.monotonic()
    for token, pending in list(PENDING_SITE_GENERATIONS.items()):
        if pending["expires_at"] <= now or pending["user_id"] == user_id:
            PENDING_SITE_GENERATIONS.pop(token, None)
    token = secrets.token_urlsafe(8)
    PENDING_SITE_GENERATIONS[token] = {
        "user_id": user_id,
        "prompt": brief,
        "expires_at": now + SITE_BRIEF_TTL_SECONDS,
        "retry": retry,
    }
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="🔄 Повторить генерацию" if retry else "✅ Да, генерируй сайт",
            callback_data=f"site:yes:{token}",
        )],
        [
            InlineKeyboardButton(text="✏️ Изменить запрос", callback_data=f"site:edit:{token}"),
            InlineKeyboardButton(text="Отмена", callback_data=f"site:no:{token}"),
        ],
    ])


def _site_generation_done(user_id, task):
    if SITE_GENERATION_TASKS.get(user_id) is task:
        SITE_GENERATION_TASKS.pop(user_id, None)
    if not task.cancelled():
        error = task.exception()
        if error is not None:
            print(f"NOVA SITE DELIVERY ERROR: {type(error).__name__}", flush=True)


async def _build_confirmed_site(callback, prompt):
    # This task is shielded from cancellation of the incoming callback handler.
    # Until it exits we keep the owner's reservation, including ZIP delivery.
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.answer("Собираю сайт по твоему описанию…")
    status = await callback.message.answer("Создаю сайт по твоему промпту. Это может занять несколько минут…")
    usage_token = set_usage_owner(callback.from_user.id)
    try:
        async with MODEL_REQUEST_SEMAPHORE:
            try:
                data, caption = await asyncio.to_thread(build_attachment, prompt)
            except Exception as error:
                print(f"NOVA SITE GENERATION ERROR: {type(error).__name__}", flush=True)
                keyboard = _new_site_brief_keyboard(callback.from_user.id, prompt, retry=True)
                await status.edit_text(
                    "ИИ не смог создать сайт. ZIP из шаблона не отправляю. "
                    "Полное описание доступно ещё 10 минут. Можно изменить его или повторить "
                    "генерацию после восстановления модели. Повтор — новый запрос к модели, "
                    "возможен расход квоты. Автоматического повтора не будет.",
                    reply_markup=keyboard,
                )
                return
    finally:
        reset_usage_owner(usage_token)
    try:
        await callback.message.answer_document(BufferedInputFile(data, filename="nova-site.zip"), caption=caption)
    except Exception as error:
        # Telegram may already have accepted the archive. Do not retry delivery
        # or offer a fresh model call when the generation itself succeeded.
        print(f"NOVA SITE DELIVERY ERROR: {type(error).__name__}", flush=True)
        await status.edit_text(
            "Сайт создан, но не удалось подтвердить отправку ZIP. Проверь этот чат. "
            "Повторной генерации и повторной отправки автоматически не будет."
        )
        return
    await status.edit_text("Готово: сайт создан по согласованному запросу и отправлен ZIP-архивом.")


async def answer_with_nova(message, prompt, user_id, *, from_app=False):
    now = time.monotonic()
    revision = SITE_REVISE_USERS.get(user_id) if is_private_chat(message) else None
    if revision and revision["expires_at"] <= now:
        SITE_REVISE_USERS.pop(user_id, None)
        revision = None
    brief = site_request(prompt, from_app)
    if is_private_chat(message) and user_id in SITE_GENERATION_TASKS:
        if brief is not None or revision or prompt.strip().casefold() in {"/cancel", "отмена", "/отмена"}:
            await message.answer(
                "Сайт уже создаётся. Остановить начатый запрос к модели не могу; "
                "дождись результата, прежде чем запускать новый."
            )
            return
    if not revision and is_private_chat(message) and prompt.strip().casefold() in {"/cancel", "отмена", "/отмена"}:
        # Cancel a pending confirmation locally instead of treating /cancel
        # as an ordinary (potentially billable) model request.
        pending_tokens = [
            token for token, pending in PENDING_SITE_GENERATIONS.items()
            if pending["user_id"] == user_id
        ]
        if pending_tokens:
            for token in pending_tokens:
                PENDING_SITE_GENERATIONS.pop(token, None)
            await message.answer("Согласование сайта отменено. Новый запрос к модели не запускался.")
            return
    if revision:
        update = prompt.strip()
        if update.casefold() in {"/cancel", "отмена", "/отмена"}:
            SITE_REVISE_USERS.pop(user_id, None)
            await message.answer("Изменения отменены. Генерация не запускалась.")
            return
        if brief is None:
            prefix = "заново:"
            if update.casefold().startswith(prefix):
                brief = update[len(prefix):].strip()
            else:
                brief = revision["prompt"] + "\n\nПравка к описанию: " + update

    if brief is not None:
        if not is_private_chat(message):
            await message.answer("Создание сайта доступно в личном чате с NOVA.")
            return
        if not brief or len(brief) > 2500 or contains_sensitive_secret(brief):
            await message.answer("Пришли описание до 2500 символов, без паролей и ключей API."
                                 + (" Чтобы заменить прежний текст, начни с «заново:»." if revision else ""))
            return
        SITE_REVISE_USERS.pop(user_id, None)
        keyboard = _new_site_brief_keyboard(user_id, brief)
        await message.answer(
            f"Вот описание, по которому NOVA соберёт сайт:\n\n{brief}\n\n"
            "Оставить так или изменить? До подтверждения модель не запускается. "
            "Готовый сайт можно будет посмотреть, открыв index.html из ZIP.",
            reply_markup=keyboard,
            disable_web_page_preview=True,
        )
        return

    if not consume_model_request(user_id):
        await message.answer("Слишком много запросов подряд. Подожди минуту и попробуй снова.")
        return

    await message.answer("⚡ NOVA думает...")
    memory_owner_id = user_id if is_private_chat(message) else None
    usage_token = set_usage_owner(user_id)
    try:
        async with MODEL_REQUEST_SEMAPHORE:
            response = await asyncio.to_thread(nova.think, prompt, memory_owner_id)
    finally:
        reset_usage_owner(usage_token)
    await answer_long_text(message, response, reply_markup=main_menu())


def format_usage_report(user_id):
    now = time.monotonic()
    requests = MODEL_REQUEST_TIMES[user_id]
    while requests and now - requests[0] >= MODEL_REQUEST_WINDOW_SECONDS:
        requests.popleft()
    counted, input_tokens, output_tokens = get_usage_summary(user_id)
    lines = [
        "📊 Лимиты NOVA",
        "",
        f"Запросы к ИИ: {len(requests)} из {MODEL_REQUESTS_PER_MINUTE} за текущую минуту.",
        "Ограничение обновляется в скользящем окне 60 секунд.",
        "",
    ]
    if counted:
        lines.append(
            "Токены за последние 24 часа по данным API: "
            f"входящие {input_tokens:,}, исходящие {output_tokens:,}; "
            f"учтено ответов: {counted}.".replace(",", " ")
        )
    else:
        lines.append(
            "Точный расход токенов за последние 24 часа пока не получен: "
            "API модели не прислал статистику usage."
        )
    lines.extend([
        "",
        "Остаток тарифной квоты провайдера боту не передаётся, поэтому он здесь не отображается.",
    ])
    return "\n".join(lines)


def computer_confirmation_keyboard(token):
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✅ Разрешить один раз", callback_data=f"pc:yes:{token}"),
            InlineKeyboardButton(text="Отмена", callback_data=f"pc:no:{token}"),
        ]
    ])


def memory_clear_keyboard(token):
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="Удалить мою память", callback_data=f"mem:yes:{token}"),
            InlineKeyboardButton(text="Отмена", callback_data=f"mem:no:{token}"),
        ]
    ])


def workspace_file_keyboard(token):
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✅ Создать этот файл", callback_data=f"file:yes:{token}"),
            InlineKeyboardButton(text="Отмена", callback_data=f"file:no:{token}"),
        ]
    ])


async def offer_memory_clear(message, text, user_id):
    normalized = " ".join(text.strip().lower().split()).rstrip(".!?")
    clear_commands = {"удали мою историю", "очисти историю", "удали всю мою память"}
    if normalized not in clear_commands:
        return False

    if not is_private_chat(message):
        await message.answer("Личная память управляется только в личном чате с NOVA.")
        return True

    now = time.monotonic()
    for token, pending in list(PENDING_MEMORY_CLEAR.items()):
        if pending["expires_at"] <= now:
            PENDING_MEMORY_CLEAR.pop(token, None)
    token = secrets.token_urlsafe(8)
    PENDING_MEMORY_CLEAR[token] = {"user_id": user_id, "expires_at": now + PC_CONFIRM_TTL_SECONDS}
    await message.answer(
        "Подтверди удаление личных заметок и сохранённой истории диалога NOVA. "
        "Действие затронет только память твоего Telegram-аккаунта на этом компьютере.",
        reply_markup=memory_clear_keyboard(token),
    )
    return True


async def offer_workspace_file(message, text, user_id):
    if not text.strip().lower().startswith("создай заметку"):
        return False

    if not is_private_chat(message):
        await message.answer("Создание файлов NOVA доступно только в личном чате.")
        return True

    request = parse_note_request(text)
    if request is None:
        await message.answer("Формат: создай заметку имя.txt: текст заметки")
        return True
    if "error" in request:
        await message.answer(request["error"])
        return True

    now = time.monotonic()
    for token, pending in list(PENDING_WORKSPACE_FILES.items()):
        if pending["expires_at"] <= now:
            PENDING_WORKSPACE_FILES.pop(token, None)
    if len(PENDING_WORKSPACE_FILES) >= 20:
        await message.answer("Слишком много ожидающих подтверждений. Подожди немного и попробуй снова.")
        return True

    token = secrets.token_urlsafe(8)
    PENDING_WORKSPACE_FILES[token] = {
        "user_id": user_id,
        "filename": request["filename"],
        "content": request["content"],
        "expires_at": now + PC_CONFIRM_TTL_SECONDS,
    }
    await message.answer(
        "Подтверди создание нового текстового файла в папке NOVA.\n"
        f"Файл: {request['filename']}\n\n"
        f"Содержимое:\n{request['content']}\n\n"
        "Будет создан только новый .txt файл. Существующие файлы не перезаписываются.",
        reply_markup=workspace_file_keyboard(token),
    )
    return True


async def offer_project_search(message, text):
    trigger = "найди файл проекта"
    normalized = " ".join(text.strip().lower().split())
    if normalized != trigger and not normalized.startswith(trigger + " "):
        return False

    if not is_private_chat(message):
        await message.answer("Поиск файлов NOVA доступен только в личном чате.")
        return True

    if os.name != "nt":
        await message.answer(
            "Эта копия NOVA работает на сервере и не видит файлы твоего домашнего компьютера. "
            "Поиск доступен только в локальной Windows-копии NOVA."
        )
        return True

    query = text.strip()[len(trigger):].strip()
    if not query:
        await message.answer("Напиши часть имени файла. Я ищу только названия в папке проектов NOVA.")
        return True
    try:
        matches = await asyncio.to_thread(find_project_files, query)
    except ValueError as error:
        await message.answer(str(error))
        return True

    if not matches:
        await message.answer("Совпадений по именам файлов в проектах NOVA не найдено.")
    else:
        await message.answer(
            "Нашёл по именам файлов в проектах NOVA:\n" + "\n".join(f"• {path}" for path in matches)
        )
    return True


async def offer_computer_action(message, text, user_id):
    proposal = action_from_text(text)
    if proposal is None:
        return False

    if not is_private_chat(message):
        await message.answer("Управление компьютером доступно только в личном чате с NOVA.")
        return True

    if os.name != "nt":
        await message.answer("Эта команда доступна, когда NOVA запущена на Windows-компьютере.")
        return True

    now = time.monotonic()
    for token, pending in list(PENDING_PC_ACTIONS.items()):
        if pending["expires_at"] <= now:
            PENDING_PC_ACTIONS.pop(token, None)
    for token, pending in list(PENDING_MEMORY_CLEAR.items()):
        if pending["expires_at"] <= now:
            PENDING_MEMORY_CLEAR.pop(token, None)

    token = secrets.token_urlsafe(8)
    if len(PENDING_PC_ACTIONS) >= 20:
        await message.answer("Слишком много ожидающих подтверждений. Подожди немного и попробуй снова.")
        return True
    PENDING_PC_ACTIONS[token] = {
        "user_id": user_id,
        "action_key": proposal["key"],
        "label": proposal["label"],
        "expires_at": now + PC_CONFIRM_TTL_SECONDS,
    }
    await message.answer(
        f"NOVA просит разрешение: {proposal['label']}.\n\n"
        "Разрешение действует один раз и истечёт через 90 секунд. "
        "Пока NOVA умеет только открывать Калькулятор, Блокнот, Проводник и Paint.",
        reply_markup=computer_confirmation_keyboard(token),
    )
    return True


@dp.message(CommandStart())
async def start(message: Message):
    if not is_allowed(message.from_user.id if message.from_user else None):
        await message.answer("Доступ к NOVA пока не настроен для этого аккаунта.")
        return

    computer_note = (
        "Некоторые приложения на этом Windows-компьютере могу открыть после твоего подтверждения."
        if os.name == "nt"
        else "На этом сервере доступ к твоему домашнему компьютеру не подключён."
    )
    await message.answer(
        f"🤖 Привет! Я NOVA AI.\n\n"
        f"Помогаю с идеями, планами и проектами. {computer_note}\n\n"
        "Выбери нужный раздел:",
        reply_markup=main_menu()
    )

    if MINI_APP_URL:
        if MINI_API_PORT:
            # An inline button supplies signed Telegram initData. The legacy
            # keyboard launch remains available for sendData-based chat actions.
            await message.answer(
                "Открой поиск внутри NOVA:",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(text="🔎 Открыть поиск в NOVA", web_app=WebAppInfo(url=MINI_APP_URL))
                ]]),
            )
        await message.answer(
            "Открой Mini App кнопкой ниже. Отправленный запрос появится в этом чате.",
            reply_markup=mini_app_keyboard(),
        )
    else:
        await message.answer(
            "Mini App собран. Для запуска укажи NOVA_MINI_APP_URL с публичным HTTPS-адресом."
        )


@dp.callback_query()
async def menu_handler(callback: CallbackQuery):
    if not is_allowed(callback.from_user.id):
        await callback.answer("Доступ не разрешён.", show_alert=True)
        return

    action = callback.data
    if action in {"business", "business_2gis", "business_yandex", "business_performers"}:
        if not callback.message or not is_private_chat(callback.message):
            await callback.answer("Поиск компаний доступен только в личном чате.", show_alert=True)
            return
        await callback.answer()
        if action == "business":
            await offer_business_search(callback.message, "/business", callback.from_user.id)
        else:
            example = {"business_2gis": "/business шиномонтаж | Уфа | 5",
                       "business_yandex": "/business шиномонтаж | Уфа | 5 | yandex_maps",
                       "business_performers": "/business сайты | Уфа | 5 | yandex_services"}[action]
            await callback.message.answer(f"Укажи свою нишу и город, например:\n{example}")
        return

    if action == "leads":
        if not callback.message or not is_private_chat(callback.message):
            await callback.answer("Найти заказы можно в личном чате с NOVA.", show_alert=True)
            return
        await callback.answer()
        await offer_order_search(callback.message, "/leads", callback.from_user.id)
        return

    if action and action.startswith("site:"):
        parts = action.split(":", 2)
        if len(parts) != 3 or parts[1] not in {"yes", "edit", "no"}:
            await callback.answer("Запрос не распознан.", show_alert=True)
            return
        if not callback.message or not is_private_chat(callback.message):
            await callback.answer("Создание сайта доступно только в личном чате.", show_alert=True)
            return
        pending = PENDING_SITE_GENERATIONS.get(parts[2])
        if not pending or pending["user_id"] != callback.from_user.id:
            await callback.answer("Описание устарело или принадлежит другому аккаунту.", show_alert=True)
            return
        if pending["expires_at"] <= time.monotonic():
            PENDING_SITE_GENERATIONS.pop(parts[2], None)
            await callback.answer("Время согласования истекло. Отправь запрос ещё раз.", show_alert=True)
            return
        user_id = callback.from_user.id
        if user_id in SITE_GENERATION_TASKS:
            await callback.answer("Сайт уже создаётся. Дождись результата.", show_alert=True)
            return
        # A denied rate-limit check must leave the still-valid brief available.
        if parts[1] == "yes" and not consume_model_request(user_id):
            await callback.answer("Слишком много запросов. Подожди минуту и нажми ту же кнопку.", show_alert=True)
            return
        PENDING_SITE_GENERATIONS.pop(parts[2], None)
        if parts[1] == "no":
            await callback.message.edit_reply_markup(reply_markup=None)
            await callback.answer("Отменено.")
            await callback.message.answer(
                "Остановлено. Повторная генерация не запускалась." if pending.get("retry")
                else "Остановлено. Генерация сайта не запускалась."
            )
            return
        if parts[1] == "edit":
            SITE_REVISE_USERS[user_id] = {
                "prompt": pending["prompt"], "expires_at": time.monotonic() + SITE_BRIEF_TTL_SECONDS,
            }
            await callback.message.edit_reply_markup(reply_markup=None)
            await callback.answer("Жду обновлённый запрос.")
            await callback.message.answer("Что изменить в описании? Напиши только правку. Чтобы полностью заменить описание, начни с «заново:». Отмена: /cancel.")
            return
        # Reserve synchronously before any await. The user's confirmed task is
        # independent of incoming callback-handler lifetime and cannot overlap
        # with a second confirmed generation by the same user.
        task = asyncio.create_task(_build_confirmed_site(callback, pending["prompt"]))
        SITE_GENERATION_TASKS[user_id] = task
        task.add_done_callback(lambda completed: _site_generation_done(user_id, completed))
        await asyncio.shield(task)
        return


    if action and action.startswith("mem:"):
        parts = action.split(":", 2)
        pending = PENDING_MEMORY_CLEAR.get(parts[2]) if len(parts) == 3 else None
        if len(parts) != 3 or parts[1] not in {"yes", "no"}:
            await callback.answer("Запрос не распознан.", show_alert=True)
            return
        if not callback.message or not is_private_chat(callback.message):
            await callback.answer("Подтверждения памяти доступны только в личном чате.", show_alert=True)
            return
        if not pending or pending["user_id"] != callback.from_user.id:
            await callback.answer("Запрос устарел или принадлежит другому аккаунту.", show_alert=True)
            return
        if pending["expires_at"] <= time.monotonic():
            PENDING_MEMORY_CLEAR.pop(parts[2], None)
            await callback.answer("Время подтверждения истекло.", show_alert=True)
            return
        PENDING_MEMORY_CLEAR.pop(parts[2], None)
        if parts[1] == "no":
            await callback.answer("Отменено.")
            if callback.message:
                await callback.message.answer("Память оставлена без изменений.")
            return
        await callback.answer("Удаляю личные данные…")
        await asyncio.to_thread(clear_user_memory, callback.from_user.id)
        if callback.message:
            await callback.message.answer("Твои заметки и история диалога удалены.", reply_markup=main_menu())
        return

    if action and action.startswith("file:"):
        parts = action.split(":", 2)
        if len(parts) != 3 or parts[1] not in {"yes", "no"}:
            await callback.answer("Запрос не распознан.", show_alert=True)
            return
        if not callback.message or not is_private_chat(callback.message):
            await callback.answer("Подтверждение доступно только в личном чате.", show_alert=True)
            return
        pending = PENDING_WORKSPACE_FILES.get(parts[2])
        if not pending or pending["user_id"] != callback.from_user.id:
            await callback.answer("Запрос устарел или принадлежит другому аккаунту.", show_alert=True)
            return
        if pending["expires_at"] <= time.monotonic():
            PENDING_WORKSPACE_FILES.pop(parts[2], None)
            await callback.answer("Время подтверждения истекло.", show_alert=True)
            return

        PENDING_WORKSPACE_FILES.pop(parts[2], None)
        if parts[1] == "no":
            await callback.answer("Отменено.")
            await callback.message.answer("Файл не создан.")
            return

        await callback.answer("Создаю подтверждённый файл…")
        result = await asyncio.to_thread(
            create_workspace_text_file,
            pending["filename"],
            pending["content"],
        )
        await callback.message.answer(result, reply_markup=main_menu())
        return

    if action and action.startswith("pc:"):
        parts = action.split(":", 2)
        if len(parts) != 3 or parts[1] not in {"yes", "no"}:
            await callback.answer("Запрос не распознан.", show_alert=True)
            return

        if not callback.message or not is_private_chat(callback.message):
            await callback.answer("Подтверждение доступно только в личном чате.", show_alert=True)
            return

        pending = PENDING_PC_ACTIONS.get(parts[2])
        if not pending or pending["user_id"] != callback.from_user.id:
            await callback.answer("Запрос устарел или принадлежит другому аккаунту.", show_alert=True)
            return
        if pending["expires_at"] <= time.monotonic():
            PENDING_PC_ACTIONS.pop(parts[2], None)
            await callback.answer("Время подтверждения истекло.", show_alert=True)
            return

        PENDING_PC_ACTIONS.pop(parts[2], None)
        if parts[1] == "no":
            await callback.answer("Отменено.")
            if callback.message:
                await callback.message.answer("Действие отменено. На компьютере ничего не запускалось.")
            return

        await callback.answer("Запускаю разрешённое приложение…")
        result = await asyncio.to_thread(execute_approved_action, pending["action_key"])
        if callback.message:
            await callback.message.answer(result, reply_markup=main_menu())
        return

    if action == "limits":
        response = format_usage_report(callback.from_user.id)

    elif action == "memory":
        if not callback.message or not is_private_chat(callback.message):
            await callback.answer("Личная память открывается только в личном чате.", show_alert=True)
            return
        response = await asyncio.to_thread(
            nova.think,
            "память",
            callback.from_user.id,
        )

    elif action == "settings":
        response = (
            "⚙️ Настройки NOVA AI\n\n"
            f"Модель: {MODEL_NAME}\n"
            f"Подключение: {'локально на этом ПК' if MODEL_IS_LOCAL else 'внешний API'}\n"
            f"Личные заметки и история модели: "
            f"{'передаются модели' if SEND_PERSONAL_CONTEXT_TO_MODEL and not MODEL_IS_LOCAL else 'не передаются внешней модели' if not MODEL_IS_LOCAL else 'обрабатываются локально'}\n"
            "Память: личные заметки SQLite\n"
            "История диалога: выключена по умолчанию\n"
            "Лимит: не более 12 запросов к модели в минуту"
        )

    elif action == "help":
        response = (
            "ℹ️ Команды NOVA AI\n\n"
            "/start — главное меню\n"
            "PDF до 5 МБ — извлекаю доступный текст локально; длинный текст отправлю TXT. Скан и фото пока не распознаю (OCR не подключён); аудио и видео не расшифровываю.\n"
            "память — показать сохранённые факты\n"
            "запомни ... — сохранить личную заметку\n"
            "включи историю — сохранять последние сообщения для контекста\n"
            "выключи историю — прекратить сохранение диалога\n"
            "забудь <точный текст> — удалить заметку\n"
            "/leads — найти публичные заказы и подготовить отклики\n"
            "/business — поиск организаций по нише и городу\n"
            "/search — карточки организаций на Яндекс Картах и 2ГИС\n"
            "Формат: салон красоты | Уфа | 20\n"
            "удали мою историю — запросить удаление заметок и истории\n"
            "план <задача> — разбить цель на шаги\n"
            "добавь задачу <название> / мои задачи / выполни задачу <номер>\n"
            "помощь — список команд\n\n"
            "Просто напиши мне сообщение, чтобы начать общение."
        )

    elif action == "computer_help":
        response = (
            "💻 Управление компьютером\n\n"
            + (
                "Бот работает не на Windows-компьютере, поэтому локальные приложения и файлы недоступны. "
                "Защищённый мост к домашнему ПК пока не подключён.\n\n"
                if os.name != "nt"
                else ""
            )
            + "Сейчас доступны команды открытия приложений:\n"
            "• открой калькулятор\n• открой блокнот\n• открой проводник\n• открой Paint\n\n"
            "Также можно попросить создать текстовую заметку: «создай заметку план.txt: текст». "
            "Перед созданием NOVA покажет имя и всё содержимое файла; существующие файлы не перезаписываются.\n\n"
            "Поиск «найди файл проекта <имя>» проверяет только названия файлов в папке проектов NOVA.\n\n"
            "Перед каждым запуском NOVA покажет запрос подтверждения. "
            "Без твоего нажатия ничего не откроется."
        )

    else:
        await callback.answer()
        return

    await callback.answer()
    await callback.message.answer(
        response,
        reply_markup=main_menu()
    )


@dp.message(F.web_app_data)
async def handle_web_app_data(message: Message):
    if not is_allowed(message.from_user.id if message.from_user else None):
        await message.answer("Доступ к NOVA не разрешён.")
        return

    raw_data = message.web_app_data.data
    if len(raw_data.encode("utf-8")) > 4096:
        await message.answer("Запрос слишком длинный. Сократи его и попробуй снова.")
        return

    try:
        payload = json.loads(raw_data)
    except (json.JSONDecodeError, TypeError):
        await message.answer("Не удалось прочитать запрос из Mini App.")
        return

    if not isinstance(payload, dict) or payload.get("version") != 1:
        await message.answer("Формат запроса Mini App не поддерживается.")
        return

    if payload.get("action") == "limits":
        await message.answer(format_usage_report(message.from_user.id), reply_markup=main_menu())
        return

    if payload.get("action") != "ask":
        await message.answer("Формат запроса Mini App не поддерживается.")
        return

    prompt = payload.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 2000:
        await message.answer("Запрос должен содержать от 1 до 2000 символов.")
        return

    if await offer_business_search(message, prompt.strip(), message.from_user.id):
        return
    if await offer_order_search(message, prompt.strip(), message.from_user.id):
        return
    if await offer_memory_clear(message, prompt.strip(), message.from_user.id):
        return

    if await offer_project_search(message, prompt.strip()):
        return

    if await offer_workspace_file(message, prompt.strip(), message.from_user.id):
        return

    if await offer_computer_action(message, prompt.strip(), message.from_user.id):
        return

    await answer_with_nova(message, prompt.strip(), message.from_user.id, from_app=True)


async def _pdf_job(message):
    document = message.document
    try:
        with BoundedPdfBuffer() as buffer:
            await asyncio.wait_for(message.bot.download(document.file_id, destination=buffer, timeout=15), timeout=20)
            data = buffer.getvalue()
        result = await asyncio.to_thread(extract_pdf_text, data)
    except PdfInputError as error:
        await message.answer(str(error))
        return
    except asyncio.TimeoutError:
        await message.answer("Не успел загрузить файл. Попробуй ещё раз.")
        return
    except Exception:
        await message.answer("Не удалось обработать PDF. Попробуй отправить корректный файл меньшего размера.")
        return
    nonempty = result["processed_pages"] - result["empty_pages"]
    summary = (
        f"Просмотрела локально {result['processed_pages']} из {result['total_pages']} страниц. "
        f"Текст найден на {nonempty} страницах."
    )
    if result["truncated"]:
        summary += " Показан фрагмент: до 10 страниц и 12 000 символов."
    if result["empty_pages"]:
        summary += f" Страниц без извлекаемого текста: {result['empty_pages']} (OCR не подключён)."
    summary += " Не передаю документ ИИ и не сохраняю его в памяти NOVA."
    text = result["text"]
    if len(text.encode("utf-16-le")) // 2 > 3900:
        # Keep the entire bounded result in one copyable text file rather
        # than fragmenting it across several Telegram messages. No local file
        # is created, and the original PDF filename is never reused.
        await message.answer_document(
            BufferedInputFile(text.encode("utf-8"), filename="nova-pdf-text.txt"),
            caption=summary + " В TXT находится весь извлечённый фрагмент.",
            reply_markup=main_menu(),
        )
    else:
        await message.answer(summary)
        await answer_long_text(message, text, disable_link_preview=True, reply_markup=main_menu())



def _pdf_done(user_id, task):
    if PDF_TASKS.get(user_id) is task:
        PDF_TASKS.pop(user_id, None)
    if not task.cancelled():
        task.exception()


@dp.message(F.document)
async def handle_pdf_document(message: Message):
    user_id = message.from_user.id if message.from_user else None
    if not is_allowed(user_id):
        await message.answer("Доступ к NOVA не разрешён.")
        return
    if not is_private_chat(message):
        await message.answer("Извлечение текста из PDF доступно только в личном чате с NOVA.")
        return
    document = message.document
    filename = (document.file_name or "").casefold()
    mime = (document.mime_type or "").casefold()
    # Extension-only fallback is appropriate when Telegram did not supply a
    # specific MIME type. An image/audio/other document merely named .pdf
    # must not trigger a content download as if it were a supported PDF.
    is_pdf = mime in {"application/pdf", "application/x-pdf"} or (
        mime in {"", "application/octet-stream"} and filename.endswith(".pdf")
    )
    if not is_pdf:
        await message.answer(unsupported_attachment_reply(message))
        return
    if not isinstance(document.file_size, int) or not 1 <= document.file_size <= PDF_MAX_BYTES:
        await message.answer("Пришли PDF размером до 5 МБ.")
        return
    if user_id in PDF_TASKS or len(PDF_TASKS) >= PDF_MAX_ACTIVE:
        await message.answer("Обработка PDF уже выполняется. Дождись результата.")
        return
    now = time.monotonic()
    if now - PDF_LAST.get(user_id, -float("inf")) < 3:
        await message.answer("Подожди несколько секунд перед следующим PDF.")
        return
    PDF_LAST[user_id] = now
    task = asyncio.create_task(_pdf_job(message))
    PDF_TASKS[user_id] = task
    task.add_done_callback(lambda completed: _pdf_done(user_id, completed))
    await message.answer("Читаю PDF локально: до 10 страниц и 12 000 символов.")
    await asyncio.shield(task)


@dp.message()
async def handle_message(message: Message):
    if not is_allowed(message.from_user.id if message.from_user else None):
        await message.answer("Доступ к NOVA не разрешён.")
        return

    if not message.text:
        if not is_private_chat(message):
            await message.answer("С вложениями помогу только в личном чате с NOVA. Фото, голосовые и видео пока не распознаю.")
            return
        await message.answer(unsupported_attachment_reply(message))
        return

    text = message.text.strip().lower()

    if text == "/поиск" or text.startswith("/поиск "):
        await begin_maps_search(message, message.text.partition(" ")[2].strip())
        return

    if message.from_user and message.from_user.id in PENDING_MAP_SEARCH:
        PENDING_MAP_SEARCH.discard(message.from_user.id)
        if text in {"/cancel", "/отмена", "отмена"}:
            await message.answer("Поиск отменён.", reply_markup=main_menu())
            return
        await process_maps_search(message, message.text.strip())
        return

    if await offer_business_search(message, message.text.strip(), message.from_user.id):
        return
    if await offer_order_search(message, message.text.strip(), message.from_user.id):
        return

    if text in {"/limits", "лимиты", "лимиты nova"}:
        await message.answer(format_usage_report(message.from_user.id), reply_markup=main_menu())
        return

    if await offer_memory_clear(message, message.text.strip(), message.from_user.id):
        return

    if await offer_project_search(message, message.text.strip()):
        return

    if await offer_workspace_file(message, message.text.strip(), message.from_user.id):
        return

    if await offer_computer_action(message, message.text.strip(), message.from_user.id):
        return

    if text == "помощь":
        response = (
            "ℹ️ Команды NOVA AI\n\n"
            "/start — главное меню\n"
            "PDF до 5 МБ — извлекаю доступный текст локально; длинный текст отправлю TXT. Скан и фото пока не распознаю (OCR не подключён); аудио и видео не расшифровываю.\n"
            "память — показать сохранённые факты\n"
            "запомни ... — сохранить личную заметку\n"
            "включи историю / выключи историю — управление контекстом диалогов\n"
            "забудь <точный текст> — удалить заметку\n"
            "/leads — найти публичные заказы и подготовить отклики\n"
            "/business — поиск организаций по нише и городу\n"
            "/search — карточки организаций на Яндекс Картах и 2ГИС\n"
            "Формат: салон красоты | Уфа | 20\n"
            "управление компьютером — доступные действия и подтверждение"
        )
    elif text in ("компьютер", "управление компьютером"):
        response = (
            "💻 Сейчас доступны только Калькулятор, Блокнот, Проводник и Paint. "
            "Напиши «открой калькулятор» или другое приложение из списка; "
            "перед запуском я попрошу одноразовое подтверждение."
        )
    else:
        await answer_with_nova(
            message,
            message.text,
            message.from_user.id,
        )
        return

    await message.answer(response, reply_markup=main_menu())


async def main():
    if not ALLOWED_USER_IDS:
        raise RuntimeError(
            "NOVA_ALLOWED_USER_IDS не настроен. Бот остановлен в безопасном режиме."
        )

    print("================================")
    print("       NOVA AI TELEGRAM")
    print("       Система запущена")
    print("================================")

    delay = 2
    runner = None
    try:
        if MINI_API_PORT:
            from aiohttp import web
            # Do not implicitly take the generic PORT or change an existing
            # public route. The operator explicitly enables this port.
            port = int(MINI_API_PORT)
            if not 1 <= port <= 65535 or not MINI_APP_URL:
                raise RuntimeError("Неверная конфигурация NOVA_MINI_API_PORT / NOVA_MINI_APP_URL.")
            runner = web.AppRunner(
                create_mini_api(TOKEN, ALLOWED_USER_IDS, MINI_APP_URL, mini_app_search,
                                history=LeadHistory(DATA_DIR / "nova_lead_history.db"),
                                deliver=deliver_mini_orders,
                                companies=CompanyNotebook(DATA_DIR / 'nova_company_notebook.db'),
                                deliver_company=deliver_mini_company),
                access_log=None,
            )
            await runner.setup()
            site = web.TCPSite(runner, host="0.0.0.0", port=port)
            await site.start()
            print("NOVA Mini App API запущен.", flush=True)
        while True:
            try:
                await bot.me()
                break
            except TelegramNetworkError:
                print(f"Telegram недоступен. Повтор подключения через {delay} с.", flush=True)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)
        await ensure_search_command_in_menu()
        await dp.start_polling(bot, close_bot_session=False)
    finally:
        if runner is not None:
            await runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
