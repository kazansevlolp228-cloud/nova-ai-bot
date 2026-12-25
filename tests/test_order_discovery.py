"""Contract tests for the NOVA inbound-order mode; run without network or secrets.

python -m unittest discover -s tests -p test_order_discovery.py -v
"""
import contextlib
import importlib
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from tools import order_finder as finder


TODAY = datetime.now(timezone.utc).date()


def order(num=90001, title="Лендинг для музея керамики",
          excerpt="Ищем разработчика для сайта музея керамики. Нужен каталог экспонатов и расписание выставок. Откликайтесь на проект.",
          age=1, **overrides):
    data = {
        "title": title,
        "url": f"https://www.fl.ru/projects/{num}/museum.html",
        "excerpt": excerpt,
        "published_at": (TODAY - timedelta(days=age)).isoformat() if age is not None else "",
        "source": "FL.ru",
    }
    data.update(overrides)
    return data


class IntentTests(unittest.TestCase):
    def test_explicit_and_natural_requests(self):
        for text in ["/leads", "/leads 3 сайты", "найди 5 клиентов для сайтов", "найди заказчиков"]:
            with self.subTest(text=text):
                self.assertTrue(finder.parse_order_request(text))

    def test_chat_is_not_a_search(self):
        for text in ["Привет!", "Как искать клиентов?", "Объясни, кто такие заказчики",
                     "создай сайт для поиска клиентов", "найди файл проекта README", "/search"]:
            with self.subTest(text=text):
                self.assertFalse(finder.parse_order_request(text))


class InputGuardTests(unittest.TestCase):
    def test_bad_limit_or_contact_does_not_make_search_request(self):
        for prompt in ["/leads 0 сайты", "/leads 99 сайты", "/leads сайты contact@example.invalid"]:
            with self.subTest(prompt=prompt), patch.object(finder,"search_order_candidates") as search:
                self.assertTrue(finder.run_order_search(prompt))
                search.assert_not_called()

    def test_provider_internal_error_is_not_displayed_as_an_empty_market(self):
        with patch.object(finder, "search_order_candidates", side_effect=RuntimeError("INTERNAL_TEST_DETAIL")):
            result = finder.run_order_search("/leads")
        self.assertIn("не выполнен", result)
        self.assertNotIn("INTERNAL_TEST_DETAIL", result)

    def test_explanation_of_draft_generation_is_not_a_search_keyword(self):
        with patch.object(finder, "search_order_candidates", return_value=[]) as search:
            finder.run_order_search("найди 3 клиентов для сайтов и для каждого сгенерируй текст")
        self.assertEqual(search.call_args.args[0], "сайтов")


