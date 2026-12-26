"""Contract checks use synthetic source only. No real inference or browser execution."""
from io import BytesIO
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import httpx
from core.web_builder import builder, delivery
from core.web_builder.design_intelligence import extract_contract
from test_prompt_first_builder import html, mock_response, JS


def sample_css(palette):
    return (
        "body{margin:0;background:" + palette[0] + "; color:" + palette[1] + "}"
        "@media(max-width:480px){body{padding:1rem}}"
        "@media(prefers-reduced-motion:reduce){*{animation:none}}"
        "/* NOVA_END */"
    )


class ContractQuality(TestCase):
    def generate(self, prompt, source, css, js=JS):
        responses = [mock_response(source), mock_response(css), mock_response(js)]
        with patch.object(builder, "ZVENO_KEY_MISSING", False), patch.object(delivery, "ZVENO_KEY_MISSING", False), patch.object(builder.httpx, "post", side_effect=responses):
            return delivery.build_attachment(prompt)

    def test_extracts_explicit_language_and_colors_but_not_category(self):
        contract = extract_contract("Сайт на английском. Белый фон #fff, акцентный цвет #FF6811; без цвета #333.")
        self.assertEqual(contract.lang, "en")
        self.assertEqual(set(contract.colors), {"#ffffff", "#ff6811"})
        self.assertEqual(extract_contract("Нужен сайт кофейни. Английский стиль.").lang, "")
        self.assertEqual(extract_contract("Сайт на английском и русском.").lang, "")
        self.assertEqual(extract_contract("Сайт. Язык: русский.\n\nПравка к описанию: язык: английский.").lang, "en")
        self.assertEqual(extract_contract("Фон #fff.\n\nПравка к описанию: вместо #fff цвет #000.").colors, ())

    def test_unrelated_revisions_preserve_confirmed_constraints(self):
        base = "Сайт на английском. Фон #fff, акцентный цвет #FF6811."
        contract = extract_contract(base + "\n\nПравка к описанию: добавь калькулятор, телефон и поменяй текст кнопки.")
        self.assertEqual(contract.lang, "en")
        self.assertEqual(set(contract.colors), {"#ffffff", "#ff6811"})
        color_only = extract_contract(base + "\n\nПравка к описанию: цвет #123456.")
        self.assertEqual(color_only.lang, "en")
        self.assertEqual(color_only.colors, ("#123456",))
        language_only = extract_contract(base + "\n\nПравка к описанию: язык: русский.")
        self.assertEqual(language_only.lang, "ru")
        self.assertEqual(language_only.colors, contract.colors)
        ambiguous = extract_contract(base + "\n\nПравка к описанию: сделай на двух языках, русский и английский.")
        self.assertEqual(ambiguous.lang, "")
        self.assertEqual(ambiguous.colors, contract.colors)
        replaced = extract_contract(base + "\n\nПравка к описанию: фон теперь чёрный.")
        self.assertEqual(replaced.lang, "en")
        self.assertEqual(replaced.colors, ())

    def test_requested_colors_visible_as_styling_not_selector_or_comment(self):
        self.generate("Фон #fff, текст #111111.", html(), sample_css(("rgb(255,255,255)", "#111")))
        css = "body{color:#111; background:red} #fff{display:block} /* #fff */ /* NOVA_END */"
        with self.assertRaisesRegex(RuntimeError, "HEX"):
            self.generate("Фон #fff, текст #111111.", html(), css)

    def test_explicit_language_mismatch_rejected(self):
        css = sample_css(("#fff","#111"))
        with self.assertRaisesRegex(RuntimeError, "язык"):
            self.generate("Сайт на английском.", html(), css)
        source = html().replace('lang="ru"', 'lang="en-GB"')
        self.generate("Сайт на английском.", source, css)

    def test_malformed_accessibility_and_resource_checks(self):
        css = sample_css(("#fff","#111"))
        for content in (
            '<button></button>',
            '<input type="text" placeholder="Имя">',
            '<input type="password" aria-label="Secret">',
            '<img src="data:image/png;base64,AAAA">',
            '<div style="background:url(https://example.test/x)">A</div>',
        ):
            with self.subTest(content=content), self.assertRaises(RuntimeError):
                self.generate("Простой сайт.", html().replace("<header>", "<header>"+content), css)
        with self.assertRaisesRegex(RuntimeError, "масштабирование"):
            self.generate("Простой сайт.", html().replace("width=device-width", "width=device-width,user-scalable=no"), css)
        self.generate("Простой сайт.", html().replace("<header>", '<header><label>Имя <input type="text"></label><button aria-label="Показать"></button>'), css)

    def test_export_three_files_and_safe_external_link(self):
        src = html().replace("<header>", '<header><a href="https://example.test/" target="_blank">Демо</a>')
        output, caption = self.generate("Сайт. Ссылка https://example.test/", src, sample_css(("#fff","#111")))
        self.assertIn("не проверены", caption)
        with ZipFile(BytesIO(output)) as z:
            self.assertEqual(set(z.namelist()), {"index.html","style.css","script.js"})
            doc = z.read("index.html").decode()
            self.assertIn('rel="noopener noreferrer"',doc)
            self.assertIn("connect-src",doc)
            self.assertIn("form-action",doc)

    def test_provider_402_no_zip(self):
        with patch.object(builder,"ZVENO_KEY_MISSING",False), patch.object(delivery,"ZVENO_KEY_MISSING",False), patch.object(builder.httpx,"post",return_value=mock_response("",status=402)):
            with self.assertRaisesRegex(RuntimeError, "402"):
                delivery.build_attachment("Сайт по описанию.")


class TelegramZipIntegration(__import__("unittest").IsolatedAsyncioTestCase):
    async def test_real_builder_after_confirmation(self):
        import importlib
        import os
        from test_site_brief_ui import UID, message, cb, action
        with patch.dict(os.environ, {"BOT_TOKEN":"123456:offline-test-only",
                                     "NOVA_ALLOWED_USER_IDS": str(UID)}):
            bot = importlib.import_module("bot")
        responses = [
            mock_response(html()),
            mock_response(sample_css(("#fff","#111"))),
            mock_response(JS),
        ]
        request = message("Создай сайт музея. Фон #fff, текст #111.")
        with patch.object(bot, "ALLOWED_USER_IDS", frozenset((UID,))), \
             patch.object(bot, "PENDING_SITE_GENERATIONS", {}), \
             patch.object(bot, "SITE_REVISE_USERS", {}), \
             patch.object(bot, "SITE_GENERATION_TASKS", {}), \
             patch.object(bot, "PENDING_MAP_SEARCH", set()), \
             patch.object(bot, "consume_model_request", return_value=True), \
             patch.object(builder, "ZVENO_KEY_MISSING", False), \
             patch.object(delivery, "ZVENO_KEY_MISSING", False), \
             patch.object(builder.httpx, "post", side_effect=responses) as model:
            await bot.handle_message(request)
            model.assert_not_called()
            await bot.menu_handler(cb(request, action(request, "yes")))
            self.assertEqual(model.call_count, 3)
            request.answer_document.assert_awaited_once()
            attachment = request.answer_document.await_args.args[0]
            self.assertEqual(attachment.filename, "nova-site.zip")
            with ZipFile(BytesIO(attachment.data)) as z:
                self.assertEqual({"index.html","style.css","script.js"},set(z.namelist()))
                self.assertIn(b"#fff", z.read("style.css"))
            caption = request.answer_document.await_args.kwargs["caption"]
            self.assertIn("не проверены", caption)
