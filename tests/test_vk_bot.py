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


class RegistrationStoreTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from vk_bot.features import CommunityStore

        self._temporary = tempfile.TemporaryDirectory()
        self.store = CommunityStore(str(Path(self._temporary.name) / "zentrix.sqlite3"))

    def tearDown(self):
        self._temporary.cleanup()

    def test_new_user_is_not_registered_until_explicit_start(self):
        self.assertFalse(self.store.is_registered(123456))
        self.assertTrue(self.store.register_user(123456, source="dm_start", now=1000))
        self.assertTrue(self.store.is_registered(123456))

    def test_registration_is_idempotent(self):
        self.assertTrue(self.store.register_user(123456, now=1000))
        self.assertFalse(self.store.register_user(123456, now=2000))

    def test_registration_prompt_is_rate_limited_per_conversation(self):
        self.assertTrue(self.store.claim_registration_prompt(2000000001, 123456, now=1000))
        self.assertFalse(self.store.claim_registration_prompt(2000000001, 123456, now=1001))
        self.assertTrue(self.store.claim_registration_prompt(2000000001, 123456, now=1000 + 86400))
        self.assertTrue(self.store.claim_registration_prompt(2000000002, 123456, now=1001))

    def test_legacy_users_are_migrated_only_once(self):
        with self.store._connect() as db:
            db.execute("INSERT INTO users(vk_id) VALUES(123456)")
            db.execute("DELETE FROM registration_migrations WHERE version=1")
        self.store._initialize()
        self.assertTrue(self.store.is_registered(123456))
        with self.store._connect() as db:
            db.execute("INSERT INTO users(vk_id) VALUES(654321)")
        self.store._initialize()
        self.assertFalse(self.store.is_registered(654321))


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