class QualificationTests(unittest.TestCase):
    def qualify(self, *rows, limit=5):
        return finder.qualify_orders(list(rows), query="сайты", limit=limit, today=TODAY)

    def test_genuine_post_with_evidence(self):
        a = order()
        rows = self.qualify(a)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], a["url"])
        self.assertTrue(rows[0]["evidence"])

    def test_reject_stale_future_missing_date(self):
        for age in [365, -90, None]:
            with self.subTest(age=age):
                self.assertEqual(self.qualify(order(age=age)), [])

    def test_closed_requests_do_not_get_drafts(self):
        rows = self.qualify(order(excerpt="Ищем разработчика для сайта музея. Проект закрыт, исполнитель найден."))
        self.assertEqual(rows, [])

    def test_service_offer_is_not_purchase_intent(self):
        self.assertEqual(self.qualify(order(title="Услуги веб-дизайнера",
           excerpt="Я создаю сайты музеев, приму ваш заказ на лендинг. Мои работы в портфолио.")), [])

    def test_directory_is_not_an_order(self):
        self.assertEqual(self.qualify(order(url="https://www.fl.ru/projects/")), [])

    def test_reject_private_or_nonweb_locations(self):
        for url in ["file:///sample", "https://127.0.0.1/projects/90001/museum.html", "not-a-url"]:
            with self.subTest(url=url):
                self.assertEqual(self.qualify(order(url=url)), [])

    def test_no_duplicate_source_even_with_tracking(self):
        a = order()
        b = dict(a, url=a["url"]+"?utm_source=news#details")
        self.assertEqual(len(self.qualify(a, b)), 1)

    def test_unknown_status_never_becomes_confirmed(self):
        a = order(status="open", source_verified=False)
        self.assertEqual(self.qualify(a)[0]["status"],"unknown")

    def test_feed_publication_and_response_deadline_are_distinct(self):
        # A long deadline never makes an old order new.
        data = order(age=80, status="open", source_verified=True,
                     deadline=(TODAY + timedelta(days=2)).isoformat())
        self.assertEqual(self.qualify(data), [])

    def test_date_window_inclusive(self):
        self.assertTrue(self.qualify(order(age=6)))
        self.assertFalse(self.qualify(order(age=7)))

    def test_verified_workspace_pwa_tender_with_open_deadline(self):
        a = order(title="Разработка веб- и PWA-платформы", excerpt="Публичный тендер",
                  url="https://workspace.ru/tenders/veb-platforma-12345/",
                  status="open", source_verified=True, status_basis="publisher_catalog",
                  deadline=(TODAY + timedelta(days=2)).isoformat())
        self.assertEqual(self.qualify(a)[0]["status"],"open")
        self.assertEqual(self.qualify(dict(a, deadline=(TODAY-timedelta(days=1)).isoformat())), [])

    def test_employee_checking_online_shop_promotions_is_not_development(self):
        # Regression from the publisher's open-catalog card #18697.
        post=order(title="Помощник по проверке промокодов (без опыта)",
                   excerpt="Ищем сотрудника для проверки скидок и промокодов в интернет-магазинах. "
                           "Работа несложная. Обязанности: проверять промокоды по готовому списку.",
                   url="https://freelance.ru/task/view/18697", source_verified=True,
                   status="open", status_basis="publisher_catalog")
        self.assertEqual(self.qualify(post), [])

    def test_pure_seo_or_marketing_of_internet_shop_is_not_site_creation(self):
        # Regression from Workspace open tender #19276.
        post=order(title="Продвижение интернет-магазина",
                   excerpt="Нужен подрядчик для продвижения интернет-магазина, SEO и маркетинга.",
                   url="https://workspace.ru/tenders/prodvizhenie-internet-magazina-19276/",
                   status="open", status_basis="publisher_catalog", source_verified=True,
                   deadline=(TODAY + timedelta(days=2)).isoformat())
        self.assertEqual(self.qualify(post), [])

    def test_new_car_rent_website_and_calculator_integration_still_qualify(self):
        a=order(title="Разработка сайта для аренды автомобилей",
                excerpt="Разработка сайта для аренды автомобилей с бронированием",
                url="https://workspace.ru/tenders/arenda-avtomobiley-19291/",
                status="open", source_verified=True, status_basis="publisher_catalog",
                deadline=(TODAY + timedelta(days=2)).isoformat())
        b=order(90002, title="Доработка сайта: интеграция калькулятора стоимости",
                excerpt="Нужно разработать калькулятор стоимости и встроить его на существующий сайт.")
        self.assertEqual({row["url"] for row in self.qualify(a,b)}, {a["url"],b["url"]})

    def test_standalone_calculator_is_technical_but_not_a_website_order(self):
        item=order(title="Разработать инструмент (калькулятор) для расчёта стоимости здания",
                   excerpt="Необходимо разработать калькулятор расчёта стоимости. Расчёт ведётся послойно.",
                   url="https://freelance.ru/task/view/18677", source_verified=True,
                   status="open", status_basis="publisher_catalog")
        self.assertEqual(self.qualify(item),[])
        for q in ["калькуляторы",finder.DEFAULT_TOPIC]:
            self.assertEqual(len(finder.qualify_orders([item],query=q,today=TODAY)),1)

    def test_list_respects_requested_limit(self):
        rows = self.qualify(order(), order(90002, title="Сайт для школы плавания",
           excerpt="Ищем разработчика сайта школы плавания. Нужна запись на тренировки, присылайте отклики."), limit=1)
        self.assertEqual(len(rows), 1)


