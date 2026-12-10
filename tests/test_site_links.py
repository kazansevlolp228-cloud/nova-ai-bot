import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from aiohttp.test_utils import TestClient, TestServer

from core.web_builder.site_links import PreviewStore, SitePreview, create_app


def bundle(html, extras=()):
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr("index.html", html)
        archive.writestr("style.css", "body {color: navy}")
        for item in extras:
            archive.writestr(item, "not public")
    return output.getvalue()


class PreviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_unlisted_route_validates_assets_and_expires(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PreviewStore(Path(tmp) / "preview.db", ttl=35)
            with patch("core.web_builder.site_links.time.time", return_value=1700000100):
                token = store.save(bundle('<title>Маяк</title><script>x()</script><meta http-equiv="refresh" content="0;url=https://example.com"><a href="https://example.com">link</a><link rel="stylesheet" href="style.css">'))
                async with TestClient(TestServer(create_app(store))) as client:
                    result = await client.get(f"/p/{token}/index.html")
                    self.assertEqual(result.status, 200)
                    self.assertIn("noindex", result.headers["X-Robots-Tag"])
                    self.assertIn("default-src 'none'", result.headers["Content-Security-Policy"])
                    html = await result.text()
                    self.assertIn("Маяк", html)
                    for bad in ("<script", "http-equiv", "https://example.com"):
                        self.assertNotIn(bad, html)
                    self.assertEqual((await client.get(f"/p/{token}/style.css")).status, 200)
                    for path in ("/",f"/p/{token}/config.json","/p/fake/index.html"):
                        self.assertEqual((await client.get(path)).status,404)
                    with patch("core.web_builder.site_links.time.time", return_value=1700000136):
                        self.assertEqual((await client.get(f"/p/{token}/index.html")).status,404)

    async def test_no_script_bundle_or_credentials_published(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = PreviewStore(Path(tmp) / "preview.db")
            self.assertIsNone(store.save(bundle("<html>x</html>", ("script.js",))))
            self.assertIsNone(store.save(bundle("sk-abcdefghijklmnopqr")))
            self.assertEqual(SitePreview("https://other.invalid").origin, "")
            self.assertEqual(SitePreview("https://abc.bothost.tech/").origin, "https://abc.bothost.tech")
