import unittest

from vk_bot.ui import card, error, section, success, warning


class MessageFormattingTests(unittest.TestCase):
    def test_card_has_brand_title_and_body(self):
        message = card("Проверка", "Сервис отвечает.")
        self.assertIn("ZENTRIX", message)
        self.assertIn("Проверка", message)
        self.assertIn("Сервис отвечает.", message)

    def test_status_helpers_use_consistent_layout(self):
        self.assertIn("✓ ZENTRIX", success("Готово", "Изменения сохранены."))
        self.assertIn("⚠ ZENTRIX", warning("Внимание", "Проверьте настройки."))
        self.assertIn("⛔ ZENTRIX", error("Ошибка", "Недостаточно прав."))

    def test_section_handles_empty_data(self):
        self.assertIn("Нет данных", section("Список", []))


if __name__ == "__main__":
    unittest.main()