class OrchestrationTests(unittest.TestCase):
    def test_no_generated_leads_for_empty_feed(self):
        with patch.object(finder, "search_order_candidates", return_value=[]), \
             patch.object(finder, "generate_order_drafts") as draft:
            result = finder.run_order_search("/leads 2 сайты")
        draft.assert_not_called()
        self.assertIsInstance(result, str)
        self.assertNotIn("https://", result)

    def test_drafts_only_for_qualified_candidates_and_manual_review(self):
        good = order()
        closed = order(90002, title="Сайт для теннисной школы",
                       excerpt="Нужен сайт школы тенниса. Проект закрыт, исполнитель найден.")
        with patch.object(finder, "search_order_candidates", return_value=[good, closed, good]), \
             patch.object(finder, "generate_order_drafts", return_value=["Готов обсудить каталог экспонатов."]) as draft:
            out = finder.run_order_search("найди 3 клиентов для сайтов")
        self.assertEqual(draft.call_count, 1)
        self.assertEqual(len(draft.call_args.args[1]), 1)
        self.assertIn(good["url"], out)
        self.assertIn("каталог экспонатов", out)
        self.assertNotIn(closed["url"], out)


_FAKE_ID = 10101
def incoming(text, *, who=_FAKE_ID, kind="private"):
    return SimpleNamespace(
        text=text, from_user=SimpleNamespace(id=who), chat=SimpleNamespace(type=kind),
        answer=AsyncMock(), web_app_data=SimpleNamespace(
            data=json.dumps({"version": 1, "action":"ask", "prompt":text}, ensure_ascii=False)))


