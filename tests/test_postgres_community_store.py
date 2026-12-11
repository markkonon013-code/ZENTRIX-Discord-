import os
import unittest
import uuid
from unittest.mock import patch

from vk_bot.features import CommunityStore


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "PostgreSQL CI service is not configured")
class PostgreSQLCommunityStoreTests(unittest.TestCase):
    def setUp(self):
        self.peer_id = 2_000_000_000 + (uuid.uuid4().int % 900_000_000)
        self.user_id = 1_000_000_000 + (uuid.uuid4().int % 900_000_000)
        self.moderator_id = self.user_id + 1
        self.environment = patch.dict(
            os.environ,
            {"DATABASE_URL": os.environ["TEST_DATABASE_URL"]},
        )
        self.environment.start()
        self.store = CommunityStore()

    def tearDown(self):
        with self.store._connect() as db:
            for table in (
                "warnings", "tickets", "appeals", "audit_logs", "staff_activity",
                "ticket_messages", "ticket_ratings", "chat_settings", "user_stats",
                "activity_buckets", "chats", "chat_members", "chat_roles",
                "custom_chat_roles", "chat_command_prefixes", "custom_commands",
                "registration_prompts",
            ):
                db.execute(f"DELETE FROM {table} WHERE peer_id=?", (self.peer_id,))
            db.execute(
                "DELETE FROM user_registrations WHERE vk_id=?",
                (self.user_id,),
            )
            db.execute(
                "DELETE FROM subscription_preferences WHERE user_id=?",
                (self.user_id,),
            )
        self.environment.stop()

    def test_activity_moderation_tickets_and_appeals_persist(self):
        self.store.record_message(self.peer_id, self.user_id, now=1_800_000_000)
        stats = self.store.user_stats(self.peer_id, self.user_id)
        self.assertEqual(stats["message_count"], 1)

        warning_id = self.store.add_warning(
            self.peer_id, self.user_id, self.moderator_id, "Тест PostgreSQL"
        )
        self.assertTrue(
            self.store.warning_belongs_to(self.peer_id, self.user_id, warning_id)
        )

        ticket_id = self.store.create_ticket(
            self.peer_id, self.user_id, "Проверка PostgreSQL"
        )
        self.assertEqual(self.store.open_tickets(self.peer_id)[0]["id"], ticket_id)

        appeal_id = self.store.create_appeal(
            self.peer_id, self.user_id, warning_id, "Прошу пересмотреть предупреждение"
        )
        self.assertEqual(self.store.open_appeals(self.peer_id)[0]["id"], appeal_id)

    def test_registration_prompt_claim_is_atomic_and_respects_cooldown(self):
        self.assertTrue(
            self.store.claim_registration_prompt(
                self.peer_id, self.user_id, cooldown_seconds=60, now=1000
            )
        )
        self.assertFalse(
            self.store.claim_registration_prompt(
                self.peer_id, self.user_id, cooldown_seconds=60, now=1010
            )
        )
        self.assertTrue(
            self.store.claim_registration_prompt(
                self.peer_id, self.user_id, cooldown_seconds=60, now=1060
            )
        )

    def test_registration_and_chat_settings_use_shared_postgres_store(self):
        self.assertTrue(self.store.register_user(self.user_id, now=1234))
        self.assertFalse(self.store.register_user(self.user_id, now=1235))
        self.assertTrue(self.store.is_registered(self.user_id))

        self.store.set_setting(self.peer_id, "links_enabled", False)
        self.assertFalse(self.store.get_settings(self.peer_id)["links_enabled"])


if __name__ == "__main__":
    unittest.main()
