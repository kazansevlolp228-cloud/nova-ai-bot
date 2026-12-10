"""Private, explicitly requested search and draft-only captions for business cards."""
import asyncio
import re
import secrets
import time

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, Message

from core.business_leads import LeadSearchError, find_leads, format_leads
from core.lead_request import lead_request

CALLBACK = re.compile(r"lead:([A-Za-z0-9_-]{16}):(menu|[1-9]|1[0-5])")


class LeadFlow:
    def __init__(self, owner):
        self.owner = owner
        self.lock = asyncio.Lock()
        self.last = float("-inf")
        self.current = None

    def _allowed(self, user_id, message):
        return bool(self.owner and user_id == self.owner and isinstance(message, Message)
                    and message.chat.type == "private" and message.chat.id == user_id)

    async def lookup(self, message, text, *, slash=False):
        user_id = message.from_user.id if message.from_user else None
        try:
            request = lead_request(text, slash=slash)
        except ValueError as error:
            await message.answer(str(error) if self._allowed(user_id, message)
                                 else "Поиск компаний доступен только владельцу в личном чате.")
            return True
        if request is None:
            return False
        if not self._allowed(user_id, message):
            await message.answer("Поиск компаний доступен только владельцу в личном чате.")
            return True
        if self.lock.locked() or time.monotonic() - self.last < 60:
            await message.answer("Следующий поиск можно начать через минуту.")
            return True
        async with self.lock:
            self.last = time.monotonic()
            self.current = None
            await message.answer("Проверяю открытые карточки салонов.")
            try:
                result = await asyncio.to_thread(find_leads, request.city, request.count,
                                                 telegram_only=request.telegram_only)
            except (LeadSearchError, ValueError) as error:
                await message.answer(str(error))
                return True
            batch = ""
            for line in format_leads(result).splitlines():
                if batch and len(batch) + len(line) > 3700:
                    await message.answer(batch, parse_mode=None, link_preview_options=LinkPreviewOptions(is_disabled=True))
                    batch = ""
                batch += ("\n" if batch else "") + line
            if batch:
                await message.answer(batch, parse_mode=None, link_preview_options=LinkPreviewOptions(is_disabled=True))
            if result.leads:
                token = secrets.token_urlsafe(12)
                self.current = token, time.monotonic() + 900, result
                button = InlineKeyboardButton(text="Подготовить текст о компании", callback_data=f"lead:{token}:menu")
                await message.answer("Могу написать короткий текст по любой карточке. Ничего отправлять не буду.",
                                     reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]]))
        return True

    async def choose(self, callback):
        data = CALLBACK.fullmatch(callback.data or "")
        if not self._allowed(callback.from_user.id, callback.message):
            await callback.answer("Недоступно в этом чате.", show_alert=True)
            return
        if not data or not self.current:
            await callback.answer("Список уже недоступен. Запусти поиск ещё раз.", show_alert=True)
            return
        token, until, result = self.current
        if time.monotonic() >= until or token != data[1]:
            await callback.answer("Список устарел. Запусти поиск ещё раз.", show_alert=True)
            return
        await callback.answer()
        if data[2] == "menu":
            buttons = [[InlineKeyboardButton(text=f"{i}. {item.name[:50]}", callback_data=f"lead:{token}:{i}")]
                       for i, item in enumerate(result.leads, 1)]
            await callback.message.answer("Выбери компанию:", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
            return
        index = int(data[2]) - 1
        if 0 <= index < len(result.leads):
            item = result.leads[index]
            parts = [f"Черновик о компании «{item.name}»", "",
                     f"«{item.name}» указана в открытом справочнике салонов и парикмахерских. Город: {result.city}."]
            if item.address:
                parts.append(f"Адрес из карточки: {item.address}.")
            if item.telegram:
                parts.append(f"Telegram, указанный в карточке: {item.telegram}")
            parts.extend(("", f"Источник: {item.source}", "Текст основан на данных карточки; ничего не отправлено."))
            await callback.message.answer("\n".join(parts), parse_mode=None,
                                          link_preview_options=LinkPreviewOptions(is_disabled=True))
