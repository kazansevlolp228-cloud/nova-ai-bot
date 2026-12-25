"""Offline regression and contract tests for lead cards and licensed map lookups."""
import contextlib
import importlib
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock

from tools import order_finder as f

TODAY = datetime.now(timezone(timedelta(hours=3))).date()
CALLER = 19101
DRAFT = "Здравствуйте! Уточните, какие категории автомобилей должны быть доступны в каталоге?"
NOTE = "Никому не писал. Перед откликом проверь условия участия на странице заказа."


def post(num=12345, *, title="Разработка сайта для проката автомобилей", confirmed=True, **extra):
    row = dict(title=title, excerpt="Нужен сайт с каталогом автомобилей, требуется поиск и форма бронирования.",
               url=f"https://workspace.ru/tenders/avto-{num}/",
               published_at=(TODAY-timedelta(days=1)).isoformat(),
               source_verified=confirmed, status="open" if confirmed else "unknown",
               status_basis="publisher_catalog", deadline=(TODAY+timedelta(days=2)).isoformat())
    row.update(extra)
    return row


class OrderCardTests(unittest.TestCase):
    def lookup(self, rows, drafts=None):
        with patch.object(f,"search_order_candidates",return_value=rows), \
             patch.object(f,"generate_order_drafts",return_value=drafts or [DRAFT]*len(rows)) as llm:
            result = f.run_order_search_cards("/leads 5 сайты")
        return result,llm

    def test_only_confirmed_public_orders_have_cards(self):
        a,b = post(),post(12346,confirmed=False,title="Нужен сайт для автосалона")
        result,llm=self.lookup([a,b])
        self.assertEqual(len(result["cards"]),1)
        self.assertEqual(result["cards"][0]["url"],a["url"])
        self.assertEqual(len(llm.call_args.args[1]),1)
        self.assertIn("1 из 5",result["summary"])
        self.assertIn("Никому не писал",result["note"])

    def test_card_draft_is_copy_ready_and_status_is_separate(self):
        reply="Черновик без ИИ, по тексту заявки:\n"+DRAFT
        result,_=self.lookup([post()],[reply])
        item=result["cards"][0]
        self.assertEqual(item["draft"],DRAFT)
        self.assertIn("без ИИ",item["draft_label"])
        for k in ["title","published_at","deadline","problem","solution","value","budget","status_label"]:
            with self.subTest(field=k):
                self.assertTrue(item[k])
        self.assertIn("аренд", " ".join([item["value"],item["solution"]]).lower())

    def test_no_draft_if_only_unverified_or_closed(self):
        result,llm=self.lookup([post(confirmed=False),post(12346,status="closed")])
        self.assertEqual(result["cards"],[])
        llm.assert_not_called()
        self.assertIn("подтвержд",result["summary"])

    def test_unverified_budget_is_not_claimed(self):
        result,_=self.lookup([post(budget="75 000 ₽")])
        self.assertNotIn("75 000",result["cards"][0]["budget"])

    def test_confirmed_publisher_budget_is_preserved(self):
        result,_=self.lookup([post(budget="75 000 ₽",budget_source="publisher")])
        self.assertIn("75 000",result["cards"][0]["budget"])


