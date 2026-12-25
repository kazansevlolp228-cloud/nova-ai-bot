"""Offline HTTP/auth/guard regression tests; no production token or APIs."""
import hashlib
import hmac
import json
import os
import time
import unittest
from unittest.mock import patch, AsyncMock
from urllib.parse import urlencode

from aiohttp.test_utils import TestClient, TestServer

from core.mini_api import create_mini_api, MiniApiError


TOKEN = "123456:unit-test-only"
OWNER = 887766
ORIGIN = "https://frontend.example"


def signed(uid=OWNER, at=None, **extra):
    fields = {"auth_date": str(int(time.time()) if at is None else at),
              "user": json.dumps({"id": uid, "first_name": "Test"}),
              "query_id": "test-only"}
    fields.update(extra)
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, "\n".join(f"{k}={v}" for k, v in sorted(fields.items())).encode(),
                              hashlib.sha256).hexdigest()
    return urlencode(fields)


class MiniApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.search = AsyncMock(return_value={
            "summary": "Проверка", "note": "Никому не писал.",
            "warnings": ["Проверочный статус"],
            "cards": [
                {"title": "Сайт", "status": "open", "url": "https://workspace.ru/tenders/site-123/",
                 "draft": "Уточните ТЗ.", "contact": "must not expose"},
                {"title": "Не проверен", "status": "unknown", "url": "https://workspace.ru/tenders/site-124/"},
                {"title": "Ссылка не заказа", "status": "open", "url": "https://example.com/"},
            ],
        })
        app = create_mini_api(TOKEN, {OWNER}, ORIGIN + "/app/", self.search)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def request(self, **updates):
        payload = {"init_data": signed(), "kind": "orders", "query": "сайты", "count": 3}
        payload.update(updates)
        response = await self.client.post("/api/leads", json=payload, headers={"Origin": ORIGIN})
        return response, await response.json()

    async def test_authorized_order_cards(self):
        res, body = await self.request()
        self.assertEqual(res.status, 200)
        self.assertEqual(len(body["cards"]), 1)
        self.assertEqual(body["cards"][0]["draft"], "Уточните ТЗ.")
        self.assertNotIn("contact", body["cards"][0])
        self.assertEqual(res.headers["Access-Control-Allow-Origin"], ORIGIN)
        self.assertEqual(res.headers["Cache-Control"], "no-store")
        self.search.assert_awaited_once_with(OWNER, "orders", {"query": "сайты", "count": 3})

    async def test_invalid_stale_tampered_duplicate_auth(self):
        for auth in ["", signed(at=int(time.time()) - 3601),
                     signed(at=int(time.time()) + 500),
                     signed() + "&user=forged",
                     signed().replace("query_id=test-only", "query_id=forged"),
                     signed(user=json.dumps({"id": True})),
                     signed(user=json.dumps({"id": OWNER, "is_bot": True}))]:
            with self.subTest(case=auth[:16]):
                res, body = await self.request(init_data=auth)
                self.assertEqual(res.status, 401)
                self.assertEqual(body["code"], "invalid_auth")
        self.search.assert_not_awaited()

    async def test_not_allowlisted(self):
        response, _ = await self.request(init_data=signed(OWNER + 1))
        self.assertEqual(response.status, 403)
        self.search.assert_not_awaited()

    async def test_bad_payloads(self):
        for changes in [{"count": 0}, {"count": 11}, {"count": True},
                        {"kind": "message"}, {"query": "foo@example.com"},
                        {"query": "пароль: supersecret"},
                        {"query": "https://example.com"}, {"query": "а" * 151},
                        {"kind": "business", "niche": "Салоны", "city": "Уфа", "count": 6},
                        {"kind": "business", "niche": "Салоны", "city": "Уфа", "website_filter": "bad"}]:
            response, body = await self.request(**changes)
            self.assertEqual(response.status, 400, changes)
        self.search.assert_not_awaited()

    async def test_body_cap(self):
        response, body = await self.request(init_data="x"*20000)
        self.assertEqual(response.status, 413)
        self.search.assert_not_awaited()

    async def test_cors_preflight(self):
        response = await self.client.options("/api/leads", headers={
            "Origin": ORIGIN, "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        })
        self.assertEqual(response.status, 204)
        self.assertEqual(response.headers["Access-Control-Allow-Origin"], ORIGIN)
        response = await self.client.post("/api/leads", headers={"Origin":"https://other.example"},
                                          json={"init_data": signed(), "kind":"orders"})
        self.assertEqual(response.status, 403)
        self.assertNotIn("Access-Control-Allow-Origin", response.headers)
        self.search.assert_not_awaited()

    async def test_manual_links_not_catalog_export(self):
        self.search.return_value = {
            "cards":[{"name":"Нельзя выгружать"}], "note":"Тест",
            "manual_links":[{"label":"2ГИС","url":"https://2gis.ru/search/abc"},
                            {"label":"Недопустимый","url":"https://evil.example/"}],
        }
        res, body = await self.request(kind="business", source="2gis", niche="Автосервис",
                                       city="Уфа", website_filter="listed")
        self.assertEqual(res.status, 200)
        self.assertEqual(body["cards"], [])
        self.assertEqual(len(body["manual_links"]), 1)
        self.search.assert_awaited_once_with(OWNER, "business", {
            "source": "2gis", "niche":"Автосервис", "city":"Уфа", "count":3,
            "missing_site": False, "website_filter":"listed"})

    async def test_osm_cards_only_for_explicit_osm_source(self):
        self.search.return_value = {"cards":[
            {"name":"Мастерская", "category":"Автосервис", "city":"Уфа",
             "source":"OpenStreetMap", "status":"Наличие сайта не подтверждено",
             "website_status":"missing", "url":"https://www.openstreetmap.org/node/123",
             "attribution_url":"https://www.openstreetmap.org/copyright",
             "contact":"must not disclose"},
            {"name":"Fake", "source":"2ГИС", "status":"No site"},
        ], "note":"Локальный снимок"}
        res, body = await self.request(kind="business", source="osm", niche="Автосервис", city="Уфа")
        self.assertEqual(res.status, 200)
        self.assertEqual(len(body["cards"]), 1)
        self.assertNotIn("contact", body["cards"][0])
        self.assertTrue(body["cards"][0]["attribution_url"].endswith("/copyright"))

    async def test_worker_errors(self):
        self.search.side_effect = MiniApiError(429, "busy", "Подожди")
        res, body = await self.request()
        self.assertEqual(res.status, 429)
        self.assertEqual(body["code"], "busy")
        self.search.side_effect = RuntimeError("MUST_NOT_LEAK_PRIVATE_TOKEN")
        res, body = await self.request()
        self.assertEqual(res.status, 503)
        self.assertNotIn("MUST_NOT_LEAK", str(body))

    async def test_bundled_miniapp_entry_and_exact_assets(self):
        response = await self.client.get("/miniapp/", headers={"Origin":"https://web.telegram.org"})
        self.assertEqual(response.status, 200)
        self.assertEqual(response.content_type, "text/html")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn("connect-src 'self'", response.headers["Content-Security-Policy"])
        self.assertIn('content="/api/leads"', await response.text())
        for path, mime in [
            ("app.js?v=6", "application/javascript"),
            ("styles.css?v=6", "text/css"),
            ("leads.js?v=9", "application/javascript"),
            ("company-draft.js?v=1", "application/javascript"),
            ("leads.css?v=1", "text/css"),
            ("nova-tech-hero.webp", "image/webp"),
        ]:
            with self.subTest(path=path):
                res = await self.client.get("/miniapp/" + path)
                self.assertEqual(res.status, 200)
                self.assertEqual(res.content_type, mime)
                self.assertEqual(res.headers["X-Content-Type-Options"], "nosniff")
                data = await res.read()
                self.assertGreater(len(data), 0)
                if mime == "image/webp":
                    self.assertEqual(data[:4], b"RIFF")

    async def test_static_paths_never_expose_private_files(self):
        for path in ["/.env", "/bot.py", "/miniapp/.env", "/miniapp/LEADS.md",
                     "/miniapp/data/nova.db", "/miniapp/../bot.py",
                     "/miniapp/%2e%2e/core/mini_api.py", "/miniapp/.git/config"]:
            response = await self.client.get(path)
            self.assertEqual(response.status, 404, path)

    async def test_static_root_redirect_is_fixed(self):
        response = await self.client.get("/miniapp?next=https://external.example",
                                         allow_redirects=False)
        self.assertEqual(response.status, 302)
        self.assertEqual(response.headers["Location"], "/miniapp/")
