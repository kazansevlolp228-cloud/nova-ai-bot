"""Authenticated, read-only NOVA lead lookup for a Telegram Mini App.

Only signed Telegram initData + NOVA's existing owner allowlist authorizes
requests. The chat and Mini App share the injected search guard. No external
messages, recipient contacts, arbitrary URLs, or key exposure.
"""
from __future__ import annotations

import asyncio
from collections import deque
import hashlib
import hmac
import json
import re
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from aiohttp import web

from core.lead_history import request_digest, stored_order_result
from core.source_status import source_status

AUTH_MAX_AGE = 3600
AUTH_CLOCK_SKEW = 60
MAX_INIT_DATA = 8192
MAX_BODY = 16384
_ORDER_FIELDS = frozenset({
    "title", "excerpt", "evidence", "url", "source", "published_at", "deadline",
    "status", "status_label", "eligibility", "budget", "draft", "draft_label",
    "problem", "solution", "value",
})


class MiniApiError(RuntimeError):
    """Fixed public message for a rejected search, never an upstream exception."""
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code
        self.public_message = message


def telegram_user_id(init_data, token, *, now=None):
    """Validate the original initData string using Telegram's documented HMAC."""
    if not isinstance(init_data, str) or not 1 <= len(init_data) <= MAX_INIT_DATA:
        raise ValueError("invalid auth")
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True,
                          max_num_fields=40, encoding="utf-8", errors="strict")
        data = dict(pairs)
        if len(pairs) != len(data):
            raise ValueError("invalid auth")
        signature = data.pop("hash", "")
        if not re.fullmatch(r"[a-fA-F0-9]{64}", signature):
            raise ValueError("invalid auth")
        if any(not re.fullmatch(r"[A-Za-z0-9_]{1,60}", k)
               or "\n" in v or "\r" in v for k, v in data.items()):
            raise ValueError("invalid auth")
        check = "\n".join(f"{key}={value}" for key, value in sorted(data.items()))
        secret = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
        expected = hmac.new(secret, check.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature.lower()):
            raise ValueError("invalid auth")
        if not re.fullmatch(r"[0-9]{1,12}", data.get("auth_date", "")):
            raise ValueError("invalid auth")
        age = (time.time() if now is None else now) - int(data["auth_date"])
        if age < -AUTH_CLOCK_SKEW or age > AUTH_MAX_AGE:
            raise ValueError("expired auth")
        user = json.loads(data.get("user", ""))
        if not isinstance(user, dict):
            raise ValueError("invalid auth")
        user_id = user.get("id")
        if type(user_id) is not int or not 1 <= user_id <= (1 << 52) - 1 or user.get("is_bot") is True:
            raise ValueError("invalid auth")
        return user_id
    except (ValueError, KeyError, TypeError, UnicodeError, RecursionError):
        raise ValueError("invalid or expired auth") from None


def _app_origin(url):
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname
                or parsed.username or parsed.password or parsed.fragment):
            raise ValueError
        host = parsed.hostname.encode("idna").decode("ascii").lower()
        if not re.fullmatch(r"[a-z0-9.-]+", host):
            raise ValueError
        port = parsed.port
        return "https://" + host + (f":{port}" if port and port != 443 else "")
    except (ValueError, TypeError, UnicodeError):
        raise ValueError("NOVA_MINI_APP_URL must be an HTTPS URL") from None