class PresentationTests(unittest.TestCase):
    def test_copy_text_utf16_limit_not_truncation(self):
        from tools.lead_cards import copy_text_from_draft
        self.assertEqual(copy_text_from_draft("я"*256), "я"*256)
        self.assertEqual(copy_text_from_draft("я"*257), "")
        self.assertEqual(copy_text_from_draft("🙂"*128), "🙂"*128)
        self.assertEqual(copy_text_from_draft("🙂"*129), "")

    def test_copy_text_removes_display_only_annotation(self):
        from tools.lead_cards import copy_text_from_draft
        self.assertEqual(copy_text_from_draft("Черновик без ИИ, по тексту заявки:\n"+DRAFT),DRAFT)

    def test_map_data_not_transformed_into_unsolicited_draft(self):
        from tools.lead_cards import business_review_draft
        listing={"name":"Сервис","category":"Шиномонтаж","source":"2ГИС","url":"https://2gis.ru/firm/123456",
                 "status":"Сайт не указан в 2ГИС"}
        self.assertEqual(business_review_draft(listing),"")
        self.assertEqual(business_review_draft(dict(listing,user_provided=True)),"")
        self.assertEqual(business_review_draft(dict(listing,url="https://uslugi.yandex.ru/profile/123",draft_allowed=True)),"")

    def test_map_unknown_not_described_as_absent_or_confirmed_order(self):
        from tools.lead_cards import business_card_text
        text=business_card_text({"name":"Мастерская","source":"2ГИС","status":"Наличие сайта не проверено"},1,1)
        self.assertIn("не заказ",text)
        self.assertIn("Не удалось подтвердить",text)
        self.assertIn("Автоматизация: неизвестно",text)


class BotCardTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, {"BOT_TOKEN":"456789:qa-test-transport","NOVA_ALLOWED_USER_IDS":str(CALLER)}):
            cls.b=importlib.import_module("bot")

    def setUp(self):
        self.stack=contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        b=self.b
        self.stack.enter_context(patch.object(b,"ALLOWED_USER_IDS",frozenset({CALLER})))
        for key in ["ORDER_SEARCH_LAST","MODEL_REQUEST_TIMES","ORDER_SEARCH_TASKS","BUSINESS_SEARCH_LAST","BUSINESS_SEARCH_TASKS"]:
            value=getattr(b,key,None)
            if value is not None:
                value.clear()
        self.stack.enter_context(patch.object(b.bot,"send_message",new=AsyncMock(side_effect=AssertionError("unexpected outgoing direct send"))))
        self.outgoing=[]

    async def dispatch(self, command, argument="", *, user_id=CALLER, chat_type="private"):
        from aiogram import Bot
        from aiogram.client.session.base import BaseSession
        from aiogram.types import Message,Update
        outgoing=self.outgoing
        class MemorySession(BaseSession):
            async def close(self): pass
            async def stream_content(self,*args,**kwargs):
                raise AssertionError("Unexpected file request")
                yield  # pragma: no cover
            async def make_request(self,bot,method,timeout=None):
                if method.__api_method__!="sendMessage" or method.chat_id!=user_id:
                    raise AssertionError(f"Unexpected external request: {method.__api_method__}")
                outgoing.append(method)
                return Message.model_validate({"message_id":100+len(outgoing),"date":1,
                    "chat":{"id":user_id,"type":chat_type},"text":method.text},context={"bot":bot})
        telegram=Bot("456789:qa-transport",session=MemorySession())
        text=command+(" "+argument if argument else "")
        message={"message_id":42,"date":1,"chat":{"id":user_id,"type":chat_type},
                 "from":{"id":user_id,"is_bot":False,"first_name":"Тест"},
                 "text":text,"entities":[{"type":"bot_command","offset":0,"length":len(command)}]}
        update=Update.model_validate({"update_id":42,"message":message},context={"bot":telegram})
        await self.b.dp.feed_update(telegram,update)

    def buttons(self):
        return [button for method in self.outgoing if getattr(method.reply_markup,"inline_keyboard",None)
                for row in method.reply_markup.inline_keyboard for button in row]

    async def test_leads_cards_have_manual_copy_and_exact_source_open(self):
        from tools import order_drafts
        with patch.object(f,"search_order_candidates",return_value=[post()]) as lookup, \
             patch.object(order_drafts.cfg,"ZVENO_KEY_MISSING",True):
            await self.dispatch("/leads","3 сайты")
        lookup.assert_called_once()
        data=self.buttons()
        copies=[button.copy_text.text for button in data if button.copy_text]
        urls=[button.url for button in data if button.url]
        self.assertEqual(len(copies),1)
        self.assertIn("Здравствуйте",copies[0])
        self.assertNotIn("Черновик без ИИ",copies[0])
        self.assertLessEqual(len(copies[0]),256)
        self.assertIn(post()["url"],urls)
        self.assertTrue(any("Никому не писал" in method.text for method in self.outgoing))
        self.assertTrue(all(method.chat_id==CALLER for method in self.outgoing))

    async def test_long_draft_remains_whole_and_button_never_truncates(self):
        draft=("Здравствуйте! "+"".join(["тестовое предложение. "]*20)).strip()
        with patch.object(f,"search_order_candidates",return_value=[post()]), \
             patch.object(f,"generate_order_drafts",return_value=[draft]):
            await self.dispatch("/leads","3 сайты")
        all_text="\n".join(m.text for m in self.outgoing)
        self.assertIn(draft, all_text)
        buttons=[b.copy_text.text for b in self.buttons() if b.copy_text]
        self.assertTrue(all(len(x)<=256 for x in buttons))
        # Never silently copy a truncated draft as if it were the full message.
        self.assertTrue(not buttons or buttons==[draft])

    async def test_business_dispatch_renders_display_only_source_and_status(self):
        fixture={"cards":[{"name":"Мастерская А","category":"Автосервис","city":"Уфа","source":"2ГИС",
                   "status":"Сайт не указан в 2ГИС","url":"https://2gis.ru/firm/123456",
                   "attribution_url":"https://dev.2gis.ru"}],"manual_links":[],"note":"Проверь данные в оригинале."}
        with patch.object(self.b,"find_business_candidates",return_value=fixture) as provider:
            await self.dispatch("/business","автосервис | Уфа | 3")
        provider.assert_called_once_with("автосервис","Уфа",count=3,source="2gis",missing_site=True)
        sent="\n".join(x.text for x in self.outgoing)
        self.assertIn("Мастерская А",sent)
        self.assertIn("Сайт: Не указан",sent)
        self.assertIn("не доказывает",sent)
        self.assertTrue(all(not b.copy_text for b in self.buttons()))
        self.assertIn("https://2gis.ru/firm/123456",[b.url for b in self.buttons() if b.url])
        self.assertTrue(all(m.chat_id==CALLER for m in self.outgoing))

    async def test_manual_links_without_key_open_official_setup_pages(self):
        with patch.dict(os.environ, {"NOVA_2GIS_API_KEY":""}):
            await self.dispatch("/business","автосервис | Уфа | 3")
        urls=[b.url for b in self.buttons() if b.url]
        self.assertIn("https://platform.2gis.ru/ru",urls)
        self.assertIn("https://docs.2gis.com/platform-manager/demo-key",urls)
        self.assertTrue(any("2gis.ru/search/" in u for u in urls))
        self.assertTrue(all(not b.copy_text for b in self.buttons()))

    async def test_yandex_services_manual_buttons_no_profile_actions(self):
        await self.dispatch("/business","шиномонтаж | Уфа | 3 | yandex_services")
        urls=[b.url for b in self.buttons() if b.url]
        self.assertIn("https://uslugi.yandex.ru/",urls)
        self.assertIn("https://yandex.ru/support/uslugi-masters/ru/orders",urls)
        self.assertTrue(all(not b.copy_text for b in self.buttons()))

    async def test_business_rejects_personal_contact_queries(self):
        with patch.object(self.b,"find_business_candidates") as provider:
            await self.dispatch("/business","@qa_private_user | Уфа | 5")
        provider.assert_not_called()

    async def test_business_unknown_user_not_searched(self):
        with patch.object(self.b,"find_business_candidates") as provider:
            await self.dispatch("/business","автосервис | Уфа | 3",user_id=CALLER+1)
        provider.assert_not_called()


