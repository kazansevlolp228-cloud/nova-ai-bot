"""Offline Telegram media routing: explain limitations, never touch file content."""
import importlib
import os
import unittest
from unittest.mock import AsyncMock, patch

from tools.attachment_help import unsupported_attachment_reply


class AttachmentHelp(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, {"BOT_TOKEN":"123456:synthetic-offline",
                                     "NOVA_ALLOWED_USER_IDS":"71"}):
            cls.b = importlib.import_module("bot")

    async def test_real_dispatcher_explains_types_without_downloading(self):
        from aiogram import Bot
        from aiogram.client.session.base import BaseSession
        from aiogram.types import Message,Update

        sent = []
        class Session(BaseSession):
            async def close(self): pass
            async def stream_content(self,*args,**kwargs):
                raise AssertionError("Unexpected content download")
                yield
            async def make_request(self,bot,method,timeout=None):
                if method.__api_method__ != "sendMessage":
                    raise AssertionError("Unexpected outbound action")
                sent.append(method)
                return Message.model_validate({"message_id":100+len(sent),"date":1,
                    "chat":{"id":method.chat_id,"type":"private"},"text":method.text},context={"bot":bot})
        client = Bot("123456:synthetic-attachment",session=Session())
        async def dispatch(key,value,uid=71,kind="private"):
            update=Update.model_validate({"update_id":42,"message":{
                "message_id":2,"date":1,
                "chat":{"id":uid if kind=="private" else -10001,"type":kind},
                "from":{"id":uid,"is_bot":False,"first_name":"Тест"},
                "caption":"Не выводи этот личный текст и не отправляй модели.",
                key:value}},context={"bot":client})
            await self.b.dp.feed_update(client,update)

        ident={"file_id":"synthetic","file_unique_id":"unique"}
        photo=[{**ident,"width":200,"height":120}]
        cases=[
            ("photo",photo,"OCR","сохранение фото в PDF"),
            ("voice",{**ident,"duration":2},"Расшифровка голосовых","текст"),
            ("audio",{**ident,"duration":2},"аудио","текст"),
            ("video",{**ident,"duration":2,"width":200,"height":120},"кадры","обычным сообщением"),
            ("video_note",{**ident,"duration":2,"length":100},"кадры","обычным сообщением"),
            ("document",{**ident,"file_name":"private_photo.JPG","mime_type":"application/octet-stream"},"OCR","PDF с текстовым слоем"),
            ("document",{**ident,"file_name":"disguised.pdf","mime_type":"image/jpeg"},"OCR","PDF с текстовым слоем"),
            ("document",{**ident,"file_name":"private_recording.ogg","mime_type":"application/octet-stream"},"аудио","текст"),
            ("document",{**ident,"file_name":"private_sheet.xlsx","mime_type":"application/octet-stream"},"Этот тип файла","PDF"),
        ]
        try:
            with patch.object(self.b,"ALLOWED_USER_IDS",frozenset({71})), \
                 patch.object(client,"download",new=AsyncMock(side_effect=AssertionError("Unsupported media must not download"))) as dl, \
                 patch.object(self.b.nova,"think",side_effect=AssertionError("Must not call AI")):
                for key,value,expected,alternative in cases:
                    sent.clear()
                    await dispatch(key,value)
                    self.assertEqual(len(sent),1)
                    self.assertEqual(sent[0].chat_id,71)
                    self.assertIn(expected,sent[0].text)
                    self.assertIn(alternative,sent[0].text)
                    self.assertIn("не скачивала",sent[0].text)
                    self.assertNotIn("private_",sent[0].text)
                    self.assertNotIn("личный текст",sent[0].text)
                sent.clear()
                await dispatch("photo",photo,uid=72)
                self.assertIn("не разрешён",sent[0].text)
                sent.clear()
                await dispatch("voice",{**ident,"duration":2},kind="group")
                self.assertIn("личном чате",sent[0].text)
                dl.assert_not_awaited()
        finally:
            await client.session.close()

    def test_generic_and_sticker_reply(self):
        from types import SimpleNamespace
        self.assertIn("обычный текст",unsupported_attachment_reply(SimpleNamespace()))
        self.assertIn("Стикеры",unsupported_attachment_reply(SimpleNamespace(sticker=object())))
