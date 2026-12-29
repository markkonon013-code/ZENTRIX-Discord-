import asyncio
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from vk_bot.ceo_admin import CEOAdminStore, is_private_ceo_confirmation_context
from vk_bot.longpoll import VKLongPollBot
from vk_bot.service_chats import ServiceChatRegistry, owner_ids


class CEOAdminStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "ceo.sqlite3"
        with sqlite3.connect(self.path) as db:
            db.execute(
                """CREATE TABLE admin_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor_id INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    target_id INTEGER,
                    details TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                )"""
            )
        self.store = CEOAdminStore(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_curator_assignment_is_department_scoped(self):
        self.store.set_curator(101, "Модерация", 1)
        self.store.set_curator(101, "Поддержка", 1)
        self.assertEqual(len(self.store.list_curators()), 2)
        self.assertEqual(self.store.remove_curator(101, "Модерация"), 1)
        self.assertEqual([row["department"] for row in self.store.list_curators()], ["support"])

    def test_curator_department_aliases_match_for_assignment_and_removal(self):
        self.store.set_curator(404, "Поддержка", 1)
        self.assertTrue(self.store.is_curator(404, "support"))
        self.assertEqual(self.store.remove_curator(404, "техподдержка"), 1)
        self.assertFalse(self.store.is_curator(404, "support"))

        self.store.set_curator(405, "контроль бесед", 1)
        self.assertTrue(self.store.is_curator(405, "chats"))
        self.assertEqual(self.store.remove_curator(405, "чаты"), 1)
        self.assertFalse(self.store.is_curator(405, "chats"))

    def test_curator_rejects_invalid_values(self):
        with self.assertRaises(ValueError):
            self.store.set_curator(0, "Модерация", 1)
        with self.assertRaises(ValueError):
            self.store.set_curator(101, " ", 1)

    def test_global_blacklist_separates_users_and_chats(self):
        self.store.set_blacklist("user", 101, 1, "abuse")
        self.store.set_blacklist("chat", 2_000_000_001, 1, "spam")
        self.assertEqual(self.store.is_blacklisted("user", 101)["reason"], "abuse")
        self.assertEqual(self.store.is_blacklisted("chat", 2_000_000_001)["reason"], "spam")
        self.assertTrue(self.store.remove_blacklist("user", 101))
        self.assertIsNone(self.store.is_blacklisted("user", 101))
        self.assertIsNotNone(self.store.is_blacklisted("chat", 2_000_000_001))

    def test_blacklist_rejects_unknown_target_type(self):
        with self.assertRaises(ValueError):
            self.store.set_blacklist("channel", 2_000_000_001, 1, "unknown type")

    def test_blacklist_rejects_invalid_user_chat_id_ranges(self):
        with self.assertRaises(ValueError):
            self.store.set_blacklist("user", 2_000_000_001, 1, "wrong type")
        with self.assertRaises(ValueError):
            self.store.set_blacklist("chat", 1_234, 1, "wrong type")
        with self.assertRaises(ValueError):
            self.store.set_blacklist("chat", 2_000_000_000, 1, "invalid peer")

    def test_ceo_is_immune_to_blacklist_even_if_database_row_exists(self):
        with patch.dict(os.environ, {"OWNER_IDS": "777, 888"}):
            with self.assertRaisesRegex(ValueError, "CEO защищён"):
                self.store.set_blacklist("user", 777, 1, "must reject")
            with sqlite3.connect(self.path) as db:
                db.executemany(
                    "INSERT INTO global_blacklist(target_type,target_id,reason,added_by,created_at,active) VALUES('user',?,?,1,?,1)",
                    [(777, "legacy CEO row", time.time()), (101, "blocked user", time.time())],
                )
            self.assertFalse(self.store.is_user_blocked(777))
            self.assertFalse(self.store.is_user_blocked(999))
            self.assertTrue(self.store.is_user_blocked(101))

    def test_botleave_confirmation_requires_same_private_dialog(self):
        self.assertTrue(is_private_ceo_confirmation_context(777, 777, 777))
        self.assertFalse(is_private_ceo_confirmation_context(777, 2_000_000_001, 777))
        self.assertFalse(is_private_ceo_confirmation_context(777, 777, 2_000_000_001))
        self.assertFalse(is_private_ceo_confirmation_context(0, 0, 0))

    def test_blacklist_upsert_reactivates_removed_entry(self):
        self.store.set_blacklist("user", 101, 1, "first")
        self.store.remove_blacklist("user", 101)
        self.store.set_blacklist("user", 101, 2, "second")
        self.assertEqual(self.store.is_blacklisted("user", 101)["reason"], "second")

    def test_maintenance_defaults_off_and_can_be_toggled(self):
        self.assertFalse(self.store.maintenance_enabled())
        self.store.set_maintenance(True, 1)
        self.assertTrue(self.store.maintenance_enabled())
        self.store.set_maintenance(False, 1)
        self.assertFalse(self.store.maintenance_enabled())

    def test_global_stats_counts_chats_users_subscriptions_and_tickets(self):
        now = time.time()
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE chats(peer_id INTEGER PRIMARY KEY,is_active INTEGER)")
            db.execute("INSERT INTO chats VALUES(2000000001,1)")
            db.execute("CREATE TABLE users(vk_id INTEGER PRIMARY KEY)")
            db.executemany("INSERT INTO users(vk_id) VALUES(?)", [(101,), (102,)])
            db.execute(
                "CREATE TABLE subscriptions(user_id INTEGER PRIMARY KEY,tier INTEGER,status TEXT,expires_at REAL)"
            )
            db.executemany(
                "INSERT INTO subscriptions VALUES(?,?,?,?)",
                [(101, 1, "active", now + 3600), (102, 3, "active", now + 3600)],
            )
            db.execute(
                "CREATE TABLE tickets(id INTEGER PRIMARY KEY,status TEXT,created_at REAL)"
            )
            db.executemany(
                "INSERT INTO tickets(status,created_at) VALUES(?,?)",
                [("open", now), ("closed", now - 90000)],
            )
        stats = self.store.global_stats()
        self.assertEqual(stats["active_chats"], 1)
        self.assertEqual(stats["users"], 2)
        self.assertEqual(stats["vip"], 1)
        self.assertEqual(stats["ultimate"], 1)
        self.assertEqual(stats["tickets_24h"], 1)
        self.assertEqual(stats["open_tickets"], 1)

    def test_staff_report_aggregates_roles_and_seven_day_actions(self):
        now = time.time()
        with sqlite3.connect(self.path) as db:
            db.execute(
                "CREATE TABLE system_role_assignments(user_id INTEGER,role_key TEXT,granted_by INTEGER,granted_at REAL)"
            )
            db.execute(
                "INSERT INTO system_role_assignments VALUES(202,'support_agent',1,?)", (now,)
            )
            db.execute("INSERT INTO department_curators(user_id,department,assigned_by,assigned_at) VALUES(303,'chats',1,?)", (now,))
            db.execute(
                "INSERT INTO admin_logs(actor_id,action,target_id,details,created_at) VALUES(202,'ticket_closed',5,'ok',?)",
                (now,),
            )
        rows = self.store.staff_report(7)
        self.assertEqual(len(rows), 2)
        staff_member = next(row for row in rows if row["user_id"] == 202)
        curator = next(row for row in rows if row["user_id"] == 303)
        self.assertEqual(staff_member["actions_7d"], 1)
        self.assertIn("Старший специалист поддержки", staff_member["roles"])
        self.assertIn("Куратор: контроль бесед", curator["roles"])

    def test_audit_reads_latest_rows_with_bounded_limit(self):
        registry = ServiceChatRegistry(self.path)
        registry.admin_log(1, "first", 101, "a")
        registry.admin_log(2, "second", 102, "b")
        rows = self.store.recent_admin_logs(1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["action"], "second")


class CEOCommandGuardTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "guards.sqlite3"
        self.store = CEOAdminStore(self.path)

    def tearDown(self):
        self.temp.cleanup()

    async def test_blacklisted_sender_is_stopped_before_command_handlers(self):
        bot = object.__new__(VKLongPollBot)
        bot.ceo_admin = self.store
        bot._send_message = AsyncMock()
        self.store.set_blacklist("user", 101, 1, "blocked")
        update = {
            "type": "message_new",
            "object": {
                "message": {
                    "peer_id": 2_000_000_001,
                    "from_id": 101,
                    "id": 55,
                    "text": "/ping",
                }
            },
        }
        with patch.dict(os.environ, {"OWNER_IDS": ""}):
            await bot._handle_update(update)
        bot._send_message.assert_not_awaited()

    async def test_botleave_confirmation_from_another_chat_does_not_execute(self):
        bot = object.__new__(VKLongPollBot)
        expiry = asyncio.get_running_loop().time() + 120
        bot._pending_bot_leaves = {777: (2_000_000_001, 777, expiry)}
        bot._api = AsyncMock()
        bot.service_chats = SimpleNamespace(admin_log=AsyncMock())
        result = await bot._handle_ceo_service_command(
            2_000_000_001, 777, "подтвердить выход бота"
        )
        self.assertIn("только в том же личном диалоге", result[0])
        self.assertIn(777, bot._pending_bot_leaves)
        bot._api.assert_not_awaited()
        bot.service_chats.admin_log.assert_not_awaited()


    def test_owner_ids_empty_or_malformed_configuration_fails_closed(self):
        with patch.dict(os.environ, {"OWNER_IDS": ""}):
            self.assertEqual(owner_ids(), frozenset())
        with patch.dict(os.environ, {"OWNER_IDS": "777,not-a-number"}):
            self.assertEqual(owner_ids(), frozenset())
        with patch.dict(os.environ, {"OWNER_IDS": "777;888"}):
            self.assertEqual(owner_ids(), frozenset({777, 888}))

    def test_owner_ids_rejects_zero_negative_and_non_ascii_digits(self):
        for raw in ("0", "-777", "７７７"):
            with self.subTest(raw=raw), patch.dict(os.environ, {"OWNER_IDS": raw}):
                self.assertEqual(owner_ids(), frozenset())

    async def test_botleave_api_failure_returns_safe_message_and_skips_audit(self):
        bot = object.__new__(VKLongPollBot)
        bot.group_id = 123
        expiry = asyncio.get_running_loop().time() + 120
        bot._pending_bot_leaves = {777: (2_000_000_001, 777, expiry)}
        bot._api = AsyncMock(side_effect=RuntimeError("provider response contained private details"))
        bot.service_chats = SimpleNamespace(admin_log=AsyncMock())
        result = await bot._handle_ceo_service_command(777, 777, "подтвердить выход бота")
        self.assertIn("Не удалось вывести бота", result[0])
        self.assertNotIn("private details", result[0])
        bot.service_chats.admin_log.assert_not_awaited()
        bot._api.assert_awaited_once()
        self.assertNotIn(777, bot._pending_bot_leaves)

    async def test_botleave_audit_failure_does_not_misreport_success_as_failure(self):
        bot = object.__new__(VKLongPollBot)
        bot.group_id = 123
        expiry = asyncio.get_running_loop().time() + 120
        bot._pending_bot_leaves = {777: (2_000_000_001, 777, expiry)}
        bot._api = AsyncMock(return_value=1)
        bot.service_chats = SimpleNamespace(admin_log=Mock(side_effect=OSError("database unavailable")))
        result = await bot._handle_ceo_service_command(777, 777, "подтвердить выход бота")
        self.assertIn("вышел из беседы", result[0])
        self.assertIn("Не удалось сохранить запись аудита", result[0])
        bot._api.assert_awaited_once()
        bot.service_chats.admin_log.assert_called_once()
        self.assertNotIn(777, bot._pending_bot_leaves)


    async def test_maintenance_blocks_non_ceo_before_command_handlers(self):
        bot = object.__new__(VKLongPollBot)
        bot.ceo_admin = self.store
        bot._send_message = AsyncMock()
        self.store.set_maintenance(True, 777)
        update = {
            "type": "message_new",
            "object": {"message": {
                "peer_id": 101, "from_id": 101, "id": 0, "text": "/ping"
            }},
        }
        with patch.dict(os.environ, {"OWNER_IDS": "777"}):
            await bot._handle_update(update)
        bot._send_message.assert_awaited_once()
        self.assertIn("техническом обслуживании", bot._send_message.await_args.args[1])


if __name__ == "__main__":
    unittest.main()
