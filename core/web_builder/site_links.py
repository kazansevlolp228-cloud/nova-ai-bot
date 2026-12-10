"""Access-by-link, expiring static previews for NOVA's generated pages."""

import asyncio
import logging
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile

from aiohttp import web
from bs4 import BeautifulSoup
from memory.database import DATA_DIR, contains_sensitive_secret

LOG = logging.getLogger(__name__)
FILES = {"index.html": "text/html", "style.css": "text/css"}
TOKEN = re.compile(r"[A-Za-z0-9_-]{32}")
SECRET = re.compile(r"\b(?:sk|ghp|xoxb)[-_][A-Za-z0-9_-]{16,}\b", re.I)
MAX_PAGE = 256_000
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": ("default-src 'none'; style-src 'self' 'unsafe-inline'; "
                                "base-uri 'none'; form-action 'none'; frame-ancestors 'none'; "
                                "sandbox allow-same-origin"),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
}


class PreviewStore:
    def __init__(self, path, *, ttl=86400):
        self.path = Path(path)
        self.ttl = ttl

    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.path, timeout=3)
        con.execute("CREATE TABLE IF NOT EXISTS previews "
                    "(id TEXT PRIMARY KEY, expires INTEGER NOT NULL, html TEXT, css TEXT)")
        return con

    def save(self, data):
        with ZipFile(BytesIO(data)) as archive:
            members = archive.infolist()
            if len(members) != 2 or {f.filename for f in members} != FILES.keys():
                return None
            if any(not 0 < f.file_size <= MAX_PAGE for f in members):
                return None
            html, css = (archive.read(name).decode("utf-8") for name in FILES)
        if contains_sensitive_secret(html) or SECRET.search(html) or SECRET.search(css):
            return None
        page = BeautifulSoup(html, "html.parser")
        for element in page.find_all(["script", "iframe", "object", "embed", "base", "form"]):
            element.decompose()
        for element in page.find_all("meta", attrs={"http-equiv": True}):
            element.decompose()
        for element in page.find_all("a", href=True):
            if not element["href"].startswith("#"):
                del element["href"]
        for element in page.find_all("link"):
            if element.get("rel") != ["stylesheet"] or element.get("href") != "style.css":
                element.decompose()
        html = str(page)
        now = int(time.time())
        token = secrets.token_urlsafe(24)
        with closing(self._connect()) as con, con:
            con.execute("DELETE FROM previews WHERE expires <= ?", (now,))
            con.execute("INSERT INTO previews VALUES (?,?,?,?)", (token, now + self.ttl, html, css))
            con.execute("DELETE FROM previews WHERE rowid IN (SELECT rowid FROM previews "
                        "ORDER BY rowid DESC LIMIT -1 OFFSET 60)")
        return token

    def read(self, token, asset):
        if not TOKEN.fullmatch(token) or asset not in FILES:
            return None
        with closing(self._connect()) as con:
            row = con.execute("SELECT html, css FROM previews WHERE id = ? AND expires > ?",
                              (token, int(time.time()))).fetchone()
        return row[0 if asset == "index.html" else 1] if row else None


def create_app(store):
    app = web.Application(client_max_size=1024)
    async def health(_request):
        return web.Response(text="NOVA preview ready", headers=HEADERS)

    async def page(request):
        token, asset = request.match_info["token"], request.match_info["asset"]
        content = await asyncio.to_thread(store.read, token, asset)
        if content is None:
            raise web.HTTPNotFound(headers=HEADERS)
        return web.Response(text=content, content_type=FILES[asset], headers=HEADERS)

    app.router.add_get("/healthz", health)
    app.router.add_get("/p/{token}/{asset}", page)
    return app


class SitePreview:
    def __init__(self, origin):
        p = urlsplit(origin)
        self.origin = origin.rstrip("/") if (
            p.scheme == "https" and re.fullmatch(r"[a-z0-9.-]+\.bothost\.(?:tech|ru)", p.netloc)
            and p.path in {"", "/"} and not p.query and not p.fragment
        ) else ""
        self.runner = None
        self.store = PreviewStore(DATA_DIR / "site-previews.sqlite3")

    async def start(self):
        if not self.origin:
            return
        try:
            port = int(os.getenv("PORT", "3000"))
            if not 1024 <= port <= 65535:
                raise ValueError("invalid preview port")
            self.runner = web.AppRunner(create_app(self.store), access_log=None)
            await self.runner.setup()
            await web.TCPSite(self.runner, "0.0.0.0", port).start()
        except (OSError, ValueError, RuntimeError) as error:
            LOG.warning("NOVA preview unavailable: %s", type(error).__name__)
            await self.close()

    async def close(self):
        if self.runner:
            runner, self.runner = self.runner, None
            await runner.cleanup()

    async def url_for(self, data):
        if not self.runner:
            return None
        try:
            token = await asyncio.to_thread(self.store.save, data)
        except (BadZipFile, OSError, sqlite3.Error, UnicodeError, ValueError) as error:
            LOG.warning("NOVA preview unavailable: %s", type(error).__name__)
            return None
        return f"{self.origin}/p/{token}/index.html" if token else None