def _body(payload):
    from memory.database import contains_sensitive_secret
    from tools.order_finder import _CONTACT
    from tools.business_sources import _safe_input, SOURCES

    if not isinstance(payload, dict):
        raise MiniApiError(400, "invalid_body", "Неверный формат запроса.")
    kind = payload.get("kind")
    if kind not in ("orders", "business"):
        raise MiniApiError(400, "invalid_kind", "Выбери поиск заказов или организаций.")
    count = payload.get("count", 5)
    limit = 10 if kind == "orders" else 5
    if type(count) is not int or not 1 <= count <= limit:
        raise MiniApiError(400, "invalid_count", f"Укажи количество от 1 до {limit}.")
    if kind == "orders":
        topic = payload.get("query", "")
        if (not isinstance(topic, str) or len(topic) > 150
                or _CONTACT.search(topic) or contains_sensitive_secret(topic)
                or any(ord(c) < 32 for c in topic)):
            raise MiniApiError(400, "invalid_query", "Укажи тему до 150 символов, без контактов, ссылок и секретов.")
        return kind, {"query": topic.strip(), "count": count}
    raw_niche, raw_city = payload.get("niche"), payload.get("city")
    niche, city = _safe_input(raw_niche), _safe_input(raw_city)
    if not niche or not city or contains_sensitive_secret(niche + " " + city):
        raise MiniApiError(400, "invalid_query", "Укажи категорию и город, без личных контактов.")
    source = payload.get("source", "2gis")
    missing_site = payload.get("missing_site", True)
    if (not isinstance(source, str) or (source not in SOURCES and source != "osm")
            or type(missing_site) is not bool):
        raise MiniApiError(400, "invalid_source", "Выбери официальный источник и фильтр.")
    website_filter = payload.get("website_filter", "missing" if missing_site else "all")
    if not isinstance(website_filter, str):
        raise MiniApiError(400, "invalid_filter", "Выбери фильтр сайта.")
    website_filter = {"any": "all", "present": "listed"}.get(website_filter, website_filter)
    if website_filter not in ("all", "listed", "missing"):
        raise MiniApiError(400, "invalid_filter", "Выбери фильтр сайта.")
    return kind, {"niche": niche, "city": city, "count": count, "source": source,
                  "missing_site": website_filter == "missing", "website_filter": website_filter}


def _safe_result(data, kind, requested_source=""):
    from tools.order_finder import _link
    if not isinstance(data, dict):
        raise MiniApiError(503, "unavailable", "Источник сейчас недоступен. Попробуй позже.")
    response = {
        "summary": data.get("summary", "Поиск завершён.") if isinstance(data.get("summary", ""), str) else "Поиск завершён.",
        "cards": [],
        "note": data.get("note", "") if isinstance(data.get("note"), str) else "",
        "warnings": [w[:240] for w in data.get("warnings", [])[:5] if isinstance(w, str)]
            if isinstance(data.get("warnings"), list) else [],
        "manual_links": [],
    }
    if kind == "orders":
        # Fail closed if data ever comes from a worker that does not confirm
        # publisher status. The qualifier already removes stale/closed posts.
        for card in data.get("cards", [])[:10] if isinstance(data.get("cards"), list) else []:
            if not isinstance(card, dict) or card.get("status") != "open" or not _link(card.get("url")):
                continue
            response["cards"].append({k: card[k] for k in _ORDER_FIELDS if isinstance(card.get(k), str)})
    else:
        if requested_source == "osm":
            # OSM cards are allowed only from the licensed local snapshot
            # adapter; allowlisted direct object links and attribution.
            for card in data.get("cards", [])[:5] if isinstance(data.get("cards"), list) else []:
                if not isinstance(card, dict) or card.get("source") != "OpenStreetMap":
                    continue
                url = card.get("url")
                if not isinstance(url, str) or not re.fullmatch(
                    r"https://www\.openstreetmap\.org/(?:node|way|relation)/[1-9]\d{0,19}", url
                ):
                    continue
                if card.get("attribution_url") != "https://www.openstreetmap.org/copyright":
                    continue
                if card.get("website_status") not in ("listed", "missing", "unknown"):
                    continue
                fields = ("name", "category", "city", "source", "status",
                          "website_status", "url", "attribution_url")
                if not all(isinstance(card.get(k), str) and card[k] for k in fields):
                    continue
                response["cards"].append({k: card[k] for k in fields} | {"outreach_allowed": False, "draft_for_review": True})
        # Other providers: official manual links only. Business catalog results must not be
        # exported, retained, used for drafts, or copied into this response.
        for item in data.get("manual_links", [])[:5] if isinstance(data.get("manual_links"), list) else []:
            if not isinstance(item, dict):
                continue
            url, label = item.get("url"), item.get("label")
            if not isinstance(url, str) or not isinstance(label, str):
                continue
            try:
                p = urlsplit(url)
                if (p.scheme != "https" or p.username or p.password or p.port not in (443, None)
                    or p.hostname not in ("2gis.ru", "platform.2gis.ru", "docs.2gis.com",
                                          "yandex.ru", "uslugi.yandex.ru", "www.openstreetmap.org")
                    or p.fragment):
                    continue
                # No arbitrary redirects, only official search and help paths.
                allowed = (
                    p.hostname == "2gis.ru" and p.path.startswith("/search/") and not p.query
                    or p.hostname == "platform.2gis.ru" and p.path in ("/ru", "/ru/") and not p.query
                    or p.hostname == "docs.2gis.com" and p.path == "/platform-manager/demo-key" and not p.query
                    or p.hostname == "yandex.ru" and (
                        p.path == "/maps/" or (
                            p.path in ("/dev/tariffs/doc/ru/geosearch/terms/", "/support/uslugi-masters/ru/orders")
                            and not p.query))
                    or p.hostname == "uslugi.yandex.ru" and p.path == "/" and not p.query
                    or p.hostname == "www.openstreetmap.org" and p.path in ("/", "/copyright") and not p.query
                )
                if allowed:
                    response["manual_links"].append({"url": url, "label": label[:80]})
            except ValueError:
                continue
    return response