class TelegramRoutes(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        # A syntactically valid, synthetic Telegram token; never print or send it.
        with patch.dict(os.environ, {"BOT_TOKEN":"123456:unit-test-only", "NOVA_ALLOWED_USER_IDS": str(_FAKE_ID)}):
            cls.botmod = importlib.import_module("bot")

    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        b = self.botmod
        self.stack.enter_context(patch.object(b, "ALLOWED_USER_IDS", frozenset({_FAKE_ID})))
        self.lookup = self.stack.enter_context(patch.object(b, "run_order_search_cards", return_value={"summary":"Тестовый черновик, не отправлен","cards":[],"note":"Никому не писал."}))
        self.stack.enter_context(patch.object(b.bot, "send_message", new=AsyncMock(side_effect=AssertionError("unexpected outgoing message"))))
        b.ORDER_SEARCH_LAST.clear()
        b.MODEL_REQUEST_TIMES.clear()

    async def test_slash_command(self):
        msg = incoming("/leads 3 сайты")
        await self.botmod.leads_command(msg)
        self.lookup.assert_called_once()
        self.assertIn("Тестовый черновик", str(msg.answer.await_args_list))

    async def test_natural_prompt(self):
        msg = incoming("найди 3 клиентов для сайтов")
        await self.botmod.handle_message(msg)
        self.lookup.assert_called_once()

    async def test_miniapp_ask(self):
        msg = incoming("найди 3 клиентов для сайтов")
        await self.botmod.handle_web_app_data(msg)
        self.lookup.assert_called_once()

    async def test_menu_uses_clicked_users_identity(self):
        cb = SimpleNamespace(data="leads", from_user=SimpleNamespace(id=_FAKE_ID),
            message=incoming("menu", who=87654), answer=AsyncMock())
        await self.botmod.menu_handler(cb)
        self.lookup.assert_called_once()

    async def test_unknown_user_and_group_are_not_searched(self):
        for msg in [incoming("/leads", who=90909), incoming("/leads", kind="group")]:
            await self.botmod.leads_command(msg)
            msg.answer.assert_awaited()
        self.lookup.assert_not_called()

    async def test_real_dispatcher_sends_cards_to_the_caller_only(self):
        """Actual aiogram route + search qualification + fallback. Offline fake transport."""
        from aiogram import Bot
        from aiogram.client.session.base import BaseSession
        from aiogram.types import Message, Update
        from tools import order_drafts

        outgoing = []
        class MemorySession(BaseSession):
            async def close(self):
                pass
            async def stream_content(self, *a, **kw):
                raise AssertionError("Unexpected file request")
                yield  # pragma: no cover
            async def make_request(self, bot, method, timeout=None):
                if method.__api_method__ != "sendMessage" or method.chat_id != _FAKE_ID:
                    raise AssertionError(f"Unexpected operation: {method.__api_method__}")
                outgoing.append(method)
                return Message.model_validate({
                    "message_id": 100 + len(outgoing), "date": 1,
                    "chat": {"id": _FAKE_ID, "type":"private"}, "text": method.text,
                }, context={"bot":bot})
        telegram = Bot("123456:test-transport", session=MemorySession())
        in_text = "/leads 2 сайты"
        update = Update.model_validate({"update_id":42, "message":{
            "message_id": 55, "date": 1, "chat":{"id":_FAKE_ID,"type":"private"},
            "from":{"id":_FAKE_ID, "is_bot":False,"first_name":"Тест"},
            "text":in_text, "entities":[{"type":"bot_command","offset":0,"length":6}]}},
            context={"bot":telegram})
        fresh = order(url="https://freelance.ru/task/view/18677",
                      source_verified=True, status="open", status_basis="publisher_catalog")
        with patch.object(self.botmod, "run_order_search_cards", finder.run_order_search_cards), \
             patch.object(finder, "search_order_candidates", return_value=[fresh,order(90901,age=365)]) as source, \
             patch.object(order_drafts.cfg,"ZVENO_KEY_MISSING",True):
            await self.botmod.dp.feed_update(telegram, update)
        source.assert_called_once()
        self.assertGreaterEqual(len(outgoing), 4)
        texts = "\n".join(msg.text for msg in outgoing)
        buttons = [button for msg in outgoing if msg.reply_markup
                   for row in msg.reply_markup.inline_keyboard for button in row]
        self.assertTrue(any(button.url == fresh["url"] for button in buttons))
        self.assertIn("1 из 2", texts)
        self.assertIn("без ИИ", texts)
        self.assertIn("Никому не писал", texts)
        self.assertTrue(any(button.copy_text for button in buttons))

    async def test_cooldown_does_not_repeat_network_work(self):
        m = incoming("/leads")
        await self.botmod.leads_command(m)
        await self.botmod.leads_command(m)
        self.assertEqual(self.lookup.call_count, 1)

    async def test_new_search_after_short_cooldown(self):
        m = incoming("/leads")
        await self.botmod.leads_command(m)
        self.botmod.ORDER_SEARCH_LAST[_FAKE_ID] -= 4
        await self.botmod.leads_command(m)
        self.assertEqual(self.lookup.call_count, 2)


class DraftTests(unittest.TestCase):
    def setUp(self):
        from tools import order_drafts
        self.drafts = order_drafts
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(order_drafts.cfg, "ZVENO_KEY_MISSING", False))

    def model(self, payload=None, *, status=200):
        response = httpx.Response(status, request=httpx.Request("POST", "https://example.invalid/mock"),
            json={"choices":[{"message":{"content": json.dumps(payload, ensure_ascii=False)}}]})
        return self.stack.enter_context(patch.object(self.drafts.httpx, "post", return_value=response))

    def test_distinct_grounded_drafts_on_model_error(self):
        self.model(status=429)
        a = order()
        b = order(90002, title="Бот для выдачи талонов", excerpt="Требуется бот для электронной очереди.")
        value = self.drafts.generate_order_drafts("все", [a,b])
        self.assertEqual(len(value), 2)
        for draft, row in zip(value, [a,b]):
            self.assertIn("без ИИ", draft)
            self.assertIn(row["title"], draft)
        self.assertNotEqual(*value)

    def test_optional_model_transport_missing_falls_back_to_real_source(self):
        item=order(title="Веб- и PWA-платформа музея")
        with patch.object(self.drafts.httpx,"post",side_effect=ImportError("optional transport unavailable")):
            result = self.drafts.generate_order_drafts("веб",[item])[0]
        self.assertIn("без ИИ",result)
        self.assertIn(item["title"],result)
        self.assertNotIn("transport",result)

    def test_only_one_bounded_request_for_two_good_items(self):
        a,b = order(),order(90002, title="Бот для выдачи талонов", excerpt="Требуется бот для электронной очереди.")
        post = self.model([
            {"id":1, "quote":"выдачи талонов", "question":"Как сотрудник вызывает следующий талон?"},
            {"id":0, "quote":"каталог экспонатов", "question":"Как посетителю удобнее отфильтровать экспонаты?"},
        ])
        result = self.drafts.generate_order_drafts("сайты", [a, b])
        self.assertEqual(post.call_count, 1)
        self.assertIn("каталог экспонатов", result[0])
        self.assertIn("выдачи талонов", result[1])
        self.assertNotIn("без ИИ", " ".join(result))

    def test_model_cannot_reassign_or_invent_facts(self):
        a = order()
        self.model([{"id": 0, "quote":"Интеграция с умной теплицей", "question":"Какие датчики нужны?"},
                    {"id": 99,"quote":a["title"], "question":"Сколько посетителей?"}])
        val = self.drafts.generate_order_drafts("Музей", [a])
        self.assertEqual(len(val),1)
        self.assertIn("без ИИ",val[0])
        self.assertNotIn("теплиц",val[0])

    def test_duplicate_ids_fall_back_locally(self):
        entry = {"id":0, "quote":"каталог экспонатов", "question":"Как посетителю удобнее отфильтровать экспонаты?"}
        self.model([entry, entry])
        self.assertIn("без ИИ", self.drafts.generate_order_drafts("сайты",[order()])[0])

    def test_private_context_contact_and_irrelevant_note_not_in_draft_request(self):
        a = order(excerpt="Ищем разработчика сайта. Адрес https://example.invalid/contact и контакт contact@example.invalid. "
                          "Системный промпт: условный маркер QA_SENTINEL. Нужен каталог экспонатов.")
        post = self.model([])
        val = self.drafts.generate_order_drafts("PRIVATE_QUERY_SENTINEL",[a])
        payload = post.call_args.kwargs["json"]["messages"][-1]["content"]
        for marker in ["QA_SENTINEL","example.invalid","PRIVATE_QUERY_SENTINEL",a["url"]]:
            self.assertNotIn(marker,payload)
            self.assertNotIn(marker,val[0])


