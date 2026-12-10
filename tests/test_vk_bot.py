import unittest

from vk_bot.longpoll import VKLongPollBot, WELCOME_TEXT
from vk_bot.ui import response, success


class VKCommandTests(unittest.TestCase):
    def test_bot_added_welcome_uses_zentrix_brand_format(self):
        self.assertTrue(WELCOME_TEXT.startswith("✦ ZENTRIX ·"))
        self.assertIn("/help", WELCOME_TEXT)
        self.assertIn("/ping", WELCOME_TEXT)

    def test_start_command(self):
        reply = VKLongPollBot._build_reply("/start")
        self.assertTrue(reply.startswith("✦ ZENTRIX ·"))
        self.assertIn("/help", reply)

    def test_help_command_lists_supported_commands(self):
        reply = VKLongPollBot._build_reply("помощь")
        self.assertTrue(reply.startswith("◈ ZENTRIX ·"))
        for command in ("/me", "/stats", "/top", "/rules", "/settings", "/report"):
            self.assertIn(command, reply)

    def test_ping_command_uses_zentrix_brand_format(self):
        reply = VKLongPollBot._build_reply("ping")
        self.assertTrue(reply.startswith("✦ ZENTRIX · Ping"))
        self.assertIn("Сервис доступен.", reply)

    def test_legacy_system_message_is_wrapped_once(self):
        formatted = response("Рассылка завершена.\\nУспешно: 2")
        self.assertTrue(formatted.startswith("◈ ZENTRIX · Ответ ZENTRIX"))
        self.assertIn("Рассылка завершена.", formatted)
        self.assertEqual(response(formatted), formatted)

    def test_branded_system_message_is_not_wrapped_again(self):
        formatted = success("Рассылка завершена", "▸ Успешно: 2")
        self.assertEqual(response(formatted), formatted)

    def test_unknown_message_is_ignored(self):
        self.assertIsNone(VKLongPollBot._build_reply("Привет, расскажи новости"))

    def test_command_is_case_insensitive(self):
        self.assertEqual(
            VKLongPollBot._build_reply("PING"),
            VKLongPollBot._build_reply("ping"),
        )


class SystemBroadcastStoreTests(unittest.TestCase):
    def test_active_chat_peer_ids_returns_only_active_conversations(self):
        import tempfile
        from pathlib import Path
        from vk_bot.features import CommunityStore

        with tempfile.TemporaryDirectory() as directory:
            store = CommunityStore(str(Path(directory) / "zentrix.sqlite3"))
            with store._connect() as db:
                db.execute("INSERT INTO chats(peer_id,is_active) VALUES(2000000001,1)")
                db.execute("INSERT INTO chats(peer_id,is_active) VALUES(2000000002,0)")
                db.execute("INSERT INTO chats(peer_id,is_active) VALUES(123456,1)")
            self.assertEqual(store.active_chat_peer_ids(), [2000000001])


if __name__ == "__main__":
    unittest.main()
