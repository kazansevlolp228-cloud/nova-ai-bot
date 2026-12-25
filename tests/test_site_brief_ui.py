"""Private Telegram entry points; no production bot, LLM or network calls."""
import asyncio
import importlib
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

UID = 715611


def message(text="", who=UID, kind="private"):
    return SimpleNamespace(
        text=text, chat=SimpleNamespace(type=kind),
        from_user=SimpleNamespace(id=who), answer=AsyncMock(),
        answer_photo=AsyncMock(), answer_document=AsyncMock(), edit_reply_markup=AsyncMock(),
    )


def cb(src, data, who=UID):
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=who),
                           message=src, answer=AsyncMock())


def action(src, verb):
    keyboard = src.answer.await_args.kwargs["reply_markup"].inline_keyboard
    return next(button.callback_data for row in keyboard for button in row
                if button.callback_data.startswith("site:" + verb + ":"))


class SiteBriefUI(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, {"BOT_TOKEN":"123456:offline-test-only",
                                     "NOVA_ALLOWED_USER_IDS": str(UID)}):
            cls.b = importlib.import_module("bot")

    def setUp(self):
        for name, value in (("ALLOWED_USER_IDS", frozenset((UID, UID+1))),
                            ("PENDING_SITE_GENERATIONS", {}), ("SITE_REVISE_USERS", {}),
                            ("PENDING_MAP_SEARCH", set()), ("SITE_GENERATION_TASKS", {})):
            item = patch.object(self.b, name, value)
            item.start(); self.addCleanup(item.stop)
        limited = patch.object(self.b, "consume_model_request", return_value=True)
        self.consume = limited.start(); self.addCleanup(limited.stop)
        builder = patch.object(self.b, "build_attachment", return_value=(b"test-archive", "ZIP"))
        self.build = builder.start(); self.addCleanup(builder.stop)

    async def test_natural_brief_then_edit_then_confirm_only_once(self):
        original = "Создай сайт шиномонтажа. Только шина, без автомобиля.\nНиже — цены."
        first = message(original)
        await self.b.handle_message(first)
        self.assertIn(original, first.answer.await_args.args[0])
        first.answer_photo.assert_not_awaited(); self.build.assert_not_called(); self.consume.assert_not_called()
        edit_key = action(first, "edit"); original_yes = action(first, "yes")
        await self.b.menu_handler(cb(first, edit_key))
        revised = message("Замени красный на оранжевый.")
        await self.b.handle_message(revised)
        merged = original + "\n\nПравка к описанию: " + revised.text
        self.assertIn(merged, revised.answer.await_args.args[0])
        self.build.assert_not_called()
        confirm = action(revised, "yes")
        await self.b.menu_handler(cb(first, original_yes))
        await self.b.menu_handler(cb(revised, confirm, UID+1))
        self.build.assert_not_called()
        await self.b.menu_handler(cb(revised, confirm))
        self.build.assert_called_once_with(merged)
        revised.answer_document.assert_awaited_once()
        await self.b.menu_handler(cb(revised, confirm))
        self.build.assert_called_once()
        self.assertEqual(self.consume.call_count, 1)

    async def test_replace_then_cancel(self):
        original = message("/site Сайт с фотографиями")
        await self.b.handle_message(original)
        await self.b.menu_handler(cb(original, action(original, "edit")))
        replacement = message("заново: Только текст, без фотографий.")
        await self.b.handle_message(replacement)
        shown = replacement.answer.await_args.args[0]
        self.assertIn("Только текст, без фотографий.", shown)
        self.assertNotIn("Сайт с фотографиями", shown)
        await self.b.menu_handler(cb(replacement, action(replacement, "no")))
        self.build.assert_not_called()
        self.assertFalse(self.b.PENDING_SITE_GENERATIONS)

    async def test_group_foreign_callback_and_expiry_do_not_generate(self):
        private = message("сделай сайт для кафе")
        await self.b.handle_message(private)
        yes = action(private, "yes")
        group = message("сделай сайт в группе", kind="group")
        await self.b.handle_message(group)
        self.assertIn("личном чате", group.answer.await_args.args[0])
        await self.b.menu_handler(cb(group, yes))
        await self.b.menu_handler(cb(private, yes, UID+1))
        self.b.PENDING_SITE_GENERATIONS[yes.split(":")[-1]]["expires_at"] = 0
        await self.b.menu_handler(cb(private, yes))
        self.build.assert_not_called()
        self.assertFalse(self.b.PENDING_SITE_GENERATIONS)

    async def test_provider_failure_never_attaches_fake_archive(self):
        private = message("/site Сделай необычную афишу")
        await self.b.handle_message(private)
        self.build.side_effect = RuntimeError("offline")
        status = private.answer.return_value
        await self.b.menu_handler(cb(private, action(private, "yes")))
        private.answer_document.assert_not_awaited()
        self.assertIn("не смог", status.edit_text.await_args.args[0])

    async def test_cancel_revision_stops_flow(self):
        private = message("Создай сайт для выставки")
        await self.b.handle_message(private)
        await self.b.menu_handler(cb(private, action(private, "edit")))
        cancel = message("/cancel")
        await self.b.handle_message(cancel)
        self.assertFalse(self.b.SITE_REVISE_USERS)
        self.build.assert_not_called()

    async def test_reserves_before_first_await_and_survives_handler_cancellation(self):
        first = message("Создай сайт для кафе")
        await self.b.handle_message(first)
        yes = action(first, "yes")
        entered = asyncio.Event()
        release = asyncio.Event()

        async def edit_markup(**kw):
            entered.set()
            await release.wait()

        first.edit_reply_markup.side_effect = edit_markup
        confirmation = asyncio.create_task(self.b.menu_handler(cb(first, yes)))
        try:
            await asyncio.wait_for(entered.wait(), 1)
            self.assertIn(UID, self.b.SITE_GENERATION_TASKS)
            self.build.assert_not_called()
            confirmation.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await confirmation
            second = message("Создай сайт для шиномонтажа")
            await self.b.handle_message(second)
            self.assertIn("Сайт уже создаётся", second.answer.await_args.args[0])
            self.assertFalse(self.b.PENDING_SITE_GENERATIONS)
            cancel = message("/cancel")
            await self.b.handle_message(cancel)
            self.assertIn("Остановить начатый запрос к модели не могу", cancel.answer.await_args.args[0])
            await self.b.menu_handler(cb(first, yes))
            self.build.assert_not_called()
        finally:
            release.set()
            await asyncio.gather(*self.b.SITE_GENERATION_TASKS.values(), return_exceptions=True)
            await asyncio.sleep(0)
        self.build.assert_called_once_with(first.text)
        first.answer_document.assert_awaited_once()
        self.assertNotIn(UID, self.b.SITE_GENERATION_TASKS)
        await self.b.handle_message(message("Создай сайт для школы"))
        self.assertTrue(self.b.PENDING_SITE_GENERATIONS)
