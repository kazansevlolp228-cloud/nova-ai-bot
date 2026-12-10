import os
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

from aiogram.types import Update
from core import lead_flow
from core.business_leads import BusinessLead, LeadResult, LeadSearchError

with patch.dict(os.environ, {"BOT_TOKEN":"123456:test", "NOVA_ALLOWED_USER_IDS":"123", "NOVA_OWNER_ID":"123"}):
    import bot as app


class LeadDraftTests(unittest.IsolatedAsyncioTestCase):
    async def dispatch(self, text=None, data=None, sender=123, group=False):
        user={"id":sender,"is_bot":False,"first_name":"Demo"}
        chat={"id":-111 if group else sender,"type":"group" if group else "private"}
        msg={"message_id":1,"date":1700000000,"chat":chat,"from":user}
        update={"update_id":1}
        if data:
            update["callback_query"]={"id":"abc","from":user,"chat_instance":"test","message":msg,"data":data}
        else:
            update["message"]={**msg,"text":text}
        await app.dp.feed_update(app.bot, Update.model_validate(update, context={"bot":app.bot}))

    def result(self,*items):
        return LeadResult("Казань",datetime(2026,1,1,tzinfo=timezone.utc),2,False,items)

    async def test_offer_selection_and_draft_never_messages_company(self):
        item=BusinessLead("Салон Маяк","Баумана, 10","https://t.me/demo_salon","https://www.openstreetmap.org/node/42")
        with patch.object(app,"lead_flow",lead_flow.LeadFlow(123)), \
             patch.object(lead_flow,"find_leads",return_value=self.result(item)) as lookup, \
             patch.object(app.bot.session,"make_request",new_callable=AsyncMock) as send:
            await self.dispatch(text="/leads 2 Казань")
            lookup.assert_called_once_with("Казань",2,telegram_only=False)
            k=send.await_args.args[1].reply_markup.inline_keyboard[0][0]
            self.assertEqual(k.text,"Подготовить текст о компании")
            await self.dispatch(data=k.callback_data)
            k=send.await_args.args[1].reply_markup.inline_keyboard[0][0]
            await self.dispatch(data=k.callback_data)
            draft=send.await_args.args[1]
            self.assertIn("Салон Маяк",draft.text); self.assertIn("Баумана, 10",draft.text)
            self.assertIn("openstreetmap.org/node/42",draft.text)
            self.assertEqual(draft.chat_id,123)
            self.assertTrue(all(getattr(req.args[1],"chat_id",123)==123 for req in send.await_args_list))

    async def test_empty_or_unavailable_does_not_offer_unfounded_draft(self):
        for result in (self.result(),LeadSearchError("Источник недоступен")):
            with patch.object(app,"lead_flow",lead_flow.LeadFlow(123)), \
                 patch.object(lead_flow,"find_leads",side_effect=result if isinstance(result,Exception) else None,
                              return_value=result), \
                 patch.object(app.bot.session,"make_request",new_callable=AsyncMock) as send:
                await self.dispatch(text="/leads 2 Казань")
                self.assertIsNone(send.await_args.args[1].reply_markup)

    async def test_owner_only_and_expiry(self):
        with patch.object(app,"lead_flow",lead_flow.LeadFlow(123)), \
             patch.object(lead_flow,"find_leads") as lookup, \
             patch.object(app.bot.session,"make_request",new_callable=AsyncMock) as send:
            await self.dispatch(text="/leads Казань",group=True)
            await self.dispatch(text="/leads Казань",sender=999)
            lookup.assert_not_called()
            token="Abcd1234xyzABCDE"
            app.lead_flow.current=(token, -1,self.result())
            await self.dispatch(data=f"lead:{token}:menu")
            self.assertIn("устарел",send.await_args.args[1].text)