_PUBLIC_MINIAPP_ASSETS = {
    "index.html": "text/html",
    "app.js": "application/javascript",
    "styles.css": "text/css",
    "leads.js": "application/javascript",
    "company-draft.js": "application/javascript",
    "leads.css": "text/css",
    "nova-tech-hero.webp": "image/webp",
}
_MINIAPP_CSP = (
    "default-src 'self'; script-src 'self' https://telegram.org; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; "
    "connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'none'"
)


def _mount_public_miniapp(app):
    """Serve only reviewed public assets. No generic filesystem routes."""
    folder = Path(__file__).resolve().parents[1] / "miniapp"
    assets = {}
    for filename, mime in _PUBLIC_MINIAPP_ASSETS.items():
        path = folder / filename
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 1_000_000:
            raise RuntimeError("Bundled Mini App assets are missing or invalid.")
        assets[filename] = (path.read_bytes(), mime)

    def serve_entry(filename):
        body, mime = assets[filename]
        async def handler(_request):
            headers = {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
            }
            if filename == "index.html":
                headers["Content-Security-Policy"] = _MINIAPP_CSP
            return web.Response(body=body, content_type=mime,
                                charset="utf-8" if mime != "image/webp" else None,
                                headers=headers)
        return handler

    # A trailing slash keeps relative CSS/scripts/image URLs under /miniapp/.
    # No user-supplied path, query, or redirect target is read from the URL.
    async def trailing_slash(_request):
        raise web.HTTPFound(location="/miniapp/", headers={"Cache-Control": "no-store"})

    app.router.add_get("/miniapp", trailing_slash)
    app.router.add_get("/miniapp/", serve_entry("index.html"))
    for filename in _PUBLIC_MINIAPP_ASSETS:
        app.router.add_get("/miniapp/" + filename, serve_entry(filename))


