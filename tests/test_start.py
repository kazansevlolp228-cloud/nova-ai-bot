import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import GetStickerSet, SendMessage, SendPhoto, SendSticker
from aiogram.types import FSInputFile, Update

getenv = os.getenv
with (
    patch("dotenv.load_dotenv"),
    patch("aiogram.Bot"),
    patch("os.getenv", side_effect=lambda key, default=None: (
        "offline" if key == "BOT_TOKEN" else getenv(key, default)
    )),
):
    import bot


class FakeTelegram:
    id = 100

    def __init__(self, fail=()):
        self.fail = fail
        self.calls = []
        self.uploads = []
        self.sticker_from_api = "fixture-returned-by-telegram"

    async def get_sticker_set(self, *, name):
        await self(GetStickerSet(name=name))
        return SimpleNamespace(stickers=[SimpleNamespace(file_id=self.sticker_from_api)])

    async def __call__(self, method):
        self.calls.append(method)
        if isinstance(method, self.fail):
            raise TelegramBadRequest(method=method, message="Media unavailable")
        upload = getattr(method, "photo", None) or getattr(method, "sticker", None)
        if isinstance(upload, FSInputFile):
            self.uploads.append(b"".join([chunk async for chunk in upload.read(self)]))


class StartTests(unittest.IsolatedAsyncioTestCase):
    async def dispatch(self, telegram, *, user=1, chat_type="private", sticker_set="", mini_app=""):
        update = Update.model_validate({
            "update_id": 1,
            "message": {
                "message_id": 1,
                "date": 0,
                "chat": {"id": 1 if chat_type == "private" else -100, "type": chat_type},
                "from": {"id": user, "is_bot": False, "first_name": "Test"},
                "text": "/start",
                "entities": [{"type": "bot_command", "offset": 0, "length": 6}],
            },
        }, context={"bot": telegram})
        with (
            patch.object(bot, "ALLOWED_USER_IDS", frozenset({1})),
            patch.object(bot, "START_STICKER_SET", sticker_set),
            patch.object(bot, "MINI_APP_URL", mini_app),
        ):
            await bot.dp.feed_update(telegram, update)

    def check_menu(self, message):
        buttons = [button for row in message.reply_markup.inline_keyboard for button in row]
        expected = ["memory", "settings", "help"]
        if os.name == "nt":
            expected.append("computer_help")
        self.assertEqual([button.callback_data for button in buttons], expected)
        self.assertTrue(all(button.url is None for button in buttons))

    async def test_local_photo_and_sticker(self):
        telegram = FakeTelegram()
        await self.dispatch(telegram)
        self.assertEqual([type(call) for call in telegram.calls], [SendPhoto, SendSticker])
        photo, sticker = telegram.calls
        self.assertIn("/site портфолио фотографа", photo.caption)
        self.check_menu(photo)
        self.assertEqual(Path(photo.photo.path).name, "nova-start.jpg")
        self.assertEqual(Path(sticker.sticker.path).name, "nova-star.webp")
        jpeg, webp = telegram.uploads
        self.assertTrue(jpeg.startswith(b"\xff\xd8"))
        self.assertEqual(webp[8:12], b"WEBP")

    async def test_media_rejections_keep_text_and_menu(self):
        telegram = FakeTelegram(fail=(SendPhoto, SendSticker))
        await self.dispatch(telegram)
        self.assertEqual([type(call) for call in telegram.calls], [SendPhoto, SendMessage, SendSticker])
        greeting = telegram.calls[1]
        self.assertIn("/site портфолио фотографа", greeting.text)
        self.check_menu(greeting)

    async def test_missing_local_media_keep_text_and_menu(self):
        telegram = FakeTelegram()
        with patch.object(bot, "START_MEDIA_DIR", bot.START_MEDIA_DIR / "missing"):
            await self.dispatch(telegram)
        self.assertEqual([type(call) for call in telegram.calls], [SendPhoto, SendMessage, SendSticker])
        self.assertEqual(telegram.uploads, [])
        self.check_menu(telegram.calls[1])

    async def test_configured_sticker_set_is_looked_up(self):
        telegram = FakeTelegram()
        await self.dispatch(telegram, sticker_set="NOVASet")
        self.assertEqual([type(call) for call in telegram.calls], [SendPhoto, GetStickerSet, SendSticker])
        self.assertEqual(telegram.calls[1].name, "NOVASet")
        self.assertEqual(telegram.calls[2].sticker, telegram.sticker_from_api)

    async def test_unavailable_sticker_set_uses_local_sticker(self):
        telegram = FakeTelegram(fail=(GetStickerSet,))
        await self.dispatch(telegram, sticker_set="NOVASet")
        self.assertEqual([type(call) for call in telegram.calls], [SendPhoto, GetStickerSet, SendSticker])
        self.assertIsInstance(telegram.calls[2].sticker, FSInputFile)

    async def test_disallowed_user_gets_only_rejection(self):
        telegram = FakeTelegram()
        await self.dispatch(telegram, user=2, sticker_set="NOVASet", mini_app="https://example.com")
        self.assertEqual([type(call) for call in telegram.calls], [SendMessage])
        self.assertIn("Доступ к NOVA", telegram.calls[0].text)
        self.assertIsNone(telegram.calls[0].reply_markup)

    async def test_group_only_gets_invitation_to_private_chat(self):
        telegram = FakeTelegram()
        await self.dispatch(telegram, chat_type="group", sticker_set="NOVASet", mini_app="https://example.com")
        self.assertEqual([type(call) for call in telegram.calls], [SendMessage])
        self.assertIn("личный чат", telegram.calls[0].text)
        self.assertIsNone(telegram.calls[0].reply_markup)

    async def test_configured_mini_app_keeps_reply_keyboard(self):
        telegram = FakeTelegram()
        await self.dispatch(telegram, mini_app="https://example.com")
        self.assertEqual([type(call) for call in telegram.calls], [SendPhoto, SendMessage, SendSticker])
        button = telegram.calls[1].reply_markup.keyboard[0][0]
        self.assertEqual(button.web_app.url, "https://example.com")
