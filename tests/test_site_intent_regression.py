"""Natural Russian build intent: parser and real Telegram dispatch with fake transport."""
from __future__ import annotations

import importlib
import os
import unittest
from unittest.mock import patch, AsyncMock

from core.web_builder.delivery import site_request

PROMPT = "Создай тестовый сайт вымышленной выставки «Северный свет»: русский язык, белый фон, бирюзовый #008C95, асимметричная сетка."


class IntentTests(unittest.TestCase):
    def test_explicit_build_with_safe_modifiers_preserves_all_text(self):
        for prompt in (
            PROMPT,
            "Создай, пожалуйста, тестовый сайт выставки",
            "Сделай мне современный и красивый сайт кафе",
            "Сделай для меня полностью адаптивный сайт",
            "Создай с нуля не шаблонный сайт салона",
            "Нужно создать тестовый веб-сайт",
            "Давай разработаем многостраничный сайт",
            "Хочу пробный лендинг для клининга",
            "Мне нужен демо сайт кафе",
            "Пожалуйста, разработай рабочий интернет-магазин",
            "Создай\nтестовый сайт с белым фоном",
            "Создай для шиномонтажа «Вектор» сайт с белым фоном",
            "Разработай для кафе современный адаптивный сайт",
            "Хочу для музея лендинг с афишей",
            "Сделай пожалуйста для кофейни премиальный сайт",
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(site_request(prompt), prompt)
        self.assertEqual(site_request("/site Выставка"), "Выставка")

    def test_questions_other_tasks_and_indirect_mentions_remain_chat(self):
        for prompt in (
            "Как создать тестовый сайт?",
            "Что такое сайт?",
            "Объясни, как сделать сайт",
            "Можно ли создать сайт?",
            "Подскажи как создать сайт",
            "Сделай текст о сайте",
            "Создай список сайтов",
            "Отредактируй описание сайта",
            "Сделай бота для сайта",
            "Напиши статью про тестовый сайт",
            "Создай презентацию о сайте",
            "Не создавай сайт",
            "Найди клиентов для сайтов",
            "Поищи тестовый сайт",
            "Сделай не сайт, а бот",
            "Создай техническое задание на сайт",
            "Создай для кафе текст про сайт",
            "Разработай для магазина техническое задание на сайт",
            "Сделай для салона логотип и сайт",  # Ambiguous multi-deliverable; stay in chat.
            "Подскажи как сделать для кафе сайт",
            "Создай для кофейни не сайт, а бот",
        ):
            with self.subTest(prompt=prompt):
                self.assertIsNone(site_request(prompt))


class DispatcherIntentTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, {"BOT_TOKEN":"123456:offline-intent-test", "NOVA_ALLOWED_USER_IDS":"71"}):
            cls.b = importlib.import_module("bot")

    async def test_real_dispatcher_shows_exact_brief_without_model(self):
        from aiogram import Bot
        from aiogram.client.session.base import BaseSession
        from aiogram.types import Message,Update
        sent=[]
        class Session(BaseSession):
            async def close(self): pass
            async def stream_content(self,*a,**kw):
                raise AssertionError("Unexpected network")
                yield
            async def make_request(self,bot,method,timeout=None):
                if method.__api_method__!="sendMessage":
                    raise AssertionError("Unexpected outbound action")
                sent.append(method)
                return Message.model_validate({"message_id":100+len(sent),"date":1,"chat":{"id":method.chat_id,"type":"private"},"text":method.text},context={"bot":bot})
        client=Bot("123456:offline",session=Session())
        async def dispatch(text):
            update=Update.model_validate({"update_id":42,"message":{"message_id":2,"date":1,"chat":{"id":71,"type":"private"},
                "from":{"id":71,"is_bot":False,"first_name":"Тест"},"text":text}},context={"bot":client})
            await self.b.dp.feed_update(client,update)
        with patch.object(self.b,"ALLOWED_USER_IDS",frozenset({71})),patch.object(self.b,"PENDING_SITE_GENERATIONS",{}),patch.object(self.b,"SITE_REVISE_USERS",{}),patch.object(self.b,"SITE_GENERATION_TASKS",{}),patch.object(self.b,"build_attachment",side_effect=AssertionError("Unconfirmed build")),patch.object(self.b.nova,"think",return_value="Ответ на вопрос") as ordinary:
            await dispatch(PROMPT)
            self.assertEqual(len(sent),1)
            self.assertIn(PROMPT,sent[0].text)
            self.assertTrue(any(button.callback_data.startswith("site:yes:") for row in sent[0].reply_markup.inline_keyboard for button in row))
            ordinary.assert_not_called()
            self.assertEqual(len(self.b.PENDING_SITE_GENERATIONS),1)
            await dispatch("Как создать тестовый сайт?")
            ordinary.assert_called_once()
            self.assertIn("Ответ на вопрос",sent[-1].text)
            target_first = "Создай для шиномонтажа «Вектор» сайт с белым фоном и формой записи."
            await dispatch(target_first)
            self.assertIn(target_first, sent[-1].text)
            self.assertTrue(any(button.callback_data.startswith("site:yes:") for row in sent[-1].reply_markup.inline_keyboard for button in row))
            ordinary.assert_called_once()  # No inference before confirmation.
        await client.session.close()

    async def test_real_dispatcher_failure_retry_keeps_confirmed_brief(self):
        from aiogram import Bot
        from aiogram.client.session.base import BaseSession
        from aiogram.types import Message, Update

        sent = []

        class Session(BaseSession):
            async def close(self):
                pass

            async def stream_content(self, *a, **kw):
                raise AssertionError("Unexpected network")
                yield

            async def make_request(self, bot, method, timeout=None):
                name = method.__api_method__
                if name not in {"sendMessage", "editMessageReplyMarkup", "answerCallbackQuery",
                               "editMessageText", "sendDocument"}:
                    raise AssertionError(f"Unexpected outbound action: {name}")
                sent.append(method)
                if name == "answerCallbackQuery":
                    return True
                return Message.model_validate({
                    "message_id": getattr(method, "message_id", None) or 100 + len(sent),
                    "date": 1, "chat": {"id": 71, "type": "private"},
                    "text": getattr(method, "text", None),
                    "reply_markup": getattr(method, "reply_markup", None),
                }, context={"bot": bot})

        client = Bot("123456:offline", session=Session())
        author = {"id": 71, "is_bot": False, "first_name": "Тест"}
        chat = {"id": 71, "type": "private"}

        async def dispatch_update(payload):
            await self.b.dp.feed_update(client, Update.model_validate(payload, context={"bot": client}))

        async def click(data, message_id, update_id):
            await dispatch_update({"update_id": update_id, "callback_query": {
                "id": str(update_id), "from": author, "chat_instance": "offline",
                "message": {"message_id": message_id, "chat": chat, "date": 1},
                "data": data,
            }})

        with patch.object(self.b, "ALLOWED_USER_IDS", frozenset({71})), \
                patch.object(self.b, "PENDING_SITE_GENERATIONS", {}), \
                patch.object(self.b, "SITE_REVISE_USERS", {}), \
                patch.object(self.b, "SITE_GENERATION_TASKS", {}), \
                patch.object(self.b, "consume_model_request", return_value=True) as consume, \
                patch.object(self.b, "build_attachment", side_effect=[RuntimeError("offline"), (b"archive", "ZIP")]) as build:
            await dispatch_update({"update_id": 41, "message": {
                "message_id": 2, "date": 1, "chat": chat, "from": author, "text": PROMPT,
            }})
            old_yes = sent[-1].reply_markup.inline_keyboard[0][0].callback_data
            await click(old_yes, 101, 42)
            error_message = sent[-1]
            self.assertEqual(error_message.__api_method__, "editMessageText")
            self.assertIn("не смог", error_message.text)
            retry = error_message.reply_markup.inline_keyboard[0][0].callback_data
            self.assertNotEqual(retry, old_yes)
            build.assert_called_once_with(PROMPT)
            self.assertFalse(any(m.__api_method__ == "sendDocument" for m in sent))
            await click(old_yes, 101, 43)
            build.assert_called_once()
            await click(retry, error_message.message_id, 44)
            self.assertEqual([call.args for call in build.call_args_list], [(PROMPT,), (PROMPT,)])
            self.assertEqual(sum(m.__api_method__ == "sendDocument" for m in sent), 1)
            await click(retry, error_message.message_id, 45)
            self.assertEqual(consume.call_count, 2)
            self.assertEqual(build.call_count, 2)
            self.assertFalse(self.b.PENDING_SITE_GENERATIONS)
        await client.session.close()
