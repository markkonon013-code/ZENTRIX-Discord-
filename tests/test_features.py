import time
import tempfile
import unittest
from pathlib import Path

from vk_bot.features import CommunityStore, VKCommunityFeatures
from vk_bot.longpoll import VKLongPollBot


class CommunityStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = CommunityStore(str(Path(self.temp_dir.name) / "test.sqlite3"))
        self.features = VKCommunityFeatures(self.store)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_grand_schema_is_added_and_legacy_activity_is_backfilled(self):
        peer_id = 2000000001
        user_id = 101
        self.store.record_message(peer_id, user_id, now=100)
        self.store.record_message(peer_id, user_id, now=101)

        with self.store._connect() as db:
            user = db.execute("SELECT vk_id,msg_count FROM users WHERE vk_id=?", (user_id,)).fetchone()
            chat = db.execute("SELECT peer_id,is_active FROM chats WHERE peer_id=?", (peer_id,)).fetchone()
            member = db.execute(
                "SELECT peer_id,vk_id,last_msg_at FROM chat_members WHERE peer_id=? AND vk_id=?",
                (peer_id, user_id),
            ).fetchone()
            version = db.execute("SELECT version FROM schema_migrations").fetchone()

        self.assertEqual((user["vk_id"], user["msg_count"]), (user_id, 2))
        self.assertEqual((chat["peer_id"], chat["is_active"]), (peer_id, 1))
        self.assertEqual((member["peer_id"], member["vk_id"]), (peer_id, user_id))
        self.assertEqual(version["version"], 2)

        # Re-opening the store must keep the migration idempotent.
        reopened = CommunityStore(str(self.store.path))
        with reopened._connect() as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0],
                1,
            )

    def test_custom_command_prefix_persists_and_resets(self):
        self.assertIsNone(self.store.command_prefix(2000000001))
        self.store.set_command_prefix(2000000001, "#", 123)
        self.assertEqual(self.store.command_prefix(2000000001), "#")
        self.store.reset_command_prefix(2000000001)
        self.assertIsNone(self.store.command_prefix(2000000001))
        with self.assertRaises(ValueError):
            self.store.set_command_prefix(2000000001, "bad prefix", 123)

    def test_custom_commands_are_scoped_to_chat_and_can_be_removed(self):
        peer_a, peer_b = 2000000001, 2000000002
        self.store.set_custom_command(peer_a, "social", "Привет, {user_id}!", 123)
        self.assertEqual(self.store.get_custom_command(peer_a, "social"), "Привет, {user_id}!")
        self.assertIsNone(self.store.get_custom_command(peer_b, "social"))
        self.assertEqual(len(self.store.list_custom_commands(peer_a)), 1)
        self.assertTrue(self.store.delete_custom_command(peer_a, "social"))
        self.assertIsNone(self.store.get_custom_command(peer_a, "social"))

    def test_custom_command_validation_and_reserved_names(self):
        with self.assertRaises(ValueError):
            self.store.set_custom_command(2000000001, "x", "response", 123)
        with self.assertRaises(ValueError):
            self.store.set_custom_command(2000000001, "ping", "response", 123)
        with self.assertRaises(ValueError):
            self.store.set_custom_command(2000000001, "hello", "", 123)

    def test_custom_command_is_executed_with_safe_placeholders(self):
        import asyncio
        peer_id, user_id = 2000000001, 777
        self.store.set_custom_command(peer_id, "social", "Привет, {user_id}! Чат {chat_id}", 123)
        reply = asyncio.run(
            self.features.handle_message(object(), peer_id, user_id, "!social", {})
        )
        self.assertEqual(reply, f"Привет, {user_id}! Чат {peer_id}")

    def test_subscription_preferences_default_on_and_persist(self):
        self.assertTrue(self.store.subscription_option(123, "profile_badge"))
        self.store.set_subscription_option(123, "profile_badge", False)
        self.assertFalse(self.store.subscription_option(123, "profile_badge"))

    def test_activity_buckets_track_day_and_hour(self):
        now = time.time()
        self.store.record_message(2000000001, 101, now=now)
        self.store.record_message(2000000001, 101, now=now)
        self.assertEqual(sum(row["messages"] for row in self.store.activity_by_hour(2000000001, 101)), 2)
        self.assertEqual(sum(row["messages"] for row in self.store.activity_by_day(2000000001, 101)), 2)

    def test_stats_are_persisted_and_top_is_sorted(self):
        self.store.record_message(2000000001, 101, now=100)
        self.store.record_message(2000000001, 101, now=101)
        self.store.record_message(2000000001, 202, now=102)
        self.assertEqual(self.store.user_stats(2000000001, 101)["message_count"], 2)
        self.assertEqual(self.store.top_users(2000000001)[0]["user_id"], 101)

    def test_link_filter_can_be_disabled(self):
        self.assertIn("ссылка", self.features.inspect_message(2000000001, 101, "https://example.com"))
        self.store.set_setting(2000000001, "links_enabled", False)
        self.assertIsNone(self.features.inspect_message(2000000001, 101, "https://example.com"))

    def test_blocked_word_filter(self):
        self.store.change_blocked_word(2000000001, "запрещено", True)
        self.assertEqual(
            self.features.inspect_message(2000000001, 101, "Это запрещено"),
            "слово из фильтра сообщества",
        )

    def test_automod_notice_cooldown_is_scoped_to_user_and_chat(self):
        peer_a, peer_b = 2000000001, 2000000002
        self.assertTrue(self.features._should_notify_automod(peer_a, 101, now=100))
        self.assertFalse(self.features._should_notify_automod(peer_a, 101, now=110))
        self.assertTrue(self.features._should_notify_automod(peer_b, 101, now=110))
        self.assertTrue(self.features._should_notify_automod(peer_a, 101, now=131))

    def test_automod_history_is_bounded_for_a_single_active_user(self):
        peer_id, user_id = 2000000001, 777
        for stamp in range(100):
            self.features.inspect_message(peer_id, user_id, f"message {stamp}", now=stamp)
        key = (peer_id, user_id)
        self.assertLessEqual(len(self.features._message_times[key]), 7)
        self.assertLessEqual(len(self.features._recent_texts[key]), 50)

    def test_automod_pruning_removes_expired_user_state_and_bounds_notice_cache(self):
        stale_key = (2000000001, 101)
        live_key = (2000000001, 202)
        self.features._message_times[stale_key].append(1)
        self.features._recent_texts[stale_key].append((1, "old"))
        self.features._message_times[live_key].append(500)
        self.features._recent_texts[live_key].append((500, "live"))
        self.features._automod_notice_times[stale_key] = 1
        for index in range(4100):
            self.features._automod_notice_times[(3000000000, index)] = 1

        self.features._prune_automod_state(now=500)

        self.assertNotIn(stale_key, self.features._message_times)
        self.assertNotIn(stale_key, self.features._recent_texts)
        self.assertIn(live_key, self.features._message_times)
        self.assertLessEqual(len(self.features._automod_notice_times), 4096)
        self.assertEqual(self.features._automod_notice_times, {})

    def test_command_parser_supports_prefixes_and_quotes(self):
        self.assertEqual(
            VKCommunityFeatures.parse_command('!warn 123 "повторный флуд"'),
            ("warn", ["123", "повторный флуд"]),
        )
        self.assertEqual(VKCommunityFeatures.parse_command("обычное сообщение"), None)

    def test_chat_rules_are_saved_and_cleared(self):
        self.store.set_chat_rules(2000000001, "1. Соблюдать правила")
        self.assertEqual(self.store.get_chat_rules(2000000001), "1. Соблюдать правила")
        self.store.set_chat_rules(2000000001, "")
        self.assertEqual(self.store.get_chat_rules(2000000001), "")

    def test_nicknames_are_scoped_to_conversation(self):
        self.store.set_nickname(2000000001, 123, "Участник", 456)
        self.assertEqual(self.store.get_nickname(2000000001, 123), "Участник")
        self.assertIsNone(self.store.get_nickname(2000000002, 123))
        self.assertTrue(self.store.delete_nickname(2000000001, 123))
        self.assertIsNone(self.store.get_nickname(2000000001, 123))

    def test_dashboard_summary_includes_recent_audit(self):
        self.store.audit(2000000001, 456, "test_action", 123, "details")
        summary = self.store.dashboard_summary(2000000001)
        self.assertEqual(summary["recent_audit"][0]["action"], "test_action")

    def test_system_role_audit_is_scoped_and_paginated(self):
        peer_id = 2000000001
        for target_id in range(100, 112):
            self.store.audit(peer_id, 456, "system_role_granted", target_id, "support_agent")
        self.store.audit(peer_id, 456, "system_role_revoked", 999, "moderator")
        self.store.audit(peer_id + 1, 456, "system_role_granted", 888, "analyst")
        self.store.audit(peer_id, 456, "member_banned", 777, "unrelated action")

        first_page = self.store.system_role_audit(peer_id, limit=10, offset=0)
        second_page = self.store.system_role_audit(peer_id, limit=10, offset=10)

        self.assertEqual(len(first_page), 10)
        self.assertEqual(len(second_page), 3)
        self.assertEqual(first_page[0]["action"], "system_role_revoked")
        self.assertEqual(first_page[0]["target_id"], 999)
        self.assertTrue(all(row["action"] in {"system_role_granted", "system_role_revoked"} for row in first_page + second_page))
        self.assertEqual(
            {row["target_id"] for row in first_page + second_page},
            set(range(100, 112)) | {999},
        )

    def test_warnings_and_tickets(self):
        warning_id = self.store.add_warning(2000000001, 123, 456, "Правила беседы")
        self.assertEqual(self.store.warnings(2000000001, 123)[0]["id"], warning_id)
        self.assertEqual(self.store.clear_warnings(2000000001, 123), 1)

        ticket_id = self.store.create_ticket(2000000001, 123, "Нужна помощь")
        self.assertEqual(self.store.open_tickets(2000000001)[0]["id"], ticket_id)
        self.assertTrue(self.store.close_ticket(2000000001, ticket_id, 456))
        self.assertEqual(self.store.open_tickets(2000000001), [])

    def test_legacy_command_helper(self):
        self.assertIn("ZENTRIX", VKLongPollBot._build_reply("/start"))
        self.assertIn("ping", VKLongPollBot._build_reply("/help"))
        self.assertIn("Сервис доступен", VKLongPollBot._build_reply("/ping"))


class TicketWorkflowStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = CommunityStore(str(Path(self.temp_dir.name) / "tickets.sqlite3"))

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_ticket_messages_and_rating(self):
        peer_id, owner_id, staff_id = 2000000001, 123, 456
        ticket_id = self.store.create_ticket(peer_id, owner_id, "Нужна помощь с настройкой")
        self.assertTrue(self.store.add_ticket_message(
            peer_id, ticket_id, owner_id, "Нужна помощь с настройкой", False
        ))
        self.assertTrue(self.store.add_ticket_message(
            peer_id, ticket_id, staff_id, "Уточните, пожалуйста, детали.", True
        ))
        ticket = self.store.ticket(peer_id, ticket_id)
        self.assertEqual(len(ticket["messages"]), 2)
        self.assertTrue(ticket["messages"][1]["is_staff"])
        self.assertFalse(self.store.add_ticket_message(
            peer_id + 1, ticket_id, staff_id, "чужая беседа", True
        ))
        self.assertFalse(self.store.rate_ticket(peer_id, ticket_id, owner_id, 5)[0])
        self.assertTrue(self.store.close_ticket(peer_id, ticket_id, staff_id))
        self.assertTrue(self.store.rate_ticket(peer_id, ticket_id, owner_id, 5)[0])
        self.assertEqual(self.store.ticket(peer_id, ticket_id)["rating"], 5)
        self.assertFalse(self.store.rate_ticket(peer_id, ticket_id, staff_id, 4)[0])

    def test_closed_ticket_rejects_new_messages_and_rating_range(self):
        peer_id, owner_id = 2000000001, 123
        ticket_id = self.store.create_ticket(peer_id, owner_id, "Проверка")
        self.assertTrue(self.store.close_ticket(peer_id, ticket_id, 456))
        self.assertFalse(self.store.add_ticket_message(
            peer_id, ticket_id, owner_id, "Позднее сообщение", False
        ))
        self.assertFalse(self.store.rate_ticket(peer_id, ticket_id, owner_id, 0)[0])


class FeatureCommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = CommunityStore(str(Path(self.temp_dir.name) / "commands.sqlite3"))
        self.features = VKCommunityFeatures(self.store)

    async def asyncTearDown(self):
        self.temp_dir.cleanup()

    async def test_help_page_one_documents_stats_and_support(self):
        reply = await self.features.handle_message(
            object(), 2000000001, 123, "/help 1", {}
        )
        self.assertIn("Центр команд · 1/3", reply)
        self.assertIn("/statsplus", reply)
        self.assertIn("/rank", reply)
        self.assertIn("/ticketmsg", reply)
        self.assertIn("/ticketrate", reply)

    async def test_help_page_two_documents_moderation_and_raid_protection(self):
        reply = await self.features.handle_message(
            object(), 2000000001, 123, "/help 2", {}
        )
        self.assertIn("Центр команд · 2/3", reply)
        self.assertIn("/antiraid", reply)
        self.assertIn("/clearwarn", reply)
        self.assertIn("/appealaccept", reply)

    async def test_help_page_three_documents_roles_and_custom_commands(self):
        reply = await self.features.handle_message(
            object(), 2000000001, 123, "/help 3", {}
        )
        self.assertIn("Центр команд · 3/3", reply)
        self.assertIn("/sysrole", reply)
        self.assertIn("/customcmd add", reply)
        self.assertIn("/role delete", reply)
        self.assertIn("/nick", reply)

    async def test_help_invalid_page_falls_back_to_first_page(self):
        reply = await self.features.handle_message(
            object(), 2000000001, 123, "/help unknown", {}
        )
        self.assertIn("Центр команд · 1/3", reply)

    async def test_prime_custom_prefix_requires_prime_and_activates_command(self):
        class AdminBot:
            async def is_chat_admin(self, peer_id, user_id):
                return True

        denied = await self.features.handle_message(
            AdminBot(), 2000000001, 123, "!настройки донат префикс #", {}
        )
        self.assertIn("PRIME", denied)
        self.features.subscriptions.level_ids["test-prime"] = 2
        self.features.subscriptions.apply_event({
            "type": "donut_subscription_create",
            "object": {"user_id": 123, "level_id": "test-prime", "next_payment_date": time.time() + 3600},
        })
        changed = await self.features.handle_message(
            AdminBot(), 2000000001, 123, "!настройки донат префикс #", {}
        )
        self.assertIn("изменён", changed)
        parsed = await self.features.handle_message(
            object(), 2000000001, 123, "#пинг", {}
        )
        self.assertIsNotNone(parsed)
        self.assertEqual(self.store.command_prefix(2000000001), "#")

    async def test_donut_settings_require_active_subscription_and_toggle_options(self):
        denied = await self.features.handle_message(
            object(), 2000000001, 123, "!настройки донат профиль выкл", {}
        )
        self.assertIn("VIP", denied)
        self.features.subscriptions.level_ids["test-vip"] = 1
        self.features.subscriptions.apply_event({
            "type": "donut_subscription_create",
            "object": {"user_id": 123, "level_id": "test-vip", "next_payment_date": time.time() + 3600},
        })
        changed = await self.features.handle_message(
            object(), 2000000001, 123, "!настройки донат профиль выкл", {}
        )
        self.assertIn("выключен", changed)
        self.assertFalse(self.store.subscription_option(123, "profile_badge"))

    async def test_profile_command_is_separate_from_basic_stats(self):
        reply = await self.features.handle_message(object(), 2000000001, 123, "!профиль", {})
        self.assertIn("ПРОФИЛЬ ZENTRIX", reply)
        self.assertIn("Без подписки", reply)
        self.assertIn("Сообщений в этой беседе: 1", reply)

    async def test_statsplus_reports_daily_and_hourly_activity(self):
        self.features.subscriptions.level_ids["test-vip"] = 1
        self.features.subscriptions.apply_event({
            "type": "donut_subscription_create",
            "object": {"user_id": 123, "level_id": "test-vip", "next_payment_date": time.time() + 3600},
        })
        self.store.record_message(2000000001, 123, now=time.time())
        reply = await self.features.handle_message(object(), 2000000001, 123, "!стата+", {})
        self.assertIn("РАСШИРЕННАЯ СТАТИСТИКА", reply)
        self.assertIn("Активность по дням", reply)
        self.assertIn("Самые активные часы", reply)

    async def test_members_command_lists_participants(self):
        class FakeBot:
            async def get_conversation_members(self, peer_id):
                return {
                    "items": [
                        {"member_id": 123, "is_owner": True, "is_admin": True},
                        {"member_id": 456},
                    ],
                    "profiles": [
                        {"id": 123, "first_name": "Ivan", "last_name": "Test"},
                        {"id": 456, "first_name": "Anna", "last_name": "User"},
                    ],
                }

        reply = await self.features.handle_message(
            FakeBot(), 2000000001, 123, "/members", {}
        )
        self.assertIn("Ivan Test", reply)
        self.assertIn("Anna User", reply)

    async def test_admins_command_filters_members(self):
        class FakeBot:
            async def get_conversation_members(self, peer_id):
                return {
                    "items": [
                        {"member_id": 123, "is_owner": True, "is_admin": True},
                        {"member_id": 456},
                    ],
                    "profiles": [{"id": 123, "first_name": "Ivan", "last_name": "Test"}],
                }

        reply = await self.features.handle_message(
            FakeBot(), 2000000001, 123, "/admins", {}
        )
        self.assertIn("Ivan Test", reply)
        self.assertNotIn("456", reply)

    async def test_kick_command_requires_admin_and_logs_action(self):
        class FakeBot:
            async def is_chat_admin(self, peer_id, user_id):
                return True

            async def get_conversation_members(self, peer_id):
                return {"items": [
                    {"member_id": 456, "is_admin": True},
                    {"member_id": 123},
                ]}

            async def remove_chat_member(self, peer_id, user_id):
                return True, "Участник исключён из беседы."

        reply = await self.features.handle_message(
            FakeBot(), 2000000001, 456, "/kick 123 нарушение правил", {}
        )
        self.assertIn("Участник исключён", reply)
        self.assertEqual(self.store.recent_audit(2000000001)[0]["action"], "member_removed")

    async def test_inactive_users_filter_by_last_seen(self):
        old = time.time() - 10 * 86400
        self.store.record_message(2000000001, 123, now=old)
        self.store.record_message(2000000001, 456, now=time.time())
        rows = self.store.inactive_users(2000000001, days=7)
        self.assertEqual([row["user_id"] for row in rows], [123])

    async def test_activity_summary_counts_active_windows(self):
        now = time.time()
        self.store.record_message(2000000001, 123, now=now - 3600)
        self.store.record_message(2000000001, 456, now=now - 3 * 86400)
        summary = self.store.activity_summary(2000000001)
        self.assertEqual(summary["users"], 2)
        self.assertEqual(summary["active_24h"], 1)
        self.assertEqual(summary["active_7d"], 2)

    async def test_chat_role_permission_levels(self):
        self.store.set_chat_role(2000000001, 123, "moderator", 456)
        self.assertTrue(self.store.has_chat_permission(2000000001, 123, "moderation.review"))
        self.assertFalse(self.store.has_chat_permission(2000000001, 123, "moderation.manage"))
        self.store.set_chat_role(2000000001, 123, "senior_moderator", 456)
        self.assertTrue(self.store.has_chat_permission(2000000001, 123, "moderation.manage"))

    async def test_custom_chat_role_permissions_and_priority_are_persistent(self):
        peer_id = 2000000001
        self.store.create_custom_chat_role(
            peer_id, "support_lead", "Старший помощник", 35,
            ["support.view", "moderation.read"], 456,
        )
        self.store.set_chat_role(peer_id, 123, "support_lead", 456)
        self.assertEqual(self.store.chat_role_level(peer_id, 123), 35)
        self.assertEqual(self.store.chat_role_name(peer_id, "support_lead"), "Старший помощник")
        self.assertTrue(self.store.has_chat_permission(peer_id, 123, "support.view"))
        self.assertTrue(self.store.has_chat_permission(peer_id, 123, "moderation.read"))
        self.assertFalse(self.store.has_chat_permission(peer_id, 123, "moderation.manage"))
        self.assertFalse(self.store.delete_custom_chat_role(peer_id, "support_lead"))
        self.store.set_chat_role(peer_id, 123, "member", 456)
        self.assertTrue(self.store.delete_custom_chat_role(peer_id, "support_lead"))
        self.assertEqual(self.store.list_custom_chat_roles(peer_id), [])

    async def test_custom_chat_role_validation_and_chat_isolation(self):
        self.store.create_custom_chat_role(
            2000000001, "helper_plus", "Помощник+", 25, ["support.view"], 456
        )
        self.assertIsNone(self.store.custom_chat_role(2000000002, "helper_plus"))
        with self.assertRaises(ValueError):
            self.store.create_custom_chat_role(
                2000000001, "owner", "Владелец", 100, ["chat.manage"], 456
            )
        with self.assertRaises(ValueError):
            self.store.create_custom_chat_role(
                2000000001, "bad_role", "Плохая роль", 25, ["unknown.permission"], 456
            )

    async def test_chat_manager_cannot_delegate_moderation_manage(self):
        peer_id = 2000000001
        self.store.create_custom_chat_role(
            peer_id, "chat_manager_test", "Менеджер беседы", 80,
            ["chat.manage"], 999,
        )
        self.store.set_chat_role(peer_id, 456, "chat_manager_test", 999)

        class FakeBot:
            async def get_conversation_members(self, requested_peer_id):
                return {"items": [
                    {"member_id": 456},
                    {"member_id": 123},
                ]}

        reply = await self.features.handle_message(
            FakeBot(), peer_id, 456,
            '/role create junior_mod "Младший модератор" 60 moderation.manage', {},
        )
        self.assertIn("Нельзя передавать разрешения", reply)
        self.assertIsNone(self.store.custom_chat_role(peer_id, "junior_mod"))

    async def test_custom_role_can_be_assigned_through_role_command(self):
        self.store.create_custom_chat_role(
            2000000001, "helper_plus", "Помощник+", 25, ["support.view"], 456
        )

        class OwnerBot:
            async def get_conversation_members(self, peer_id):
                return {"items": [
                    {"member_id": 456, "is_owner": True, "is_admin": True},
                    {"member_id": 123},
                ]}

        reply = await self.features.handle_message(
            OwnerBot(), 2000000001, 456, "/role set 123 helper_plus", {}
        )
        self.assertIn("Помощник+", reply)
        self.assertEqual(self.store.chat_role(2000000001, 123), "helper_plus")

    async def test_legacy_custom_role_cannot_grant_permission_above_priority(self):
        self.store.create_custom_chat_role(
            2000000001, "legacy_low", "Старая роль", 25,
            ["moderation.manage"], 456,
        )
        self.store.set_chat_role(2000000001, 123, "legacy_low", 456)
        self.assertFalse(self.store.has_chat_permission(2000000001, 123, "moderation.manage"))
        self.assertFalse(self.store.has_chat_permission(2000000001, 123, "support.view"))

    async def test_actor_missing_from_vk_members_cannot_assign_custom_role(self):
        self.store.create_custom_chat_role(
            2000000001, "helper_test", "Помощник", 25, ["support.view"], 456,
        )

        class IncompleteBot:
            async def get_conversation_members(self, peer_id):
                return {"items": [{"member_id": 123}]}

        reply = await self.features.handle_message(
            IncompleteBot(), 2000000001, 456, "/role set 123 helper_test", {}
        )
        self.assertIn("подтвердить ваше участие", reply)
        self.assertEqual(self.store.chat_role(2000000001, 123), "member")

    async def test_actor_cannot_assign_legacy_elevated_custom_role(self):
        self.store.create_custom_chat_role(
            2000000001, "legacy_elevated", "Старая повышенная роль", 70,
            ["moderation.manage"], 999,
        )
        self.store.create_custom_chat_role(
            2000000001, "basic_manager", "Менеджер чата", 80,
            ["chat.manage"], 999,
        )
        self.store.set_chat_role(2000000001, 456, "basic_manager", 999)

        class FakeBot:
            async def get_conversation_members(self, peer_id):
                return {"items": [{"member_id": 456}, {"member_id": 123}]}

        reply = await self.features.handle_message(
            FakeBot(), 2000000001, 456, "/role set 123 legacy_elevated", {}
        )
        self.assertIn("выше ваших полномочий", reply)
        self.assertEqual(self.store.chat_role(2000000001, 123), "member")

    async def test_owner_can_assign_moderator_role(self):
        class FakeBot:
            async def is_chat_admin(self, peer_id, user_id):
                return True

            async def get_conversation_members(self, peer_id):
                return {"items": [
                    {"member_id": 456, "is_owner": True, "is_admin": True},
                    {"member_id": 123},
                ]}

        reply = await self.features.handle_message(
            FakeBot(), 2000000001, 456, "/role set 123 moderator", {}
        )
        self.assertIn("Модератор", reply)
        self.assertEqual(self.store.chat_role(2000000001, 123), "moderator")

    async def test_chat_role_owner_cannot_be_changed(self):
        class FakeBot:
            async def is_chat_admin(self, peer_id, user_id):
                return True

            async def get_conversation_members(self, peer_id):
                return {"items": [
                    {"member_id": 456, "is_owner": True, "is_admin": True},
                    {"member_id": 123, "is_owner": True, "is_admin": True},
                ]}

        reply = await self.features.handle_message(
            FakeBot(), 2000000001, 456, "/role set 123 moderator", {}
        )
        self.assertIn("неизменяема", reply)
        self.assertEqual(self.store.chat_role(2000000001, 123), "member")

    async def test_chat_admin_cannot_assign_equal_admin_priority(self):
        class FakeBot:
            async def is_chat_admin(self, peer_id, user_id):
                return True

            async def get_conversation_members(self, peer_id):
                return {"items": [
                    {"member_id": 456, "is_admin": True},
                    {"member_id": 123},
                ]}

        reply = await self.features.handle_message(
            FakeBot(), 2000000001, 456, "/role set 123 administrator", {}
        )
        self.assertIn("ниже вашего", reply)
        self.assertEqual(self.store.chat_role(2000000001, 123), "member")

    async def test_appeal_command_accepts_only_own_warning(self):
        warning_id = self.store.add_warning(2000000001, 456, 123, "test reason")
        reply = await self.features.handle_message(
            object(), 2000000001, 456,
            f"/appeal {warning_id} Я не согласен с этим предупреждением", {}
        )
        self.assertIn("зарегистрирована", reply)
        self.assertEqual(len(self.store.open_appeals(2000000001)), 1)

    async def test_appeal_acceptance_removes_warning(self):
        warning_id = self.store.add_warning(2000000001, 456, 123, "test reason")
        appeal_id = self.store.create_appeal(
            2000000001, 456, warning_id, "Прошу пересмотреть предупреждение"
        )
        self.assertTrue(self.store.decide_appeal(2000000001, appeal_id, 789, True, "Принято"))
        self.assertEqual(self.store.warnings(2000000001, 456), [])
        self.assertEqual(self.store.open_appeals(2000000001), [])

    async def test_appeal_rejection_keeps_warning(self):
        warning_id = self.store.add_warning(2000000001, 456, 123, "test reason")
        appeal_id = self.store.create_appeal(
            2000000001, 456, warning_id, "Прошу пересмотреть предупреждение"
        )
        self.assertTrue(self.store.decide_appeal(2000000001, appeal_id, 789, False, "Решение без изменений"))
        self.assertEqual(len(self.store.warnings(2000000001, 456)), 1)

    async def test_ban_command_stores_timed_ban(self):
        class FakeBot:
            async def is_chat_admin(self, peer_id, user_id):
                return True

            async def get_conversation_members(self, peer_id):
                return {"items": [
                    {"member_id": 456, "is_admin": True},
                    {"member_id": 123},
                ]}

            async def remove_chat_member(self, peer_id, user_id):
                return True, "Участник исключён из беседы."

        reply = await self.features.handle_message(
            FakeBot(), 2000000001, 456, "/ban 123 7d спам", {}
        )
        self.assertIn("Участник ID 123 заблокирован", reply)
        ban = self.store.active_ban(2000000001, 123)
        self.assertIsNotNone(ban)
        self.assertEqual(ban["reason"], "спам")
        self.assertGreater(ban["expires_at"], time.time())

    async def test_expired_ban_is_not_active(self):
        self.store.add_ban(2000000001, 123, 456, "test", time.time() - 10)
        self.assertIsNone(self.store.active_ban(2000000001, 123))

    async def test_unban_deactivates_existing_ban(self):
        self.store.add_ban(2000000001, 123, 456, "test")
        class FakeBot:
            async def is_chat_admin(self, peer_id, user_id):
                return True

            async def get_conversation_members(self, peer_id):
                return {"items": [{"member_id": 456, "is_admin": True}]}

        reply = await self.features.handle_message(
            FakeBot(), 2000000001, 456, "/unban 123", {}
        )
        self.assertIn("Блокировка снята", reply)
        self.assertIsNone(self.store.active_ban(2000000001, 123))

    async def test_bans_command_lists_active_bans(self):
        self.store.add_ban(2000000001, 123, 456, "спам")
        class FakeBot:
            async def is_chat_admin(self, peer_id, user_id):
                return True

        reply = await self.features.handle_message(
            FakeBot(), 2000000001, 456, "/bans", {}
        )
        self.assertIn("ID 123", reply)
        self.assertIn("спам", reply)

    async def test_who_command_returns_member_card(self):
        class FakeBot:
            async def get_conversation_members(self, peer_id):
                return {
                    "items": [{"member_id": 123, "is_owner": True, "is_admin": True, "join_date": 100}],
                    "profiles": [{"id": 123, "first_name": "Ivan", "last_name": "Test"}],
                }

        reply = await self.features.handle_message(
            FakeBot(), 2000000001, 456, "/who 123", {}
        )
        self.assertIn("Владелец беседы", reply)
        self.assertIn("Ivan Test", reply)


class TicketWorkflowCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_support_tickets_are_private_and_reply_is_not_echoed(self):
        import os
        from unittest.mock import patch

        temp_dir = tempfile.TemporaryDirectory()
        try:
            store = CommunityStore(str(Path(temp_dir.name) / "commands.sqlite3"))
            with patch.dict(os.environ, {"ZENTRIX_OWNER_IDS": "9000"}, clear=True):
                features = VKCommunityFeatures(store)
            granted, reason = features.system_roles.grant(9000, 456, "support_lead")
            self.assertTrue(granted, reason)

            class FakeBot:
                async def is_chat_admin(self, peer_id, user_id):
                    return False

            bot = FakeBot()
            owner_id, admin_id, group_peer = 123, 456, 2000000001

            public_attempt = await features.handle_message(
                bot, group_peer, owner_id, "/report личная проблема", {}
            )
            self.assertIn("личные сообщения", public_attempt)
            self.assertEqual(store.open_tickets_all(), [])

            created = await features.handle_message(
                bot, owner_id, owner_id, "/report Нужна помощь с ботом", {}
            )
            self.assertIn("ТИКЕТ #", created)
            ticket_id = store.open_tickets_all()[0]["id"]
            self.assertEqual(store.ticket_by_id(ticket_id)["peer_id"], owner_id)

            private_reply = await features.handle_message(
                bot, admin_id, admin_id,
                f"/ticketreply {ticket_id} Здравствуйте! Проверим настройки.",
                {},
            )
            self.assertIn("Ответ сохранён", private_reply)
            self.assertNotIn("Здравствуйте!", private_reply)
            self.assertEqual(len(store.ticket_by_id(ticket_id)["messages"]), 2)

            owner_view = await features.handle_message(
                bot, owner_id, owner_id, f"/ticket {ticket_id}", {}
            )
            self.assertIn("Здравствуйте!", owner_view)

            other_user_view = await features.handle_message(
                bot, 789, 789, f"/ticket {ticket_id}", {}
            )
            self.assertIn("только его автор", other_user_view)

            queue = await features.handle_message(
                bot, admin_id, admin_id, "/tickets", {}
            )
            self.assertIn(str(ticket_id), queue)

            closed = await features.handle_message(
                bot, admin_id, admin_id, f"/ticketclose {ticket_id}", {}
            )
            self.assertIn("закрыт", closed.casefold())
            rated = await features.handle_message(
                bot, owner_id, owner_id, f"/ticketrate {ticket_id} 5", {}
            )
            self.assertIn("Оценка ответа сохранена", rated)
        finally:
            temp_dir.cleanup()


class TicketPrivacyRegressionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = CommunityStore(str(Path(self.temp_dir.name) / "ticket-privacy.sqlite3"))
        self.features = VKCommunityFeatures(self.store)
        self.peer_id = 2000000061
        self.owner_id = 101
        self.ticket_id = self.store.create_ticket(
            self.owner_id, self.owner_id, "Личное обращение автора"
        )
        self.store.add_ticket_message(
            self.owner_id, self.ticket_id, self.owner_id,
            "Содержимое, доступное только автору и поддержке", False,
        )

    async def asyncTearDown(self):
        self.temp_dir.cleanup()

    async def test_ticket_commands_are_blocked_in_group_without_exposing_history(self):
        class NonAdminBot:
            async def is_chat_admin(self, peer_id, user_id):
                return False

        reply = await self.features.handle_message(
            NonAdminBot(), self.peer_id, self.owner_id,
            f"/ticket {self.ticket_id}", {},
        )
        self.assertIn("личные сообщения", reply)
        self.assertNotIn("Содержимое, доступное только автору", reply)

    async def test_ticket_history_is_hidden_from_other_private_users(self):
        reply = await self.features.handle_message(
            object(), 202, 202, f"/ticket {self.ticket_id}", {},
        )
        self.assertIn("только его автор", reply)
        self.assertNotIn("Содержимое, доступное только автору", reply)


class PrivateSupportDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_staff_reply_is_sent_to_ticket_author_in_private_message(self):
        import os
        from pathlib import Path
        from unittest.mock import patch
        from vk_bot.features import CommunityStore, VKCommunityFeatures
        from vk_bot.longpoll import VKLongPollBot

        temp_dir = tempfile.TemporaryDirectory()
        try:
            store = CommunityStore(str(Path(temp_dir.name) / "delivery.sqlite3"))
            with patch.dict(os.environ, {"ZENTRIX_OWNER_IDS": "9000"}, clear=True):
                features = VKCommunityFeatures(store)
            granted, reason = features.system_roles.grant(9000, 456, "support_lead")
            self.assertTrue(granted, reason)
            store.register_user(123, source="test")
            store.register_user(456, source="test")
            ticket_id = store.create_ticket(123, 123, "Не работает команда /ping")
            store.add_ticket_message(123, ticket_id, 123, "Не работает команда /ping", False)

            bot = VKLongPollBot("test-token", 555)
            bot.features = features
            async def not_admin(peer_id, user_id):
                return False
            bot.is_chat_admin = not_admin
            sent = []
            async def fake_send(peer_id, text, keyboard=None):
                sent.append((peer_id, text))
            bot._send_message = fake_send

            await bot._handle_update({
                "type": "message_new",
                "object": {"message": {
                    "peer_id": 456,
                    "from_id": 456,
                    "id": 9001,
                    "text": f"/ticketreply {ticket_id} Ответ из поддержки",
                }},
            })

            self.assertTrue(any(peer_id == 123 and "Ответ из поддержки" in text for peer_id, text in sent))
            self.assertTrue(any(peer_id == 456 and "отправлен автору" in text for peer_id, text in sent))
        finally:
            temp_dir.cleanup()


