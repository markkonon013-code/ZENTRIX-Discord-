import unittest

from vk_bot.longpoll import VKLongPollBot


class VKCommandTests(unittest.TestCase):
    def test_start_command(self):
        self.assertIn("ZENTRIX", VKLongPollBot._build_reply("начать"))
        self.assertIn("ZENTRIX", VKLongPollBot._build_reply("/start"))

    def test_help_command(self):
        reply = VKLongPollBot._build_reply("помощь")
        self.assertIn("ping", reply)
        self.assertIn("помощь", reply)

    def test_ping_command(self):
        self.assertEqual(VKLongPollBot._build_reply("ping"), "ZENTRIX VK работает.")

    def test_unknown_message_is_ignored(self):
        self.assertIsNone(VKLongPollBot._build_reply("Привет, расскажи новости"))

    def test_command_is_case_insensitive(self):
        self.assertEqual(VKLongPollBot._build_reply("PING"), "ZENTRIX VK работает.")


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
