"""Authenticated source configuration status without provider/network calls."""
from datetime import date
import hashlib
import hmac
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import urlencode

from aiohttp.test_utils import TestClient, TestServer

from core.mini_api import create_mini_api
from core.source_status import source_status
from tools import business_sources

TOKEN = "123456:unit-test-only"
OWNER = 887766
ORIGIN = "https://frontend.example"
TODAY = date(2026, 12, 26)


def signed(user_id=OWNER):
    fields = {"auth_date": str(int(time.time())),
              "user": json.dumps({"id":user_id,"first_name":"Test"}),
              "query_id":"non-production"}
    key = hmac.new(b"WebAppData",TOKEN.encode(),hashlib.sha256).digest()
    fields["hash"] = hmac.new(key,"\n".join(f"{k}={v}" for k,v in sorted(fields.items())).encode(),
                              hashlib.sha256).hexdigest()
    return urlencode(fields)


class ConfigurationTests(unittest.TestCase):
    def test_default_configuration_is_honest(self):
        with patch.dict(os.environ,{},clear=True):
            result = source_status(today=TODAY)
        s=result["sources"]
        self.assertTrue(s["orders"]["available"])
        self.assertEqual(s["orders"]["action"],"search")
        self.assertFalse(s["2gis"]["available"])
        self.assertEqual(s["2gis"]["state"],"not_configured")
        self.assertNotIn("expires_at",s["2gis"])
        self.assertEqual(s["yandex_maps"]["state"],"license_required")
        self.assertEqual(s["yandex_services"]["state"],"manual")
        self.assertEqual(s["osm"]["state"],"snapshot_missing")

    def test_demo_expiry_only_from_valid_confirmed_configuration(self):
        env={"NOVA_2GIS_API_KEY":"TEST_KEY_SHOULD_NEVER_LEAK","NOVA_2GIS_MODE":"test"}
        for configured, expected in [("",None),("not-a-date",None),("20270125",None),
                                     ("2037-01-25",None),("2027-01-25","2027-01-25")]:
            with self.subTest(expiry=configured), patch.dict(os.environ,
                    {**env,"NOVA_2GIS_DEMO_EXPIRES_AT":configured},clear=True):
                s=source_status(today=TODAY)["sources"]["2gis"]
                self.assertEqual(s["state"],"test_configured")
                self.assertEqual(s["action"],"check")
                self.assertFalse(s["available"])
                self.assertEqual(s.get("expires_at"),expected)
                self.assertNotIn(env["NOVA_2GIS_API_KEY"],str(s))

    def test_expired_demo_no_provider_call(self):
        with patch.dict(os.environ,{"NOVA_2GIS_API_KEY":"TEST_KEY",
                  "NOVA_2GIS_MODE":"test","NOVA_2GIS_DEMO_EXPIRES_AT":"2000-01-01"},clear=True), \
             patch.object(business_sources,"_request_places") as call:
            s=source_status(today=TODAY)["sources"]["2gis"]
            self.assertEqual(s["state"],"test_expired")
            self.assertEqual(s["action"],"open")
            self.assertFalse(s["available"])
            result=business_sources.find_business_candidates("автосервис","Уфа",status_only=True)
            self.assertEqual(result["cards"],[])
            self.assertIn("истёк",result["note"])
            call.assert_not_called()

    def test_licensed_mode_does_not_claim_miniapp_display(self):
        with patch.dict(os.environ,{"NOVA_2GIS_API_KEY":"TEST","NOVA_2GIS_MODE":"licensed"},clear=True):
            s=source_status(today=TODAY)["sources"]["2gis"]
        self.assertEqual(s["state"],"license_required")
        self.assertFalse(s["available"])

    def test_order_config_unknown_and_rss_only_not_advertised_as_confirmed(self):
        for config in ("", "fl_rss", "workspace,SECRET_UNKNOWN_NAME"):
            with patch.dict(os.environ,{"NOVA_ORDER_SOURCES":config},clear=True):
                status=source_status(today=TODAY)["sources"]["orders"]
                self.assertFalse(status["available"])
                self.assertNotIn("SECRET_UNKNOWN_NAME",str(status))

    def test_local_snapshot_checks_manifest_only_and_does_not_leak_path(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,
                {"NOVA_OSM_SNAPSHOT_DIR":folder},clear=True):
            self.assertFalse(source_status(today=TODAY)["sources"]["osm"]["available"])
            root=Path(folder)
            manifest={"cities":{"уфа":{"license":"ODbL-1.0","file":"ufa.osm",
                                        "date":"2026-12-25","coverage":"Тестовый участок"}}}
            (root/"manifest.json").write_text(json.dumps(manifest),encoding="utf-8")
            self.assertFalse(source_status(today=TODAY)["sources"]["osm"]["available"])
            (root/"ufa.osm").write_text("<osm/>",encoding="utf-8")
            result=source_status(today=TODAY)["sources"]["osm"]
            self.assertEqual(result["state"],"snapshot_configured")
            self.assertTrue(result["available"])
            self.assertNotIn(folder,str(result))
            manifest["cities"]["уфа"]["license"]="unapproved"
            (root/"manifest.json").write_text(json.dumps(manifest),encoding="utf-8")
            self.assertFalse(source_status(today=TODAY)["sources"]["osm"]["available"])


class SourceStatusAPITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.search=AsyncMock()
        self.delivery=AsyncMock()
        app=create_mini_api(TOKEN,{OWNER},ORIGIN,self.search,deliver=self.delivery)
        self.client=TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_authenticated_status_does_not_contact_services(self):
        with patch.dict(os.environ,{"NOVA_2GIS_API_KEY":"SECRET-test",
                                   "NOVA_2GIS_MODE":"test"},clear=True), \
             patch.object(business_sources,"_request_places") as request_places:
            response=await self.client.post("/api/leads/status",json={"init_data":signed()},
                                             headers={"Origin":ORIGIN})
            self.assertEqual(response.status,200)
            result=await response.json()
            self.assertEqual(result["sources"]["2gis"]["state"],"test_configured")
            self.assertNotIn("SECRET-test",str(result))
            self.assertNotIn("auth_date",str(result))
            self.assertEqual(response.headers["Cache-Control"],"no-store")
            self.assertEqual(response.headers["Access-Control-Allow-Origin"],ORIGIN)
            request_places.assert_not_called()
        self.search.assert_not_awaited()
        self.delivery.assert_not_awaited()

    async def test_status_auth_origin_and_options(self):
        for data,origin,expected in [({"init_data":""},ORIGIN,401),
                                     ({"init_data":signed(OWNER+1)},ORIGIN,403),
                                     ({"init_data":signed()},"https://other.example",403)]:
            res=await self.client.post("/api/leads/status",json=data,headers={"Origin":origin})
            self.assertEqual(res.status,expected)
            self.assertNotIn("sources",await res.json())
        response=await self.client.options("/api/leads/status",headers={
            "Origin":ORIGIN,"Access-Control-Request-Method":"POST",
            "Access-Control-Request-Headers":"Content-Type"})
        self.assertEqual(response.status,204)
        self.assertEqual(response.headers["Access-Control-Allow-Origin"],ORIGIN)
        res=await self.client.get("/api/leads/status")
        self.assertEqual(res.status,405)
        self.search.assert_not_awaited()
