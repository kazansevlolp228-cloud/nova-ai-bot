"""Private history and single delivery: synthetic Telegram auth, no external calls."""
import asyncio
import hashlib
import hmac
import json
import sqlite3
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
from urllib.parse import urlencode

from aiohttp.test_utils import TestClient, TestServer

from core.lead_history import LeadHistory, MAX_HISTORY, RETENTION_SECONDS, request_digest
from core.mini_api import create_mini_api, MiniApiError


TOKEN = "123456:unit-test-only"
OWNER = 887766
OTHER = OWNER + 1
ORIGIN = "https://frontend.example"


def signed(uid=OWNER):
    fields = {"auth_date": str(int(time.time())),
              "user": json.dumps({"id": uid, "first_name":"Test"}),
              "query_id": "signed-test"}
    key = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(key, "\n".join(f"{k}={v}" for k,v in sorted(fields.items())).encode(),
                              hashlib.sha256).hexdigest()
    return urlencode(fields)


def order_result():
    return {"summary":"Найден заказ", "note":"Никому не писал.",
            "cards":[{"title":"Разработка сайта", "status":"open", "source":"Workspace",
                      "url":"https://workspace.ru/tenders/site-123/",
                      "published_at":"2026-12-26",
                      "draft":"Уточните ТЗ. foo@example.com +7 999 123-45-67",
                      "excerpt":"пароль: hidden_secret_value",
                      "private":"secret-info", "contact":"foo@example.com"},
                     {"title":"Заявка не проверена", "status":"unknown",
                      "url":"https://workspace.ru/tenders/site-124/"}]}


class HistoryStoreTests(unittest.TestCase):
    def test_retention_limits_receipts_and_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            now = [int(time.time())]
            path = Path(folder) / "history.db"
            store = LeadHistory(path, clock=lambda:now[0])
            digest = request_digest({"query":"сайты","count":1})
            ids = [str(uuid.uuid4()) for _ in range(12)]
            for i, identifier in enumerate(ids):
                now[0] += 1
                self.assertEqual(store.reserve(OWNER, identifier, digest)[0], "created")
                self.assertTrue(store.finish(OWNER, identifier, {"summary":"safe", "cards":[]},
                                             delivery_possible=i == len(ids)-1))
            self.assertEqual(len(store.list(OWNER)), MAX_HISTORY)
            self.assertEqual(store.list(OTHER), [])
            state, old = store.reserve(OWNER, ids[0], digest)
            self.assertEqual(state, "duplicate")
            self.assertIsNone(old["result"])
            self.assertTrue(store.claim_delivery(OWNER, ids[-1]))
            self.assertFalse(store.claim_delivery(OWNER, ids[-1]))
            interrupted = str(uuid.uuid4())
            store.reserve(OWNER, interrupted, digest)
            restarted = LeadHistory(path, clock=lambda: now[0])
            self.assertEqual(restarted.get(OWNER, interrupted)["status"], "interrupted")
            self.assertEqual(restarted.get(OWNER, ids[-1])["delivery_state"], "failed")
            self.assertFalse(restarted.claim_delivery(OWNER, ids[-1]))
            now[0] += RETENTION_SECONDS + 1
            self.assertEqual(restarted.list(OWNER), [])


class HistoryHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = LeadHistory(Path(folder.name) / "history.db")
        self.search = AsyncMock(return_value=order_result())
        self.delivery = AsyncMock()
        self.app = create_mini_api(TOKEN, {OWNER,OTHER}, ORIGIN, self.search,
                                   history=self.store, deliver=self.delivery)
        self.client = TestClient(TestServer(self.app, handler_cancellation=True))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    def req(self, request_id=None, **extra):
        data = {"init_data": signed(), "kind":"orders","query":"сайты",
                "count":2, "request_id":request_id or str(uuid.uuid4())}
        data.update(extra)
        return data

    async def lookup(self, data):
        res = await self.client.post("/api/leads", json=data, headers={"Origin":ORIGIN})
        return res, await res.json()

    async def history(self, uid=OWNER, **extra):
        res = await self.client.post("/api/leads/history",json={"init_data":signed(uid), **extra},
                                     headers={"Origin":ORIGIN})
        return res, await res.json()

    async def test_complete_reopen_duplicate_and_owner_isolation(self):
        data = self.req()
        res, body = await self.lookup(data)
        self.assertEqual(res.status,200)
        self.assertTrue(body["history_saved"])
        self.assertEqual(body["delivery_state"],"sent")
        self.assertEqual(len(body["cards"]),1)
        self.assertNotIn("foo@example.com", str(body))
        self.assertNotIn("hidden_secret_value", str(body))
        self.assertNotIn("+7 999", str(body))
        self.delivery.assert_awaited_once()
        uid, delivered = self.delivery.call_args.args
        self.assertEqual(uid,OWNER)
        self.assertEqual(delivered["cards"], body["cards"])
        res, history = await self.history()
        self.assertEqual(res.status,200)
        self.assertEqual(history["history"][0]["search_id"],data["request_id"])
        self.assertEqual(history["history"][0]["result"]["cards"],body["cards"])
        res, history = await self.history(OTHER, user_id=OWNER)
        self.assertEqual(res.status,200)
        self.assertEqual(history["history"],[])
        res, _ = await self.lookup(data)
        self.assertEqual(res.status,200)
        self.search.assert_awaited_once()
        self.delivery.assert_awaited_once()
        res,_ = await self.lookup(dict(data,query="другое"))
        self.assertEqual(res.status,409)
        # No auth string or raw contacts in persisted database.
        with sqlite3.connect(self.store.path) as db:
            dump = "\n".join(db.iterdump())
        self.assertNotIn("auth_date",dump)
        self.assertNotIn("signed-test",dump)
        self.assertNotIn("foo@example.com",dump)
        self.assertNotIn("hidden_secret_value",dump)

    async def test_webview_aborts_but_job_completes_and_sends_once(self):
        gate, started = asyncio.Event(), asyncio.Event()
        async def slow(uid, kind, params):
            started.set()
            await gate.wait()
            return order_result()
        self.search.side_effect = slow
        payload = self.req()
        pending = asyncio.create_task(self.lookup(payload))
        await asyncio.wait_for(started.wait(),timeout=3)
        response, current = await self.lookup(payload)
        self.assertEqual(response.status,202)
        self.assertEqual(current["status"],"running")
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        response, mid = await self.history()
        self.assertEqual(mid["history"][0]["status"],"running")
        gate.set()
        for _ in range(100):
            row = self.store.get(OWNER,payload["request_id"])
            if row["delivery_state"]=="sent":
                break
            await asyncio.sleep(.01)
        self.assertEqual(row["status"],"done")
        self.assertEqual(row["delivery_state"],"sent")
        self.delivery.assert_awaited_once()
        response, result = await self.lookup(payload)
        self.assertEqual(response.status,200)
        self.assertEqual(result["delivery_state"],"sent")
        self.search.assert_awaited_once()

    async def test_delivery_failure_is_not_replayed(self):
        self.delivery.side_effect = RuntimeError("private chat inaccessible")
        data=self.req()
        res,result=await self.lookup(data)
        self.assertEqual(res.status,200)
        self.assertEqual(result["delivery_state"],"failed")
        self.assertTrue(result["history_saved"])
        res,result=await self.lookup(data)
        self.assertEqual(res.status,200)
        self.assertEqual(result["delivery_state"],"failed")
        self.delivery.assert_awaited_once()

    async def test_directory_data_not_stored_or_sent(self):
        self.search.return_value={"cards":[{"name":"Private directory entry"}],"note":"ручной поиск"}
        data=self.req(kind="business",source="2gis",niche="Автосервис",city="Уфа", count=1)
        res,body=await self.lookup(data)
        self.assertEqual(res.status,200)
        self.assertFalse(body["history_saved"])
        self.assertEqual(self.store.list(OWNER),[])
        self.delivery.assert_not_awaited()

    async def test_rate_limit_rejection_does_not_save_or_send(self):
        self.search.side_effect=MiniApiError(429,"busy","Подожди")
        data=self.req()
        res,_=await self.lookup(data)
        self.assertEqual(res.status,429)
        self.assertEqual(self.store.list(OWNER),[])
        self.delivery.assert_not_awaited()

    async def test_history_auth_and_origin(self):
        res=await self.client.post("/api/leads/history",json={"init_data":""})
        self.assertEqual(res.status,401)
        res=await self.client.post("/api/leads/history",json={"init_data":signed(OWNER+999)})
        self.assertEqual(res.status,403)
        res=await self.client.post("/api/leads/history",json={"init_data":signed()},
                                   headers={"Origin":"https://unrelated.example"})
        self.assertEqual(res.status,403)
        res=await self.client.get("/api/leads/history",params={"init_data":signed()})
        self.assertEqual(res.status,405)
        self.search.assert_not_awaited()
        self.delivery.assert_not_awaited()


class PrivateDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_private_chat_only(self):
        import importlib
        with patch.dict("os.environ",{"BOT_TOKEN":TOKEN,"NOVA_ALLOWED_USER_IDS":str(OWNER)}):
            b=importlib.import_module("bot")
        with patch.object(b,"ALLOWED_USER_IDS",frozenset({OWNER})), \
             patch.object(b.bot,"get_chat",new=AsyncMock(return_value=SimpleNamespace(id=OWNER,type="group"))), \
             patch.object(b.bot,"send_message",new=AsyncMock()) as send:
            with self.assertRaises(RuntimeError):
                await b.deliver_mini_orders(OWNER, order_result())
            send.assert_not_awaited()
        with patch.object(b,"ALLOWED_USER_IDS",frozenset({OWNER})), \
             patch.object(b.bot,"get_chat",new=AsyncMock(return_value=SimpleNamespace(id=OWNER,type="private"))), \
             patch.object(b.bot,"send_message",new=AsyncMock()) as send:
            await b.deliver_mini_orders(OWNER, order_result())
            self.assertEqual(send.await_count,1)
            self.assertEqual(send.call_args.kwargs["chat_id"],OWNER)
            with self.assertRaises(RuntimeError):
                await b.deliver_mini_orders(OTHER, order_result())
            self.assertEqual(send.await_count,1)