class BusinessSourcesTests(unittest.TestCase):
    def setUp(self):
        from tools import business_sources
        self.src=business_sources
        self.stack=contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {"NOVA_2GIS_MODE":"licensed","NOVA_2GIS_API_KEY":"TEST_KEY_ONLY"}))

    def item(self,identifier="123456",city="Уфа",name="Сервис А"):
        return dict(id=identifier,name=name,type="branch",rubrics=[{"name":"Автосервис"}],
                    adm_div=[{"type":"city","name":city}])

    def payload(self,*items):
        return {"meta":{"code":200},"result":{"items":list(items)}}

    def test_only_confirmed_missing_site_in_source_label(self):
        with patch.object(self.src,"_request_places",return_value=self.payload(self.item())) as req:
            result=self.src.find_business_candidates("автосервис","Уфа",5,missing_site=True)
        req.assert_called_once()
        params=req.call_args.args[0]
        self.assertEqual(str(params["has_site"]).lower(),"false")
        self.assertEqual(params["type"],"branch")
        self.assertLessEqual(int(params["page_size"]),5)
        self.assertEqual(len(result["cards"]),1)
        self.assertEqual(result["cards"][0]["status"],"Сайт не указан в 2ГИС")
        self.assertNotIn("TEST_KEY_ONLY",str(result))

    def test_if_no_filter_website_is_unknown(self):
        with patch.object(self.src,"_request_places",return_value=self.payload(self.item())) as req:
            result=self.src.find_business_candidates("автосервис","Уфа",5,missing_site=False)
        self.assertNotEqual(str(req.call_args.args[0].get("has_site")).lower(),"false")
        self.assertEqual(result["cards"][0]["status"],"Наличие сайта не проверено")

    def test_no_missing_site_claim_without_verified_city(self):
        with patch.object(self.src,"_request_places",return_value=self.payload(
            self.item(identifier="123456",city="Казань"),self.item(identifier="123457",city="Уфа"))):
            result=self.src.find_business_candidates("автосервис","Уфа")
        self.assertEqual(len(result["cards"]),1)
        self.assertIn("123457",result["cards"][0]["url"])

    def test_key_absent_never_claims_any_business(self):
        with patch.dict(os.environ,{"NOVA_2GIS_API_KEY":""}),patch.object(self.src,"_request_places") as req:
            result=self.src.find_business_candidates("автосервис","Уфа")
        req.assert_not_called()
        self.assertEqual(result["cards"],[])
        self.assertTrue(result["note"])
        self.assertTrue(result["manual_links"])

    def test_test_api_mode_never_redisplays_directory_records(self):
        with patch.dict(os.environ,{"NOVA_2GIS_MODE":"test"}),patch.object(self.src,"_request_places",
             return_value=self.payload(self.item(name="НЕ ПОКАЗЫВАТЬ ТЕСТОВОЕ ИМЯ"))) as req:
            result=self.src.find_business_candidates("автосервис","Уфа")
        self.assertEqual(result["cards"],[])
        self.assertNotIn("НЕ ПОКАЗЫВАТЬ",str(result))
        self.assertTrue(result["note"])

    def test_http_failure_does_not_claim_found_businesses_or_show_key(self):
        from urllib.error import HTTPError
        with patch.object(self.src,"_request_places",side_effect=HTTPError("https://catalog.api.2gis.com/?key=TEST_KEY_ONLY",429,"TEST_ONLY",{},None)) as req:
            result=self.src.find_business_candidates("автосервис","Уфа")
        req.assert_called_once()
        self.assertEqual(result["cards"],[])
        self.assertTrue(result["note"])
        self.assertNotIn("TEST_KEY_ONLY",str(result))

    def test_yandex_services_manual_only_no_profiles_or_outreach(self):
        for source in ["yandex_services","yandex_maps"]:
            with self.subTest(source=source),patch.object(self.src,"_request_places") as req:
                result=self.src.find_business_candidates("автосервис","Уфа",source=source)
            req.assert_not_called()
            self.assertEqual(result["cards"],[])
            self.assertTrue(result["manual_links"])
            self.assertIn("yandex",str(result["manual_links"]).lower())


if __name__=="__main__":
    unittest.main()