class ChatOnboardingTests(unittest.IsolatedAsyncioTestCase):
    async def test_banned_member_is_removed_when_reinvited(self):
        temp_dir = tempfile.TemporaryDirectory()
        try:
            bot = VKLongPollBot("test-token", 555)
            bot.features.store = CommunityStore(str(Path(temp_dir.name) / "bans.sqlite3"))
            bot.features.store.add_ban(2000000042, 777, 123, "spam")
            removed = []
            async def fake_remove(peer_id, user_id):
                removed.append((peer_id, user_id))
                return True, "removed"
            bot.remove_chat_member = fake_remove
            sent = []
            async def fake_send(peer_id, text):
                sent.append((peer_id, text))
            bot._send_message = fake_send
            await bot._handle_update({
                "type": "message_new",
                "object": {
                    "message": {
                        "peer_id": 2000000042,
                        "from_id": 123,
                        "id": 78,
                        "text": "",
                        "action": {"type": "chat_invite_user", "member_id": 777},
                    }
                },
            })
            self.assertEqual(removed, [(2000000042, 777)])
            self.assertEqual(sent, [])
            self.assertEqual(
                bot.features.store.recent_audit(2000000042)[0]["action"],
                "banned_member_rejected",
            )
        finally:
            temp_dir.cleanup()

    async def test_bot_invite_sends_admin_rights_instructions(self):
        bot = VKLongPollBot("test-token", 555)
        sent = []

        async def fake_send(peer_id, text, keyboard=None):
            sent.append((peer_id, text, keyboard))

        bot._send_message = fake_send
        await bot._handle_update({
            "type": "message_new",
            "object": {
                "message": {
                    "peer_id": 2000000042,
                    "from_id": 123,
                    "id": 77,
                    "text": "",
                    "action": {"type": "chat_invite_user", "member_id": -555},
                }
            },
        })

        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], 2000000042)
        self.assertIn("права администратора", sent[0][1])
        self.assertIsNone(sent[0][2])



class SystemPermissionIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import os
        from unittest.mock import patch

        self.temp_dir = tempfile.TemporaryDirectory()
        self.peer_id = 2000000099
        self.owner_id = 9000
        self.store = CommunityStore(str(Path(self.temp_dir.name) / "permissions.sqlite3"))
        with patch.dict(os.environ, {"ZENTRIX_OWNER_IDS": str(self.owner_id)}, clear=True):
            self.features = VKCommunityFeatures(self.store)
        self.bot = type(
            "NonAdminBot",
            (),
            {"is_chat_admin": staticmethod(self._not_chat_admin)},
        )()
        self.assertTrue(self.features.system_roles.has_permission(self.owner_id, "*"))

    async def asyncTearDown(self):
        self.temp_dir.cleanup()

    async def _not_chat_admin(self, peer_id, user_id):
        return False

    async def test_moderation_manage_does_not_grant_support_appeals_or_audit(self):
        actor_id = 101
        granted, message = self.features.system_roles.grant(
            self.owner_id, actor_id, "senior_moderator"
        )
        self.assertTrue(granted, message)
        ticket_id = self.store.create_ticket(self.peer_id, 202, "Нужна помощь")

        for command, command_peer in (
            ("/appeals", self.peer_id),
            ("/tickets", actor_id),
            ("/audit", self.peer_id),
            (f"/ticketreply {ticket_id} Ответ поддержки", actor_id),
        ):
            with self.subTest(command=command):
                reply = await self.features.handle_message(
                    self.bot, command_peer, actor_id, command, {}
                )
                self.assertIn("Недостаточно прав", reply)

    async def test_support_manage_includes_ticket_view_and_reply(self):
        actor_id = 303
        granted, message = self.features.system_roles.grant(
            self.owner_id, actor_id, "system_admin"
        )
        self.assertTrue(granted, message)
        ticket_id = self.store.create_ticket(self.peer_id, 202, "Вопрос пользователя")

        listing = await self.features.handle_message(
            self.bot, actor_id, actor_id, "/tickets", {}
        )
        self.assertNotIn("Недостаточно прав", listing)

        reply = await self.features.handle_message(
            self.bot, actor_id, actor_id,
            f"/ticketreply {ticket_id} Проверим обращение", {},
        )
        self.assertIn("Ответ сохранён", reply)

    async def test_appeals_and_audit_require_their_own_permissions(self):
        appeals_actor = 404
        audit_actor = 505
        granted, message = self.features.system_roles.grant(
            self.owner_id, appeals_actor, "appeals_moderator"
        )
        self.assertTrue(granted, message)
        granted, message = self.features.system_roles.grant(
            self.owner_id, audit_actor, "auditor"
        )
        self.assertTrue(granted, message)

        appeals = await self.features.handle_message(
            self.bot, self.peer_id, appeals_actor, "/appeals", {}
        )
        self.assertNotIn("Недостаточно прав", appeals)

        audit = await self.features.handle_message(
            self.bot, self.peer_id, audit_actor, "/audit", {}
        )
        self.assertNotIn("Недостаточно прав", audit)


if __name__ == "__main__":
    unittest.main()


class IntegratedPermissionBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.peer_id = 2000000099
        self.store = CommunityStore(str(Path(self.temp_dir.name) / "permissions.sqlite3"))
        self.features = VKCommunityFeatures(self.store)

    async def asyncTearDown(self):
        self.temp_dir.cleanup()

    async def test_warning_mutation_requires_moderation_permission(self):
        class NonAdminBot:
            async def is_chat_admin(self, peer_id, user_id):
                return False
        reply = await self.features.handle_message(
            NonAdminBot(), self.peer_id, 101, "/warn 202 Проверка", {}
        )
        self.assertIn("Недостаточно прав", reply)
        self.assertEqual(self.store.warnings(self.peer_id, 202), [])

    async def test_chat_settings_mutation_requires_permission(self):
        class NonAdminBot:
            async def is_chat_admin(self, peer_id, user_id):
                return False

        for command in ("/setrules Новые правила", "/delrules", "/setnick 202 Проверка", "/delnick 202"):
            reply = await self.features.handle_message(
                NonAdminBot(), self.peer_id, 101, command, {}
            )
            self.assertIn("Недостаточно прав", reply)
        self.assertEqual(self.store.get_chat_rules(self.peer_id), "")
        self.assertIsNone(self.store.get_nickname(self.peer_id, 202))

    async def test_moderation_cannot_target_vk_admin(self):
        class AdminBot:
            async def is_chat_admin(self, peer_id, user_id):
                return True

            async def get_conversation_members(self, peer_id):
                return {"items": [
                    {"member_id": 101, "is_admin": True},
                    {"member_id": 202, "is_admin": True},
                ]}

            async def remove_chat_member(self, peer_id, user_id):
                raise AssertionError("VK admin target must be rejected before removal")

        reply = await self.features.handle_message(
            AdminBot(), self.peer_id, 101, "/kick 202 Проверка", {}
        )
        self.assertIn("владельцу или администратору VK", reply)

    async def test_moderation_cannot_target_member_outside_conversation(self):
        class AdminBot:
            async def is_chat_admin(self, peer_id, user_id):
                return True

            async def get_conversation_members(self, peer_id):
                return {"items": [{"member_id": 101, "is_owner": True}]}

        reply = await self.features.handle_message(
            AdminBot(), self.peer_id, 101, "/warn 999 Проверка", {}
        )
        self.assertIn("не найден в этой беседе", reply.casefold())
        self.assertEqual(self.store.warnings(self.peer_id, 999), [])
