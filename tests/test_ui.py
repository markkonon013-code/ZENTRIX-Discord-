import unittest

from vk_bot.ui import card, error, main_keyboard, menu_command, response, section, success, warning


class MessageFormattingTests(unittest.TestCase):
    def test_main_keyboard_is_persistent_and_within_vk_row_limit(self):
        keyboard = main_keyboard()
        self.assertFalse(keyboard["one_time"])
        self.assertEqual(len(keyboard["buttons"]), 10)
        self.assertTrue(all(1 <= len(row) <= 5 for row in keyboard["buttons"]))
        self.assertEqual(keyboard["buttons"][0][0]["action"]["label"], "👤 Профиль")

    def test_menu_button_labels_resolve_to_commands(self):
        self.assertEqual(menu_command("🛒 Купить вышку"), ("oil", ["buy"]))
        self.assertEqual(menu_command("🧰 Работа"), ("work", []))
        self.assertEqual(menu_command("🚗 Гараж"), ("garage", []))
        self.assertEqual(menu_command("🚘 Автосалон"), ("cars", []))
        self.assertEqual(menu_command("🚙 Купить GT"), ("car", ["buy", "sport"]))
        self.assertEqual(menu_command("🏢 Бизнес"), ("business", []))
        self.assertEqual(menu_command("🛍 Купить кофейню"), ("business", ["buy", "cafe"]))
        self.assertEqual(menu_command("🏪 Купить маркет"), ("business", ["buy", "store"]))
        self.assertEqual(menu_command("🏭 Купить завод"), ("business", ["buy", "factory"]))
        self.assertEqual(menu_command("📊 Мои предприятия"), ("business", []))
        self.assertEqual(menu_command("🛡 Модерация"), ("help", ["2"]))
        self.assertEqual(menu_command("🎮 Игровой мир"), ("game", []))
        self.assertIsNone(menu_command("Несуществующая кнопка"))

    def test_card_has_brand_title_and_body(self):
        message = card("Проверка", "Сервис отвечает.")
        self.assertIn("ZENTRIX", message)
        self.assertIn("Проверка", message)
        self.assertIn("Сервис отвечает.", message)
        self.assertTrue(message.startswith("◈ ZENTRIX ·"))

    def test_status_helpers_use_approved_visual_vocabulary(self):
        self.assertIn("✦ ZENTRIX", success("Готово", "Изменения сохранены."))
        self.assertIn("▴ ZENTRIX", warning("Внимание", "Проверьте настройки."))
        self.assertIn("✕ ZENTRIX", error("Ошибка", "Недостаточно прав."))

    def test_section_handles_empty_data(self):
        self.assertIn("Нет данных", section("Список", []))

    def test_response_wraps_legacy_command_text(self):
        message = response("Участник ID 123 заблокирован.")
        self.assertIn("◈ ZENTRIX · Ответ ZENTRIX", message)
        self.assertIn("Участник ID 123 заблокирован.", message)

    def test_response_classifies_errors_and_success(self):
        denied = response("⛔ Недостаточно прав.")
        done = response("✅ Настройки сохранены.")
        self.assertIn("✕ ZENTRIX · Проверка доступа или данных", denied)
        self.assertIn("✦ ZENTRIX · Операция обработана", done)

    def test_response_does_not_double_wrap_approved_copy(self):
        original = "✦ Предупреждение выдано\n▸ Пользователь: [USERNAME]"
        self.assertEqual(response(original), original)

    def test_response_wraps_bullet_only_text(self):
        message = response("▸ Операция завершена.")
        self.assertTrue(message.startswith("◈ ZENTRIX · Ответ ZENTRIX"))

    def test_response_does_not_double_wrap_legacy_cards(self):
        original = card("Проверка", "Готово.")
        self.assertEqual(response(original), original)


if __name__ == "__main__":
    unittest.main()
