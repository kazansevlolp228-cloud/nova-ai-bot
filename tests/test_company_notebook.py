"""Owner-entered notebook tests. Synthetic Telegram auth and fake delivery only."""
import asyncio
import importlib
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer

from core.company_notebook import CompanyNotebook, MAX_COMPANIES, RETENTION_SECONDS
from core.mini_api import create_mini_api
from test_lead_history import signed, TOKEN, OWNER, OTHER, ORIGIN


def note(**changes):
    return {"name": "Мастерская «Вектор»", "category": "Шиномонтаж", "observation": "not_found",
            "draft": "Здравствуйте! Рассматриваете онлайн-запись?\nЕсли актуально, обсудим детали."} | changes


def new_id():
    return str(uuid.uuid4())


class NotebookStorage(unittest.TestCase):
    def test_persistence_ownership_idempotency_expiry(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "notes.db"
            now = [1000]
            store = CompanyNotebook(path, clock=lambda: now[0])
            entry = new_id()
            state, row = store.save(OWNER, entry, note(), delivery_possible=True)
            self.assertEqual(state, "created")
            self.assertEqual(row["name"], "Мастерская Вектор")
            self.assertEqual(row["delivery_state"], "not_sent")
            self.assertEqual(store.save(OWNER, entry, note(), delivery_possible=True), ("duplicate", row))
            self.assertEqual(store.save(OWNER, entry, note(draft="Новый текст"), delivery_possible=True)[0], "mismatch")
            self.assertIsNone(store.get(OTHER, entry))
            self.assertFalse(store.claim_delivery(OTHER, entry))
            self.assertTrue(store.claim_delivery(OWNER, entry))
            self.assertFalse(store.claim_delivery(OWNER, entry))
            restarted = CompanyNotebook(path, clock=lambda: now[0])
            self.assertEqual(restarted.list(OWNER)[0]["delivery_state"], "failed")
            self.assertEqual(restarted.list(OTHER), [])
            self.assertFalse(restarted.claim_delivery(OWNER, entry))
            for _ in range(MAX_COMPANIES - 1):
                self.assertEqual(restarted.save(OWNER, new_id(), note(), delivery_possible=True)[0], "created")
            self.assertEqual(restarted.save(OWNER, new_id(), note(), delivery_possible=True)[0], "limit")
            now[0] += RETENTION_SECONDS + 1
            self.assertEqual(restarted.list(OWNER), [])

    def test_owner_delete_replay_tombstone_and_bounded_slots(self):
        with tempfile.TemporaryDirectory() as folder, patch("core.company_notebook.MAX_COMPANY_IDENTIFIERS", 3):
            path = Path(folder) / "notes.db"
            now = [1000]
            store = CompanyNotebook(path, clock=lambda: now[0])
            first, second, third = new_id(), new_id(), new_id()
            store.save(OWNER, first, note(), delivery_possible=True)
            store.save(OWNER, second, note(), delivery_possible=True)
            store.save(OWNER, third, note(), delivery_possible=True)
            store.save(OTHER, first, note(), delivery_possible=True)
            self.assertEqual(store.delete(OTHER, second), "missing")
            self.assertEqual(store.delete(OWNER, first), "deleted")
            self.assertEqual(store.delete(OWNER, first), "deleted")
            self.assertEqual(store.save(OWNER, first, note(), delivery_possible=True)[0], "deleted")
            self.assertEqual(store.save(OWNER, new_id(), note(), delivery_possible=True)[0], "identifier_limit")
            self.assertIsNone(store.get(OWNER, first))
            self.assertIsNotNone(store.get(OTHER, first))
            self.assertFalse(store.claim_delivery(OWNER, first))
            self.assertTrue(store.claim_delivery(OWNER, second))
            self.assertEqual(store.delete(OWNER, second), "pending")
            store.delivery_finished(OWNER, second, sent=True)
            self.assertEqual(store.delete(OWNER, second), "deleted")
            self.assertEqual(store.delete(OWNER, third), "deleted")
            restarted = CompanyNotebook(path, clock=lambda: now[0])
            self.assertEqual(restarted.list(OWNER), [])
            self.assertEqual(restarted.delete(OWNER, first), "deleted")
            self.assertEqual(restarted.save(OWNER, first, note(), delivery_possible=True)[0], "deleted")
            with restarted._transaction() as db:
                self.assertEqual([col[1] for col in db.execute("PRAGMA table_info(company_deleted)")],
                                 ["owner", "id", "deleted_at"])
                self.assertEqual(db.execute("SELECT count(*) FROM company_notes WHERE owner=?", (str(OWNER),)).fetchone()[0],0)
            now[0] += RETENTION_SECONDS + 1
            self.assertEqual(restarted.save(OWNER, new_id(), note(), delivery_possible=True)[0], "created")

    def test_invalid_manual_notes_are_not_stored(self):
        with tempfile.TemporaryDirectory() as folder:
            store = CompanyNotebook(Path(folder) / "notes.db")
            for changes in ({"name":"Иван Петров"}, {"name":"ИП Иванов"}, {"name":"Алексей"},
                            {"category":"https://example.test"}, {"draft":"+7 999 123-45-67"},
                            {"draft":"8 999 123-45-67"}, {"draft":"foo@example.com"},
                            {"draft":"@someone"}, {"draft":"example.com"}, {"draft":"токен: secretcode"},
                            {"draft":"a"*801}, {"draft":"hi\x00hi"}, {"observation":"missing"}, {"draft":""}):
                with self.subTest(changes=changes):
                    with self.assertRaises(ValueError):
                        store.save(OWNER, new_id(), note(**changes), delivery_possible=True)
            self.assertEqual(store.list(OWNER), [])


class NotebookHTTP(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = CompanyNotebook(Path(folder.name) / "notes.db")
        self.search = AsyncMock(return_value={"cards":[{"name":"Provider result"}], "note":"Not retained"})
        self.delivery = AsyncMock()
        self.app = create_mini_api(TOKEN, {OWNER, OTHER}, ORIGIN, self.search, companies=self.store,
                                   deliver_company=self.delivery)
        self.client = TestClient(TestServer(self.app, handler_cancellation=True))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def call(self, action, *, uid=OWNER, headers=None, **fields):
        response = await self.client.post("/api/leads/companies", json={"init_data": signed(uid),
                            "action": action} | fields, headers=headers if headers is not None else {"Origin":ORIGIN})
        return response.status, await response.json()

    async def test_save_no_automatic_delivery_restore_once(self):
        entry = new_id()
        status, saved = await self.call("save", request_id=entry, **note())
        self.assertEqual(status, 200)
        self.delivery.assert_not_awaited()
        duplicate, saved2 = await self.call("save", request_id=entry, **note())
        self.assertEqual(duplicate, 200)
        self.assertEqual(saved, saved2)
        self.assertEqual((await self.call("save", request_id=entry, **note(draft="Изменил")))[0], 409)
        self.assertEqual((await self.call("list"))[1]["companies"], [saved["company"]])
        self.assertEqual((await self.call("list", uid=OTHER))[1]["companies"], [])
        self.assertEqual((await self.call("deliver", uid=OTHER, id=entry))[0], 404)
        self.delivery.assert_not_awaited()
        self.assertEqual((await self.call("deliver", id=entry))[1]["company"]["delivery_state"], "sent")
        self.assertEqual((await self.call("deliver", id=entry))[1]["company"]["delivery_state"], "sent")
        self.delivery.assert_awaited_once_with(OWNER, saved["company"])
        self.assertEqual((await self.call("list"))[1]["companies"][0]["delivery_state"], "sent")
        self.search.assert_not_awaited()

    async def test_delete_exact_item_no_delivery_and_no_recreation(self):
        entry, keep = new_id(), new_id()
        await self.call("save", request_id=entry, **note())
        await self.call("save", request_id=keep, **note())
        await self.call("save", uid=OTHER, request_id=entry, **note())
        self.assertEqual((await self.call("delete", uid=OTHER, id=keep))[0],404)
        self.assertEqual((await self.call("delete", id=entry, recipient=OTHER))[0],400)
        self.assertEqual((await self.call("delete", id=entry, init_data=""))[0],401)
        self.assertEqual((await self.call("delete", id=entry, headers={"Origin":"https://evil.example"}))[0],403)
        self.assertEqual(await self.call("delete", id=entry),(200,{"deleted":True,"id":entry}))
        self.assertEqual(await self.call("delete", id=entry),(200,{"deleted":True,"id":entry}))
        self.assertEqual((await self.call("save", request_id=entry, **note()))[0],409)
        self.assertEqual((await self.call("deliver", id=entry))[0],404)
        self.assertEqual([row["id"] for row in (await self.call("list"))[1]["companies"]],[keep])
        self.assertEqual([row["id"] for row in (await self.call("list",uid=OTHER))[1]["companies"]],[entry])
        self.delivery.assert_not_awaited()

    async def test_bounded_actions_and_independent_owner_limit(self):
        for _ in range(90):
            self.assertEqual((await self.call("list"))[0], 200)
        self.assertEqual((await self.call("list"))[0], 429)
        self.assertEqual((await self.call("list", uid=OTHER))[0], 200)
        self.delivery.assert_not_awaited()

    async def test_disconnect_pending_and_failure_never_replay(self):
        entry = new_id()
        await self.call("save", request_id=entry, **note())
        started, gate = asyncio.Event(), asyncio.Event()
        async def send(*args):
            started.set()
            await gate.wait()
            raise RuntimeError("uncertain")
        self.delivery.side_effect = send
        pending = asyncio.create_task(self.call("deliver", id=entry))
        await asyncio.wait_for(started.wait(), timeout=3)
        self.assertEqual((await self.call("deliver", id=entry))[1]["company"]["delivery_state"], "pending")
        self.assertEqual((await self.call("delete", id=entry))[0],409)
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        gate.set()
        for _ in range(100):
            if self.store.get(OWNER, entry)["delivery_state"] == "failed":
                break
            await asyncio.sleep(.01)
        self.assertEqual((await self.call("deliver", id=entry))[1]["company"]["delivery_state"], "failed")
        self.delivery.assert_awaited_once()

    async def test_auth_validation_and_no_provider_persistence(self):
        for action, fields, status in (
            ("list", {"init_data":""}, 401),
            ("list", {"init_data":signed(OWNER+999)}, 403),
            ("save", {"request_id":None} | note(), 400),
            ("save", {"request_id":new_id(), "provider":"2gis"} | note(), 400),
            ("save", {"request_id":new_id()} | note(draft="https://foo.ru"), 400),
            ("deliver", {"id":new_id(), "recipient":OTHER}, 400)):
            self.assertEqual((await self.call(action, **fields))[0], status)
        self.assertEqual((await self.call("list", headers={"Origin":"https://evil.example"}))[0], 403)
        response = await self.client.options("/api/leads/companies", headers={
            "Origin": ORIGIN, "Access-Control-Request-Method":"POST", "Access-Control-Request-Headers":"content-type"})
        self.assertEqual(response.status, 204)
        self.assertEqual(response.headers["Access-Control-Allow-Origin"], ORIGIN)
        response = await self.client.post("/api/leads", json={"init_data": signed(), "kind":"business",
                            "niche":"Шиномонтаж", "city":"Уфа", "source":"2gis","count":1})
        self.assertEqual(response.status, 200)
        self.assertEqual((await self.call("list"))[1]["companies"], [])
        self.delivery.assert_not_awaited()


class NotebookPrivateDelivery(unittest.IsolatedAsyncioTestCase):
    async def test_only_own_private_chat(self):
        with patch.dict("os.environ", {"BOT_TOKEN":TOKEN,"NOVA_ALLOWED_USER_IDS":str(OWNER)}):
            b = importlib.import_module("bot")
        with patch.object(b,"ALLOWED_USER_IDS",frozenset({OWNER})), \
             patch.object(b.bot,"get_chat",new=AsyncMock(return_value=SimpleNamespace(id=OWNER,type="group"))), \
             patch.object(b.bot,"send_message",new=AsyncMock()) as send:
            with self.assertRaises(RuntimeError):
                await b.deliver_mini_company(OWNER,note())
            send.assert_not_awaited()
        with patch.object(b,"ALLOWED_USER_IDS",frozenset({OWNER})), \
             patch.object(b.bot,"get_chat",new=AsyncMock(return_value=SimpleNamespace(id=OWNER,type="private"))), \
             patch.object(b.bot,"send_message",new=AsyncMock()) as send:
            await b.deliver_mini_company(OWNER,note())
            self.assertEqual(send.await_count,1)
            self.assertEqual(send.call_args.kwargs["chat_id"],OWNER)
            self.assertIn("не отправлено",send.call_args.kwargs["text"])
            with self.assertRaises(RuntimeError):
                await b.deliver_mini_company(OTHER,note())
            self.assertEqual(send.await_count,1)
