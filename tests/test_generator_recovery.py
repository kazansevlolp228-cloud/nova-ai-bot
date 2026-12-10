import os
import unittest
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from core.web_builder import delivery

PROMPT = 'Создай сайт кофейни «Комета». Стиль: журнальный. Меню: капучино 230 ₽, фильтр 190 ₽. Часы: 09:00–20:00. Адрес: Казань, ул. Баумана, 10.'

class DeliveryTest(unittest.TestCase):
    def test_quota_fallback_is_valid_and_has_only_given_facts(self):
        with patch.object(delivery, "_build_with_model", side_effect=RuntimeError('429')):
            data, label = delivery.build_attachment(PROMPT)
        self.assertIn('без ИИ', label)
        with ZipFile(BytesIO(data)) as z:
            self.assertEqual(set(z.namelist()), {'index.html','style.css'})
            self.assertIsNone(z.testzip())
            html=z.read('index.html').decode()
        for value in ('Комета','капучино 230 ₽','фильтр 190 ₽','09:00–20:00','Казань, ул. Баумана, 10','data-theme="editorial"'):
            self.assertIn(value, html)
        self.assertNotIn('добавьте содержание', html.lower())

    def test_never_pass_generic_placeholder_for_finished_site(self):
        with patch.object(delivery, "_build_with_model", side_effect=RuntimeError('429')):
            with self.assertRaises(RuntimeError):
                delivery.build_attachment('Создай сайт')

    def test_successful_provider_unchanged(self):
        with patch.object(delivery, "_build_with_model", return_value=(b'zip','ok')) as original:
            self.assertEqual(delivery.build_attachment(PROMPT),(b'zip','ok'))
            original.assert_called_once_with(PROMPT)

if __name__ == '__main__':
    unittest.main()