def create_mini_api(token, allowed_user_ids, mini_app_url, search, *, history=None, deliver=None, companies=None, deliver_company=None):
    """Build the dedicated API; search is async (user_id, kind, payload)."""
    if not isinstance(token, str) or not token or not allowed_user_ids:
        raise ValueError("Mini App API requires configured Telegram access")
    origin = _app_origin(mini_app_url)
    allowlist = frozenset(allowed_user_ids)
    jobs = set()
    company_calls = {}

    def json_reply(data, *, status=200):
        return web.json_response(data, status=status, headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Vary": "Origin",
        })

    @web.middleware
    async def origin_guard(request, handler):
        if request.path not in ("/api/leads", "/api/leads/history", "/api/leads/status", "/api/leads/companies"):
            # The bundled HTML/assets contain no authenticated data. The
            # strict CORS gate only protects the signed API.
            return await handler(request)
        caller = request.headers.get("Origin")
        if caller and caller != origin:
            return json_reply({"error": "Открой NOVA из официального Mini App.", "code": "invalid_origin"}, status=403)
        response = await handler(request)
        if caller == origin:
            response.headers["Access-Control-Allow-Origin"] = origin
        return response

    app = web.Application(client_max_size=MAX_BODY, middlewares=[origin_guard])

    async def options(request):
        asked = request.headers.get("Access-Control-Request-Method")
        headers = request.headers.get("Access-Control-Request-Headers", "")
        if asked not in ("POST", None) or any(
            x.strip().lower() not in ("content-type", "") for x in headers.split(",")
        ):
            return json_reply({"error": "Неверный запрос.", "code": "invalid_preflight"}, status=400)
        return web.Response(status=204, headers={
            "Access-Control-Allow-Methods": "POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type",
            "Access-Control-Max-Age": "300",
            "Vary": "Origin",
        })

    async def read_authenticated(request):
        if request.query_string or request.content_type != "application/json":
            raise MiniApiError(400, "invalid_body", "Отправь JSON в теле запроса.")
        try:
            payload = await request.json()
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise MiniApiError(400, "invalid_body", "Неверный формат запроса.") from None
        if not isinstance(payload, dict):
            raise MiniApiError(400, "invalid_body", "Неверный формат запроса.")
        try:
            user_id = telegram_user_id(payload.get("init_data"), token)
        except ValueError:
            raise MiniApiError(401, "invalid_auth", "Перезапусти Mini App из Telegram, чтобы продолжить.") from None
        if user_id not in allowlist:
            raise MiniApiError(403, "forbidden", "Доступ к NOVA не разрешён.")
        return user_id, payload

    def reply_error(error):
        if isinstance(error, web.HTTPRequestEntityTooLarge):
            return json_reply({"error": "Запрос слишком длинный.", "code": "too_large"}, status=413)
        if isinstance(error, MiniApiError):
            return json_reply({"error": error.public_message, "code": error.code}, status=error.status)
        return json_reply({"error": "Поиск временно недоступен. Попробуй позже.", "code": "unavailable"}, status=503)

    def job_id(value):
        if value is None:
            return str(uuid.uuid4())
        if not isinstance(value, str) or len(value) != 36:
            raise MiniApiError(400, "invalid_request_id", "Неверный идентификатор поиска.")
        try:
            parsed = uuid.UUID(value)
            if parsed.version != 4 or str(parsed) != value.lower():
                raise ValueError
            return str(parsed)
        except ValueError:
            raise MiniApiError(400, "invalid_request_id", "Неверный идентификатор поиска.") from None

    def row_reply(row):
        if not row:
            raise MiniApiError(409, "history_expired", "Этот поиск уже недоступен в истории. Запусти новый вручную.")
        if row["status"] == "running":
            return json_reply({"status": "running", "search_id": row["search_id"],
                               "created_at": row["created_at"]}, status=202)
        if row["status"] != "done":
            raise MiniApiError(503, "search_failed", "Этот поиск не завершён. Можно запустить новый вручную.")
        if not row["result"]:
            raise MiniApiError(409, "history_expired", "Этот результат уже вышел из истории. Запусти новый вручную.")
        return json_reply(dict(row["result"], search_id=row["search_id"],
                               created_at=row["created_at"], delivery_state=row["delivery_state"],
                               history_saved=True))

    async def run_saved_search(user_id, search_id, params):
        try:
            data = await search(user_id, "orders", params)
            result = stored_order_result(_safe_result(data, "orders"))
            can_deliver = bool(deliver is not None and result["cards"])
            if not history.finish(user_id, search_id, result, delivery_possible=can_deliver):
                raise MiniApiError(503, "not_saved", "Не удалось сохранить результат поиска.")
        except asyncio.CancelledError:
            history.fail(user_id, search_id, interrupted=True)
            raise
        except MiniApiError as err:
            if err.status == 429:
                history.reject(user_id, search_id)
            else:
                history.fail(user_id, search_id)
            raise
        except Exception:
            history.fail(user_id, search_id)
            raise
        # The result is durable before any private message is attempted.
        if can_deliver and history.claim_delivery(user_id, search_id):
            sent = False
            try:
                await asyncio.wait_for(deliver(user_id, result), timeout=45)
                sent = True
            except asyncio.CancelledError:
                raise
            except Exception:
                # The chat may be unavailable or Telegram may have accepted
                # only part of the batch. Never repeat an uncertain send.
                pass
            finally:
                history.delivery_finished(user_id, search_id, sent=sent)
        return history.get(user_id, search_id)

    def observe(task):
        jobs.discard(task)
        if not task.cancelled():
            task.exception()

    async def leads(request):
        try:
            user_id, payload = await read_authenticated(request)
            kind, params = _body(payload)
            if kind != "orders" or history is None:
                # Directory records, including local OSM snapshot listings,
                # are never retained in the history or mirrored into chat.
                result = await search(user_id, kind, params)
                return json_reply(dict(_safe_result(result, kind, params.get("source", "")),
                                       history_saved=False, delivery_state="unavailable"))
            search_id = job_id(payload.get("request_id"))
            state, row = history.reserve(user_id, search_id, request_digest(params))
            if state == "mismatch":
                raise MiniApiError(409, "request_conflict", "Этот идентификатор относится к другому поиску.")
            if state == "limit":
                raise MiniApiError(429, "history_limit", "Достигнут лимит истории за 30 дней.")
            if state == "duplicate":
                return row_reply(row)
            if len(jobs) >= 4:
                history.reject(user_id, search_id)
                raise MiniApiError(429, "busy", "Сейчас выполняются другие поиски.")
            task = asyncio.create_task(run_saved_search(user_id, search_id, params))
            jobs.add(task)
            task.add_done_callback(observe)
            # If the webview closes or disconnects, the tracked job continues.
            # A slow response becomes 202; the client can restore from history.
            try:
                return row_reply(await asyncio.wait_for(asyncio.shield(task), timeout=85))
            except asyncio.TimeoutError:
                return row_reply(history.get(user_id, search_id))
        except (web.HTTPRequestEntityTooLarge, MiniApiError) as err:
            return reply_error(err)
        except Exception as err:
            return reply_error(err)

    async def list_history(request):
        try:
            user_id, _ = await read_authenticated(request)
            if history is None:
                raise MiniApiError(503, "history_unavailable", "История пока недоступна.")
            return json_reply({"history": history.list(user_id),
                               "note": "Сохранены последние 10 поисков заказов за 30 дней. "
                                       "Статус на момент поиска; проверь актуальность заявки. "
                                       "Справочные карточки организаций не сохраняются."})
        except (web.HTTPRequestEntityTooLarge, MiniApiError) as err:
            return reply_error(err)
        except Exception as err:
            return reply_error(err)

    async def run_company_delivery(user_id, company):
        sent = False
        try:
            await asyncio.wait_for(deliver_company(user_id, company), timeout=45)
            sent = True
        except asyncio.CancelledError:
            raise
        except Exception:
            pass  # Telegram may already have accepted the message; never replay.
        finally:
            companies.delivery_finished(user_id, company["id"], sent=sent)
        return companies.get(user_id, company["id"])

    async def company_notebook(request):
        try:
            user_id, payload = await read_authenticated(request)
            if companies is None:
                raise MiniApiError(503, "notebook_unavailable", "Список компаний пока недоступен.")
            now = time.monotonic()
            calls = company_calls.setdefault(user_id, deque())
            while calls and calls[0] <= now - 60:
                calls.popleft()
            if len(calls) >= 90:
                raise MiniApiError(429, "notebook_busy", "Слишком много запросов. Попробуй позже.")
            calls.append(now)
            action = payload.get("action")
            if action == "list" and set(payload) == {"init_data", "action"}:
                return json_reply({"companies": companies.list(user_id),
                                   "note": "Сохранены только твои ручные записи, до 10 активных записей, срок хранения 30 дней. "
                                           "Справочные карточки не сохраняются. Сведения не проверены."})
            if action == "save" and set(payload) == {"init_data", "action", "request_id", "name",
                                                     "category", "observation", "draft"}:
                if payload["request_id"] is None:
                    raise MiniApiError(400, "invalid_request_id", "Нужен идентификатор сохранения.")
                identifier = job_id(payload["request_id"])
                try:
                    state, row = companies.save(user_id, identifier, payload,
                                                delivery_possible=deliver_company is not None)
                except ValueError:
                    raise MiniApiError(400, "invalid_company", "Укажи название, нишу и черновик без контактов, ссылок и секретов.") from None
                if state == "mismatch":
                    raise MiniApiError(409, "request_conflict", "Этот идентификатор относится к другой записи.")
                if state == "limit":
                    raise MiniApiError(429, "notebook_limit", "Достигнут лимит 10 активных компаний.")
                if state == "deleted":
                    raise MiniApiError(409, "company_deleted", "Запись была удалена. Подготовь новый черновик, если нужна новая запись.")
                if state == "identifier_limit":
                    raise MiniApiError(429, "notebook_identifier_limit", "Достигнут лимит новых записей за 30 дней.")
                return json_reply({"company": row})
            if action == "delete" and set(payload) == {"init_data", "action", "id"}:
                if payload["id"] is None:
                    raise MiniApiError(400, "invalid_request_id", "Неверный идентификатор записи.")
                identifier = job_id(payload["id"])
                result = companies.delete(user_id, identifier)
                if result == "missing":
                    raise MiniApiError(404, "company_missing", "Запись недоступна.")
                if result == "pending":
                    raise MiniApiError(409, "company_delivery_pending", "Дождись завершения отправки себе.")
                return json_reply({"deleted": True, "id": identifier})
            if action == "deliver" and set(payload) == {"init_data", "action", "id"}:
                if payload["id"] is None:
                    raise MiniApiError(400, "invalid_request_id", "Неверный идентификатор записи.")
                identifier = job_id(payload["id"])
                row = companies.get(user_id, identifier)
                if row is None:
                    raise MiniApiError(404, "company_missing", "Запись недоступна.")
                if deliver_company is None or row["delivery_state"] != "not_sent":
                    return json_reply({"company": row})
                if len(jobs) >= 4:
                    raise MiniApiError(429, "busy", "Сейчас выполняются другие запросы.")
                if companies.claim_delivery(user_id, identifier):
                    task = asyncio.create_task(run_company_delivery(user_id, row))
                    jobs.add(task)
                    task.add_done_callback(observe)
                    try:
                        row = await asyncio.wait_for(asyncio.shield(task), timeout=45)
                    except asyncio.TimeoutError:
                        row = companies.get(user_id, identifier)
                else:
                    row = companies.get(user_id, identifier)
                return json_reply({"company": row})
            raise MiniApiError(400, "invalid_body", "Неверные поля записи компании.")
        except (web.HTTPRequestEntityTooLarge, MiniApiError) as err:
            return reply_error(err)
        except Exception as err:
            return reply_error(err)

    async def list_source_status(request):
        try:
            # Uses the exact same auth boundary; no external API or history
            # call, and no secret values in the response.
            await read_authenticated(request)
            return json_reply(source_status())
        except (web.HTTPRequestEntityTooLarge, MiniApiError) as err:
            return reply_error(err)
        except Exception as err:
            return reply_error(err)

    async def stop_jobs(_app):
        if jobs:
            _, pending = await asyncio.wait(tuple(jobs), timeout=5)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

    async def health(_request):
        return json_reply({"status": "ok"})

    app.router.add_post("/api/leads", leads)
    app.router.add_options("/api/leads", options)
    app.router.add_post("/api/leads/history", list_history)
    app.router.add_options("/api/leads/history", options)
    app.router.add_post("/api/leads/status", list_source_status)
    app.router.add_options("/api/leads/status", options)
    app.router.add_post("/api/leads/companies", company_notebook)
    app.router.add_options("/api/leads/companies", options)
    app.on_cleanup.append(stop_jobs)
    app.router.add_get("/healthz", health)
    _mount_public_miniapp(app)
    return app
