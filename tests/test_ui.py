import unittest

from vk_bot.ui import card, error, main_keyboard, menu_command, response, section, success, warning


class MessageFormattingTests(unittest.TestCase):
    def test_main_keyboard_is_persistent_and_within_vk_row_limit(self):
        keyboard = main_keyboard()
        self.assertFalse(keyboard["one_time"])
        self.assertEqual(len(keyboard["buttons"]), 2)
        labels = [button["action"]["label"] for row in keyboard["buttons"] for button in row]
        self.assertEqual(labels, ["📋 Команды", "🛡 Модерация", "📊 Статистика", "👤 Профиль"])

    def test_navigation_button_labels_resolve_to_commands(self):
        self.assertEqual(menu_command("📋 Команды"), ("help", []))
        self.assertEqual(menu_command("🛡 Модерация"), ("help", ["2"]))
        self.assertEqual(menu_command("📊 Статистика"), ("stats", []))
        self.assertEqual(menu_command("👤 Профиль"), ("profile", []))
        self.assertIsNone(menu_command("🛢 Нефтевышки"))
        self.assertIsNone(menu_command("💰 Баланс"))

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
        self.assertIn("◈ ZENTRIX · Модерация", message)
        self.assertIn("Участник ID 123 заблокирован.", message)

    def test_response_classifies_errors_and_success(self):
        denied = response("⛔ Недостаточно прав.")
        done = response("✅ Настройки сохранены.")
        self.assertIn("✕ ZENTRIX · Управление доступом", denied)
        self.assertIn("✦ ZENTRIX · Настройки беседы", done)

    def test_response_uses_domain_specific_titles_for_legacy_messages(self):
        ticket = response("✉️ Сообщение добавлено в тикет #12 и передано поддержке ZENTRIX.")
        moderation = response("⚠️ Участнику ID 42 выдано предупреждение №7.")
        department = response("✦ Смена завершена.\\nПодразделение: support")
        self.assertTrue(ticket.startswith("✦ ZENTRIX · Поддержка"))
        self.assertTrue(moderation.startswith("▴ ZENTRIX · Модерация"))
        self.assertTrue(department.startswith("✦ ZENTRIX · Команда ZENTRIX"))

    def test_response_does_not_double_wrap_approved_copy(self):
        original = "✦ Предупреждение выдано\n▸ Пользователь: [USERNAME]"
        self.assertEqual(response(original), original)

    def test_response_wraps_bullet_only_text(self):
        message = response("▸ Операция завершена.")
        self.assertTrue(message.startswith("◈ ZENTRIX · Информация"))

    def test_response_does_not_double_wrap_legacy_cards(self):
        original = card("Проверка", "Готово.")
        self.assertEqual(response(original), original)


if __name__ == "__main__":
    unittest.main()
