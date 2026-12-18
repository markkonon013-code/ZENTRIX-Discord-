import unittest

from vk_bot.longpoll import VKLongPollBot
from vk_bot.longpoll import _normalize_giveaway_comment




class GiveawayCommentNormalizationTests(unittest.TestCase):
    def test_keyword_is_case_insensitive_and_trims_punctuation(self):
        self.assertEqual(_normalize_giveaway_comment("  УЧАСТВУЮ!!!  "), "участвую")

    def test_keyword_with_plain_text_is_preserved(self):
        self.assertEqual(_normalize_giveaway_comment("Участвую"), "участвую")

    def test_empty_comment_is_safe(self):
        self.assertEqual(_normalize_giveaway_comment(None), "")

    def test_keyword_trims_tabs_newlines_and_mixed_punctuation(self):
        self.assertEqual(_normalize_giveaway_comment("\tУчаствую!?\n"), "участвую")

    def test_keyword_does_not_match_extra_words(self):
        self.assertEqual(_normalize_giveaway_comment("Участвую сегодня"), "участвую сегодня")


class VKCommandTests(unittest.TestCase):
    def test_start_command(self):
        self.assertIn("ZENTRIX", VKLongPollBot._build_reply("начать"))
        self.assertIn("ZENTRIX", VKLongPollBot._build_reply("/start"))

    def test_help_command(self):
        reply = VKLongPollBot._build_reply("помощь")
        self.assertIn("Справка", reply)
        self.assertIn("/ping", reply)
        self.assertIn("/stats", reply)

    def test_ping_command(self):
        reply = VKLongPollBot._build_reply("ping")
        self.assertIn("ZENTRIX", reply)
        self.assertIn("Сервис доступен", reply)

    def test_unknown_message_is_ignored(self):
        self.assertIsNone(VKLongPollBot._build_reply("Привет, расскажи новости"))

    def test_command_is_case_insensitive(self):
        self.assertIn("Сервис доступен", VKLongPollBot._build_reply("PING"))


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

    def test_registration_creates_fixed_starting_economy_balance(self):
        from vk_bot.economy import EconomyManager

        self.assertTrue(self.store.register_user(123460, now=1000))
        economy = EconomyManager(self.store)
        self.assertEqual(economy.balance(123460), 1_500_000)

    def test_concurrent_registration_creates_exactly_one_record(self):
        from concurrent.futures import ThreadPoolExecutor

        user_id = 123457
        with ThreadPoolExecutor(max_workers=12) as executor:
            outcomes = list(executor.map(
                lambda index: self.store.register_user(user_id, source=f"worker_{index}", now=1000 + index),
                range(12),
            ))

        self.assertEqual(sum(outcomes), 1)
        self.assertTrue(self.store.is_registered(user_id))
        with self.store._connect() as db:
            rows = db.execute(
                "SELECT COUNT(*) AS total FROM user_registrations WHERE vk_id=?",
                (user_id,),
            ).fetchone()
        self.assertEqual(rows["total"], 1)

    def test_concurrent_prompt_claim_allows_only_one_sender(self):
        from concurrent.futures import ThreadPoolExecutor

        peer_id, user_id = 2_000_000_099, 123458
        with ThreadPoolExecutor(max_workers=12) as executor:
            outcomes = list(executor.map(
                lambda _: self.store.claim_registration_prompt(peer_id, user_id, now=5000),
                range(12),
            ))

        self.assertEqual(sum(outcomes), 1)
        with self.store._connect() as db:
            rows = db.execute(
                "SELECT COUNT(*) AS total FROM registration_prompts WHERE peer_id=? AND user_id=?",
                (peer_id, user_id),
            ).fetchone()
        self.assertEqual(rows["total"], 1)

    def test_failed_old_prompt_release_does_not_delete_newer_claim(self):
        peer_id, user_id = 2_000_000_098, 123459
        self.assertTrue(self.store.claim_registration_prompt(peer_id, user_id, now=1000))
        self.assertTrue(self.store.claim_registration_prompt(peer_id, user_id, now=87400))

        self.assertFalse(self.store.release_registration_prompt(peer_id, user_id, claimed_at=1000))
        with self.store._connect() as db:
            row = db.execute(
                "SELECT last_prompt_at FROM registration_prompts WHERE peer_id=? AND user_id=?",
                (peer_id, user_id),
            ).fetchone()
        self.assertEqual(row["last_prompt_at"], 87400)

    def test_registration_prompt_is_rate_limited_per_conversation(self):
        self.assertTrue(self.store.claim_registration_prompt(2000000001, 123456, now=1000))
        self.assertFalse(self.store.claim_registration_prompt(2000000001, 123456, now=1001))
        self.assertTrue(self.store.claim_registration_prompt(2000000001, 123456, now=1000 + 86400))
        self.assertTrue(self.store.claim_registration_prompt(2000000002, 123456, now=1001))
        self.assertTrue(self.store.release_registration_prompt(2000000001, 123456))
        self.assertTrue(self.store.claim_registration_prompt(2000000001, 123456, now=1002))

    def test_existing_chat_members_and_role_holders_keep_access(self):
        from vk_bot.features import VKCommunityFeatures
        from vk_bot.system_roles import SystemRoleManager

        # The global role manager owns this table; create it before seeding legacy data.
        SystemRoleManager(self.store.path)
        with self.store._connect() as db:
            db.execute(
                "INSERT INTO user_stats(peer_id,user_id,message_count,first_seen,last_seen) "
                "VALUES(2000000001,111,3,900,950)"
            )
            db.execute(
                "INSERT INTO chat_roles(peer_id,user_id,role_key,granted_by,granted_at) "
                "VALUES(2000000001,222,'moderator',999,910)"
            )
            db.execute(
                "INSERT INTO chat_members(peer_id,vk_id,role_priority) "
                "VALUES(2000000001,333,20)"
            )
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) "
                "VALUES(444,'support_agent',999,920)"
            )

        VKCommunityFeatures(self.store)

        for user_id in (111, 222, 333, 444):
            with self.subTest(user_id=user_id):
                self.assertTrue(self.store.is_registered(user_id))

    def test_known_user_migration_is_serialized_across_store_instances(self):
        from concurrent.futures import ThreadPoolExecutor
        from pathlib import Path
        from vk_bot.features import CommunityStore
        from vk_bot.system_roles import SystemRoleManager

        database_path = str(self.store.path)
        SystemRoleManager(database_path)
        with self.store._connect() as db:
            db.execute(
                "INSERT INTO user_stats(peer_id,user_id,message_count,first_seen,last_seen) "
                "VALUES(2000000001,556,1,900,900)"
            )
            db.execute("DELETE FROM registration_migrations WHERE version=2")

        def run_migration(_):
            return CommunityStore(database_path).migrate_known_users()

        with ThreadPoolExecutor(max_workers=8) as executor:
            migrated_counts = list(executor.map(run_migration, range(8)))

        self.assertEqual(sum(migrated_counts), 1)
        self.assertTrue(self.store.is_registered(556))
        with self.store._connect() as db:
            markers = db.execute(
                "SELECT COUNT(*) AS total FROM registration_migrations WHERE version=2"
            ).fetchone()
        self.assertEqual(markers["total"], 1)

    def test_known_user_migration_runs_only_once(self):
        self.store.migrate_known_users()
        with self.store._connect() as db:
            db.execute(
                "INSERT INTO user_stats(peer_id,user_id,message_count,first_seen,last_seen) "
                "VALUES(2000000001,555,1,900,900)"
            )
        self.store.migrate_known_users()
        self.assertFalse(self.store.is_registered(555))

    def test_legacy_user_migration_recovers_malformed_created_at(self):
        with self.store._connect() as db:
            db.execute("INSERT INTO users(vk_id) VALUES(123457)")
            db.execute("UPDATE users SET created_at='invalid-timestamp' WHERE vk_id=123457")
            db.execute("DELETE FROM registration_migrations WHERE version=1")

        self.store._initialize()

        self.assertTrue(self.store.is_registered(123457))
        with self.store._connect() as db:
            row = db.execute(
                "SELECT registered_at, source FROM user_registrations WHERE vk_id=123457"
            ).fetchone()
        self.assertGreater(float(row["registered_at"]), 0)
        self.assertEqual(row["source"], "legacy")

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

    def test_known_user_migration_skips_invalid_ids_and_recovers_invalid_timestamps(self):
        from vk_bot.system_roles import SystemRoleManager

        SystemRoleManager(self.store.path)
        with self.store._connect() as db:
            db.execute(
                "INSERT INTO user_stats(peer_id,user_id,message_count,first_seen,last_seen) "
                "VALUES(2000000001,777,1,'not-a-timestamp',900)"
            )
            db.execute(
                "INSERT INTO user_stats(peer_id,user_id,message_count,first_seen,last_seen) "
                "VALUES(2000000001,0,1,900,900)"
            )
            db.execute(
                "INSERT INTO user_stats(peer_id,user_id,message_count,first_seen,last_seen) "
                "VALUES(2000000001,778,1,'NaN',900)"
            )

        migrated = self.store.migrate_known_users()

        self.assertEqual(migrated, 2)
        self.assertTrue(self.store.is_registered(777))
        self.assertTrue(self.store.is_registered(778))
        self.assertFalse(self.store.is_registered(0))
        with self.store._connect() as db:
            rows = db.execute(
                "SELECT vk_id, registered_at FROM user_registrations WHERE vk_id IN (777, 778)"
            ).fetchall()
        self.assertEqual({int(row["vk_id"]) for row in rows}, {777, 778})
        self.assertTrue(all(float(row["registered_at"]) > 0 for row in rows))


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
