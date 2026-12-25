"""Offline, fixture-driven tests; no generated code is executed."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import httpx

from core.web_builder import builder, delivery
from core.web_builder.design_intelligence import NovaDesignIntelligence


COFFEE = "Мне нужен сайт кофейни. Белый фон #FAF7EE, бордовый текст #71343B. Только меню и адрес. Без карточек, отзывов и hero."
PORTFOLIO = "Создай сайт портфолио. Чёрный #080808, оранжевый #FF6811. Два раздела: работы, контакты. Асимметрия. Без карточек."
CSS = """body{margin:0;color:#333; --coffee:#FAF7EE; --coffee-ink:#71343B; --portfolio:#080808; --portfolio-accent:#FF6811}
@media (max-width:480px){body{padding:10px}}
@media (prefers-reduced-motion:reduce){*{animation:none}}
/* NOVA_END */"""
JS = "// Статическая страница\n// NOVA_END"


def html(section="menu", tail="addresses", long=False):
    paragraph = ("Описание проекта " * 480) if long else ""
    return (
        '<!doctype html><html lang="ru"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width">'
        '<meta name="description" content="Демо"><title>Проект</title>'
        '<link rel="stylesheet" href="style.css"><script defer src="script.js"></script></head>'
        f'<body><header>Сайт</header><main><section id="{section}"><h1>{section}</h1>'
        f'<p>{paragraph}</p></section><section id="{tail}" class="tail-marker">Последняя секция'
        '</section></main><footer>Демо</footer></body></html>'
    )


def mock_response(code, finish_reason="stop", status=200):
    return httpx.Response(status, request=httpx.Request("POST", "https://example.test"),
                          json={"choices": [{"finish_reason": finish_reason,
                                             "message": {"content": code}}]})


class BuilderTest(unittest.TestCase):
    def generate(self, prompt, outputs):
        calls = []
        def responder(url, **kwargs):
            calls.append(kwargs)
            return outputs[len(calls)-1]
        with patch.object(builder, "ZVENO_KEY_MISSING", False), patch.object(delivery, "ZVENO_KEY_MISSING", False), patch.object(builder.httpx, "post", side_effect=responder):
            archive, caption = delivery.build_attachment(prompt)
        return archive, caption, calls

    def test_art_direction_not_category_profile(self):
        engine = NovaDesignIntelligence()
        self.assertEqual(engine.create_brief("Кофейня", COFFEE), engine.create_brief("Универсальный сайт", COFFEE))
        for prompt in [COFFEE, PORTFOLIO]:
            brief = engine.create_brief("Лендинг", prompt)
            self.assertIn(prompt, brief)
            self.assertNotIn("#7357F6", brief)
        self.assertNotIn("PROFILES", vars(NovaDesignIntelligence))

    def test_explicit_and_natural_request_routing(self):
        for prompt in (COFFEE, PORTFOLIO, "/site Кинотеатр", "хочу сделать сайт для школы", "давай сделаем сайт"):
            self.assertIsNotNone(delivery.site_request(prompt))
        for prompt in ("Как сделать сайт?", "объясни сайты", "найди клиентов для сайтов"):
            self.assertIsNone(delivery.site_request(prompt))

    def test_disagreeing_prompts_are_forwarded_verbatim_to_each_stage(self):
        coffee_html = html("menu", "address").replace("<header>", '<header class="coffee">')
        portfolio_html = html("works", "contact").replace("<header>", '<header class="portfolio">')
        for prompt, source in ((COFFEE, coffee_html), (PORTFOLIO, portfolio_html)):
            archive, caption, calls = self.generate(prompt, [mock_response(source), mock_response(CSS), mock_response(JS)])
            self.assertEqual(3, len(calls))
            self.assertIn("не проверены", caption)
            for call in calls:
                self.assertIn(prompt, call["json"]["messages"][1]["content"])
                self.assertLessEqual(call["timeout"].read, 90)
                self.assertFalse(call["follow_redirects"])
            with ZipFile(BytesIO(archive)) as z:
                self.assertEqual({"index.html", "style.css", "script.js"}, set(z.namelist()))
                self.assertIn("Content-Security-Policy", z.read("index.html").decode())
                self.assertIn("connect-src", z.read("index.html").decode())

    def test_full_html_passed_to_css_and_js(self):
        source = html(long=True)
        self.assertGreater(source.index("tail-marker"), 4000)
        _, _, calls = self.generate(COFFEE, [mock_response(source), mock_response(CSS), mock_response(JS)])
        for call in calls[1:]:
            text = call["json"]["messages"][1]["content"]
            self.assertIn("tail-marker", text)
            self.assertIn("</html>", text)

    def test_no_model_no_zip_no_calls(self):
        with patch.object(delivery, "ZVENO_KEY_MISSING", True), patch.object(builder.httpx, "post") as post:
            with self.assertRaises(RuntimeError):
                delivery.build_attachment(COFFEE)
            post.assert_not_called()

    def test_rate_limit_no_zip(self):
        with self.assertRaisesRegex(RuntimeError, "Лимит"):
            self.generate(COFFEE, [mock_response("", status=429)])

    def test_truncation_even_if_html_ends(self):
        with self.assertRaisesRegex(RuntimeError, "не завершила"):
            self.generate(COFFEE, [mock_response(html(), "length")])

    def test_malformed_html_no_zip(self):
        with self.assertRaisesRegex(RuntimeError, "неполный HTML"):
            self.generate(COFFEE, [mock_response("<html><body>oops")])
        with self.assertRaisesRegex(RuntimeError, "повторяющиеся"):
            self.generate(COFFEE, [mock_response(html("same", "same"))])
        with self.assertRaisesRegex(RuntimeError, "отсутствующий раздел"):
            self.generate(COFFEE, [mock_response(html().replace("<header>", '<header><a href="#missing">link</a>'))])

    def test_oversize_document_not_truncated(self):
        huge = html().replace("Последняя секция", "а" * (builder.MAX_HTML + 10))
        with self.assertRaisesRegex(RuntimeError, "превышает"):
            self.generate(COFFEE, [mock_response(huge)])

    def test_no_remote_resources_or_real_forms(self):
        for content in ('<img src="https://example.test/image.jpg">', '<script src="https://example.test/js"></script>',
                        '<form action="https://example.test"><button>Войти</button></form>'):
            modified = html().replace("<header>", "<header>" + content)
            with self.subTest(content=content), self.assertRaises(RuntimeError):
                self.generate(COFFEE, [mock_response(modified)])
        with self.assertRaisesRegex(RuntimeError, "внешних ресурсов"):
            self.generate(COFFEE, [mock_response(html()), mock_response('body{background:url(https://example.test)} /* NOVA_END */')])
        with self.assertRaisesRegex(RuntimeError, "сетевой вызов"):
            self.generate(COFFEE, [mock_response(html()), mock_response(CSS), mock_response('fetch("https://example.test");\n// NOVA_END')])

    def test_invalid_css_and_js_do_not_deliver_zip(self):
        with self.assertRaisesRegex(RuntimeError, "CSS"):
            self.generate(COFFEE, [mock_response(html()), mock_response("body {")])
        with self.assertRaisesRegex(RuntimeError, "JavaScript"):
            self.generate(COFFEE, [mock_response(html()), mock_response(CSS), mock_response("document.addEventListener(")])

    def test_missing_files_do_not_deliver_zip(self):
        with TemporaryDirectory() as directory:
            p = Path(directory)
            (p / "index.html").write_text(html())
            with patch.object(delivery, "ZVENO_KEY_MISSING", False), patch.object(delivery.NovaWebBuilder, "create_site", return_value=p):
                with self.assertRaisesRegex(RuntimeError, "три файла"):
                    delivery.build_attachment(COFFEE)


if __name__ == "__main__":
    unittest.main()
