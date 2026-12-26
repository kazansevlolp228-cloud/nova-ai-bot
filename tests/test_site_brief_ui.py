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
        from_user=SimpleNamespace(id=who), answer=AsyncMock(), edit_text=AsyncMock(),
        answer_photo=AsyncMock(), answer_document=AsyncMock(), edit_reply_markup=AsyncMock(),
    )


def cb(src, data, who=UID):
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=who),
                           message=src, answer=AsyncMock())


def action(src, verb, method="answer"):
    keyboard = getattr(src, method).await_args.kwargs["reply_markup"].inline_keyboard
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

    async def failed_brief(self):
        original = "Создай сайт выставки. Белый фон, бирюзовый #008C95.\nБез реальных контактов."
        private = message(original)
        status = message()
        private.answer.return_value = status
        await self.b.handle_message(private)
        yes = action(private, "yes")
        self.build.side_effect = RuntimeError("offline")
        await self.b.menu_handler(cb(private, yes))
        self.assertIn("не смог", status.edit_text.await_args.args[0])
        self.assertIn("возможен расход квоты", status.edit_text.await_args.args[0])
        self.build.assert_called_once_with(original)
        private.answer_document.assert_not_awaited()
        return original, private, yes, status

    async def test_retry_explicit_owner_bound_and_single_use(self):
        original, first, old_yes, failure = await self.failed_brief()
        retry = action(failure, "yes", "edit_text")
        self.assertNotEqual(retry, old_yes)
        self.assertEqual(self.b.PENDING_SITE_GENERATIONS[retry.split(":")[-1]]["prompt"], original)
        await self.b.menu_handler(cb(first, old_yes))
        await self.b.menu_handler(cb(failure, retry, UID+1))
        await self.b.menu_handler(cb(message(kind="group"), retry))
        self.build.assert_called_once()
        self.assertEqual(self.consume.call_count, 1)
        self.build.side_effect = None
        await self.b.menu_handler(cb(failure, retry))
        self.assertEqual(self.build.call_count, 2)
        self.assertEqual(self.build.call_args.args[0], original)
        failure.answer_document.assert_awaited_once()
        self.assertFalse(self.b.PENDING_SITE_GENERATIONS)
        await self.b.menu_handler(cb(failure, retry))
        self.assertEqual(self.build.call_count, 2)
        self.assertEqual(self.consume.call_count, 2)

    async def test_retry_edit_preserves_full_brief_and_requires_confirmation(self):
        original, _, _, failure = await self.failed_brief()
        await self.b.menu_handler(cb(failure, action(failure, "edit", "edit_text")))
        revised = message("Измени только кнопку.")
        await self.b.handle_message(revised)
        merged = original + "\n\nПравка к описанию: " + revised.text
        self.assertIn(merged, revised.answer.await_args.args[0])
        self.build.assert_called_once()
        self.build.side_effect = None
        await self.b.menu_handler(cb(revised, action(revised, "yes")))
        self.assertEqual(self.build.call_args.args[0], merged)

    async def test_retry_cancel_and_expiry_do_not_generate(self):
        _, _, _, failure = await self.failed_brief()
        retry = action(failure, "yes", "edit_text")
        await self.b.menu_handler(cb(failure, action(failure, "no", "edit_text")))
        self.assertIn("Повторная генерация не запускалась", failure.answer.await_args.args[0])
        self.assertFalse(self.b.PENDING_SITE_GENERATIONS)
        await self.b.menu_handler(cb(failure, retry))
        self.build.assert_called_once()
        self.build.reset_mock()
        _, _, _, failure2 = await self.failed_brief()
        retry2 = action(failure2, "yes", "edit_text")
        self.b.PENDING_SITE_GENERATIONS[retry2.split(":")[-1]]["expires_at"] = 0
        await self.b.menu_handler(cb(failure2, retry2))
        self.build.assert_called_once()
        self.assertFalse(self.b.PENDING_SITE_GENERATIONS)

    async def test_retry_cancel_command_does_not_call_model(self):
        _, _, _, failure = await self.failed_brief()
        retry = action(failure, "yes", "edit_text")
        cancel = message("/cancel")
        await self.b.handle_message(cancel)
        self.assertIn("отменено", cancel.answer.await_args.args[0])
        self.assertFalse(self.b.PENDING_SITE_GENERATIONS)
        await self.b.menu_handler(cb(failure, retry))
        self.build.assert_called_once()
        self.consume.assert_called_once()

    async def test_new_brief_invalidates_failed_retry(self):
        _, _, _, failure = await self.failed_brief()
        retry = action(failure, "yes", "edit_text")
        newest = message("Создай сайт для кафе")
        await self.b.handle_message(newest)
        await self.b.menu_handler(cb(failure, retry))
        self.build.assert_called_once()
        self.build.side_effect = None
        await self.b.menu_handler(cb(newest, action(newest, "yes")))
        self.assertEqual(self.build.call_args.args[0], newest.text)
        self.assertEqual(self.consume.call_count, 2)

    async def test_retry_rate_limit_keeps_prompt_without_calling_model(self):
        original, _, _, failure = await self.failed_brief()
        retry = action(failure, "yes", "edit_text")
        self.consume.return_value = False
        denied = cb(failure, retry)
        await self.b.menu_handler(denied)
        denied.answer.assert_awaited_once()
        self.assertIn("Подожди минуту", denied.answer.await_args.args[0])
        self.assertEqual(self.b.PENDING_SITE_GENERATIONS[retry.split(":")[-1]]["prompt"], original)
        self.build.assert_called_once()
        self.consume.return_value = True
        self.build.side_effect = None
        await self.b.menu_handler(cb(failure, retry))
        self.assertEqual(self.build.call_count, 2)
        self.assertEqual(self.build.call_args.args[0], original)

    async def test_delivery_failure_does_not_offer_model_retry(self):
        private = message("Создай сайт для выставки")
        status = message()
        private.answer.return_value = status
        private.answer_document.side_effect = RuntimeError("Telegram offline")
        await self.b.handle_message(private)
        await self.b.menu_handler(cb(private, action(private, "yes")))
        self.assertIn("не удалось подтвердить отправку ZIP", status.edit_text.await_args.args[0])
        self.assertNotIn("reply_markup", status.edit_text.await_args.kwargs)
        self.assertFalse(self.b.PENDING_SITE_GENERATIONS)
        self.build.assert_called_once()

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
