import unittest
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from bs4 import BeautifulSoup
from core.web_builder import delivery

PORTFOLIO = 'Создай сайт фотографа «Маяк». Галерея на первом экране, без верхнего меню. Добавь 3D-куб слева. Работы: серия Город ночью и серия Портреты. Контакты: @demo_studio.'
CAFE = 'Сделай сайт кофейни «Комета». Сначала меню. Без 3D и анимаций. Меню: кофе 230 ₽, чай 150 ₽. Часы: 09:00–20:00.'
AGENCY = 'Создай сайт студии «3D Lab». Этапы: знакомство, концепция, запуск. Стиль: тёмный.'
JSON = '{"title":"Маяк","tagline":"Фотография","layout":"split","sections":[{"heading":"Контакты","body":"@demo_studio"},{"heading":"Работы","body":"Город ночью"}]}'

def open_page(result):
    data, label = result
    with ZipFile(BytesIO(data)) as z:
        assert z.testzip() is None
        return BeautifulSoup(z.read("index.html"),"html.parser"), z.read("style.css").decode(), label

class PromptLayoutTests(unittest.TestCase):
    def test_explicit_gallery_and_3d_in_both_paths(self):
        for available in (False, True):
            with self.subTest(available=available), patch.object(delivery, "ZVENO_KEY_MISSING", False), patch.object(
                delivery.NovaWebBuilder, "ask_model", side_effect=None if available else RuntimeError("429"), return_value=JSON
            ):
                p, css, label = open_page(delivery.build_attachment(PORTFOLIO))
                self.assertEqual(p.html["data-layout"],"gallery")
                self.assertIsNone(p.header.nav)
                self.assertIn("Город ночью",p.select_one("main .gallery-intro .lead-cards").text)
                self.assertIn("hero-left",p.select_one(".hero")["class"])
                self.assertTrue(p.select_one(".nova-scene3d[aria-hidden=true]"))
                self.assertIn("prefers-reduced-motion",css)
                self.assertFalse(p.find_all("script"))
                self.assertEqual("без ИИ" in label, not available)

    def test_menu_first_and_no_animation(self):
        with patch.object(delivery, "ZVENO_KEY_MISSING", True):
            p, css, _ = open_page(delivery.build_attachment(CAFE))
        self.assertEqual(p.html["data-layout"],"menu")
        self.assertIn("кофе 230 ₽",p.select_one(".menu-intro .menu-board").text)
        self.assertIsNone(p.select_one(".nova-scene3d"))
        self.assertNotIn(".nova-scene3d",css)

    def test_brand_does_not_trigger_effect(self):
        with patch.object(delivery, "ZVENO_KEY_MISSING", True):
            p, _, _ = open_page(delivery.build_attachment(AGENCY))
        self.assertIsNone(p.select_one(".nova-scene3d"))
        self.assertEqual(p.title.text, "3D Lab")