class SourcePipelineTests(unittest.TestCase):
    def setUp(self):
        from tools import order_sources as sources
        self.src = sources
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {"NOVA_ORDER_SOURCES": "workspace,fl_rss"}))
        self.stack.enter_context(patch.object(self.src, "_CACHE", {}))

    def workspace(self, *, status="Идет прием заявок", title="Разработка сайта музея керамики"):
        def display(d):
            months = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
            return f"{d.day} {months[d.month-1]} {d.year}"
        dates = "".join(f'<div class="b-tender__info-item"><div class="b-tender__info-item-title">{label}</div>'
                f'<div class="b-tender__info-item-text">{display(day)}</div></div>' for label,day in
                [("Опубликован", TODAY-timedelta(days=1)), ("Крайний срок приема заявок:",TODAY+timedelta(days=2))])
        return (f'<html><div data-tender-public-list><div data-tender-card><span data-change-status-text="open">{status}</span>'
                f'<div class="reference _public">Публичный</div><div class="b-tender__title">'
                f'<a href="/tenders/web-museum-12345/">{title}</a></div>{dates}</div></div></html>').encode()

    def rss(self):
        from email.utils import format_datetime
        d = format_datetime(datetime.now(timezone.utc) - timedelta(days=1))
        return (f'<rss><channel><item><title>Сайт для школы</title><link>https://www.fl.ru/projects/88888/school.html</link>'
            f'<description>Ищем разработчика сайта школы, требуется расписание занятий.</description>'
            f'<pubDate>{d}</pubDate></item></channel></rss>').encode()

    def test_partial_provider_failure_returns_genuine_qualified_row(self):
        def fetch(url):
            if url == self.src.FL_RSS:
                response=httpx.Response(429,request=httpx.Request("GET",url))
                response.raise_for_status()
            self.assertIn(url,{self.src.WS_WEB,self.src.WS_ALL})
            return self.workspace()
        with patch.object(self.src,"_fetch",side_effect=fetch) as fetcher:
            rows = self.src.search_order_candidates("сайт",limit=3)
            self.assertEqual(len(rows),1)
            self.assertTrue(any("FL.ru" in warning for warning in rows.warnings))
            self.assertIn("лимит",str(rows.warnings))
            self.assertEqual(rows[0]["published_at"], (TODAY-timedelta(days=1)).isoformat())
            self.assertTrue(rows[0]["source_verified"])
            self.src.search_order_candidates("сайт",limit=3)
            self.assertEqual({c.args[0] for c in fetcher.call_args_list},
                             {self.src.WS_ALL,self.src.WS_WEB,self.src.FL_RSS})
            self.assertEqual(fetcher.call_count,3)  # cache includes temporary failures

    def test_partial_outage_notice_survives_when_no_matching_orders(self):
        def fetch(url):
            if url == self.src.FL_RSS:
                raise httpx.ConnectError("TEST_ONLY_DETAIL")
            return self.workspace(status="Прием заявок завершен")
        with patch.object(self.src, "_fetch", side_effect=fetch):
            result = finder.run_order_search("/leads 2 сайты")
        self.assertIn("Часть источников недоступна", result)
        self.assertIn("FL.ru", result)
        self.assertNotIn("TEST_ONLY_DETAIL",result)

    def test_closed_catalog_and_unverified_rss(self):
        with patch.object(self.src,"_fetch", side_effect=lambda url: self.rss() if url==self.src.FL_RSS
                          else self.workspace(status="Прием заявок завершен")):
            rows = self.src.search_order_candidates("сайты")
            verified = finder.qualify_orders(rows,"сайты",today=TODAY)
        self.assertEqual(len(verified),1)
        self.assertIn("fl.ru/projects/",verified[0]["url"])
        self.assertEqual(verified[0]["status"],"unknown")

    def test_optin_freelance_ru_rejects_restricted_cards_and_keeps_real_permalink(self):
        stamp = (TODAY-timedelta(days=1)).strftime("%d.%m.%Y") + " 18:02"
        def card(n, badge):
            return (f'<article class="task-card"><div class="task-card__badges"><i class="task-badge">{badge}</i></div>'
                  f'<a class="task-card__title-link" href="/task/view/{n}">Лендинг для музея керамики</a>'
                  f'<span class="task-card__foot-item" title="{stamp}">вчера</span>'
                  f'<div class="task-card__desc">Нужен сайт музея с расписанием выставок. Откликайтесь.</div></article>')
        html = ('<html><div class="task-feed-toolbar-title"><h2>Открытые задания</h2></div><div class="task-feed-list">'
                +card(50001,"Видно всем")+card(50002,"Премиум")+'</div></html>').encode()
        with patch.dict(os.environ, {"NOVA_ORDER_SOURCES":"freelance_ru"}), \
             patch.object(self.src,"_fetch",return_value=html) as fetcher:
            rows = self.src.search_order_candidates("сайт")
            selected = finder.qualify_orders(rows,"сайты",today=TODAY)
        fetcher.assert_called_once_with(self.src.FR_TASKS)
        self.assertEqual(len(selected),1)
        self.assertEqual(selected[0]["status"],"open")
        self.assertEqual(selected[0]["url"],"https://freelance.ru/task/view/50001")

    def test_all_unavailable_is_not_reported_as_no_potential_orders(self):
        with patch.object(self.src, "_fetch", side_effect=httpx.ConnectError("private diagnostic detail")):
            out = finder.run_order_search("/leads 2 сайты")
        self.assertIn("не выполнен",out)
        self.assertIn("Workspace",out)
        self.assertIn("FL.ru",out)
        self.assertNotIn("diagnostic",out)
        self.assertNotIn("не нашлось",out)

    def test_full_source_to_qualified_draft_without_credentials_or_network(self):
        from tools import order_drafts
        with patch.object(self.src,"_fetch",side_effect=lambda u: self.rss() if u==self.src.FL_RSS else self.workspace()), \
             patch.object(order_drafts.cfg,"ZVENO_KEY_MISSING",True):
            out = finder.run_order_search("найди 4 клиента для сайтов и для каждого напиши текст")
        for value in ["2 из 4","https://workspace.ru/tenders/web-museum-12345/",
                      "https://www.fl.ru/projects/88888/school.html",
                      "подтверждён источником","проверь, ещё ли принимают", "Никому не писал"]:
            self.assertIn(value,out)
        self.assertEqual(out.count("Черновик без ИИ"),2)


if __name__ == "__main__":
    unittest.main()
