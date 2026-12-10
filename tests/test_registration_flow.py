from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from vk_bot.longpoll import VKLongPollBot


class RegistrationFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.database_path = str(Path(self.temporary.name) / "zentrix.sqlite3")
        self.environment = patch.dict(os.environ, {"DATABASE_PATH": self.database_path})
        self.environment.start()
        self.bot = VKLongPollBot("test-token", 12345)
        self.bot._send_message = AsyncMock()

    async def asyncTearDown(self):
        self.environment.stop()
        self.temporary.cleanup()

    async def send_message(self, peer_id: int, sender_id: int, text: str, message_id: int):
        await self.bot._handle_update(
            {
                "type": "message_new",
                "object": {
                    "message": {
                        "peer_id": peer_id,
                        "from_id": sender_id,
                        "id": message_id,
                        "text": text,
                    }
                },
            }
        )

    async def test_all_bot_managers_share_configured_database_path(self):
        expected_path = Path(self.database_path)
        managers = (
            self.bot.features.store,
            self.bot.features.system_roles,
            self.bot.features.subscriptions,
            self.bot.antiraid,
            self.bot.recruitment,
            self.bot.service_chats,
            self.bot.ceo_admin,
            self.bot.promos,
        )

        self.assertTrue(expected_path.is_file())
        for manager in managers:
            self.assertEqual(Path(manager.path), expected_path)

    async def test_first_conversation_message_prompts_registration(self):
        peer_id = 2_000_000_001
        user_id = 7654321

        await self.send_message(peer_id, user_id, "Привет", 1)

        self.bot._send_message.assert_awaited_once()
        sent_peer, sent_text, keyboard = self.bot._send_message.await_args.args
        self.assertEqual(sent_peer, peer_id)
        self.assertIn("пройдите регистрацию", sent_text.casefold())
        self.assertIn("https://vk.me/club12345", keyboard["buttons"][0][0]["action"]["link"])
        self.assertFalse(self.bot.features.store.is_registered(user_id))
        self.assertIsNone(self.bot.features.store.user_stats(peer_id, user_id))

    async def test_unregistered_private_command_is_not_dispatched(self):
        user_id = 7654322
        handler = AsyncMock(return_value="unexpected command execution")
        self.bot.features.handle_message = handler

        await self.send_message(user_id, user_id, "/ping", 2)

        handler.assert_not_awaited()
        self.bot._send_message.assert_awaited_once()
        self.assertFalse(self.bot.features.store.is_registered(user_id))

    async def test_failed_private_registration_prompt_can_be_retried(self):
        user_id = 7654331
        self.bot._send_message.side_effect = [RuntimeError("VK delivery failed"), None]

        await self.send_message(user_id, user_id, "/ping", 23)

        self.assertFalse(self.bot.features.store.is_registered(user_id))
        with self.bot.features.store._connect() as db:
            prompt = db.execute(
                "SELECT 1 FROM registration_prompts WHERE peer_id=? AND user_id=?",
                (user_id, user_id),
            ).fetchone()
        self.assertIsNone(prompt)

        await self.send_message(user_id, user_id, "/ping", 24)

        self.assertEqual(self.bot._send_message.await_count, 2)
        self.assertIn("необходимо зарегистрироваться", self.bot._send_message.await_args.args[1].casefold())

    async def test_unregistered_private_plain_text_does_not_reach_any_feature(self):
        user_id = 7654329
        feature_handler = AsyncMock(return_value="unexpected")
        recruitment_handler = patch.object(
            self.bot.recruitment, "handle_message", return_value=None
        )

        self.bot.features.handle_message = feature_handler
        with recruitment_handler as recruitment:
            await self.send_message(user_id, user_id, "Просто привет", 20)

        feature_handler.assert_not_awaited()
        recruitment.assert_not_called()
        self.bot._send_message.assert_not_awaited()
        self.assertFalse(self.bot.features.store.is_registered(user_id))

    async def test_registered_user_reaches_conversation_handler(self):
        peer_id = 2_000_000_001
        user_id = 7654325
        self.bot.features.store.register_user(user_id, now=1000)
        handler = AsyncMock(return_value=None)
        self.bot.features.handle_message = handler

        await self.send_message(peer_id, user_id, "Привет", 5)

        handler.assert_awaited_once()
        self.assertEqual(handler.await_args.args[1:4], (peer_id, user_id, "Привет"))

    async def test_registered_member_can_use_public_command_but_not_moderation(self):
        peer_id = 2_000_000_001
        user_id = 7654330
        self.bot.features.store.register_user(user_id, now=1000)
        self.bot.is_chat_admin = AsyncMock(return_value=False)

        await self.send_message(peer_id, user_id, "/ping", 21)
        self.assertTrue(self.bot._send_message.await_count >= 1)
        self.assertIn("связь активна", self.bot._send_message.await_args.args[1].casefold())

        self.bot._send_message.reset_mock()
        await self.send_message(peer_id, user_id, "/ban 7654331 тест", 22)

        self.bot._send_message.assert_awaited_once()
        self.assertIn("недостаточно прав", self.bot._send_message.await_args.args[1].casefold())

    async def test_group_start_does_not_register_and_prompts_private_registration(self):
        peer_id = 2_000_000_001
        user_id = 7654340

        await self.send_message(peer_id, user_id, "/start", 30)

        self.assertFalse(self.bot.features.store.is_registered(user_id))
        self.bot._send_message.assert_awaited_once()
        sent_peer, sent_text, keyboard = self.bot._send_message.await_args.args
        self.assertEqual(sent_peer, peer_id)
        self.assertIn("пройдите регистрацию", sent_text.casefold())
        self.assertEqual(
            keyboard["buttons"][0][0]["action"]["type"],
            "open_link",
        )

    async def test_system_role_does_not_bypass_registration_gate(self):
        peer_id = 2_000_000_001
        user_id = 7654341
        with self.bot.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) "
                "VALUES(?,?,?,?)",
                (user_id, "support_agent", 1, 1000),
            )
        self.assertTrue(
            self.bot.features.system_roles.has_permission(user_id, "support.view")
        )

        handler = AsyncMock(return_value="unexpected privileged command execution")
        self.bot.features.handle_message = handler
        await self.send_message(peer_id, user_id, "/tickets", 31)

        handler.assert_not_awaited()
        self.assertFalse(self.bot.features.store.is_registered(user_id))
        self.bot._send_message.assert_awaited_once()
        self.assertIn(
            "пройдите регистрацию",
            self.bot._send_message.await_args.args[1].casefold(),
        )

    async def test_registration_does_not_grant_global_roles_or_permissions(self):
        user_id = 7654342

        await self.send_message(user_id, user_id, "/start", 32)

        self.assertTrue(self.bot.features.store.is_registered(user_id))
        self.assertEqual(self.bot.features.system_roles.user_roles(user_id), [])
        self.assertFalse(
            self.bot.features.system_roles.has_permission(user_id, "moderation.manage")
        )
        self.assertFalse(
            self.bot.features.system_roles.has_permission(user_id, "support.view")
        )

    async def test_start_in_private_messages_registers_user(self):
        user_id = 7654323

        await self.send_message(user_id, user_id, "/start", 3)

        self.assertTrue(self.bot.features.store.is_registered(user_id))
        self.bot._send_message.assert_awaited_once()
        self.assertIn("регистрация", self.bot._send_message.await_args.args[1].casefold())

    async def test_start_button_text_registers_user(self):
        user_id = 7654324

        await self.send_message(user_id, user_id, "Начать", 4)

        self.assertTrue(self.bot.features.store.is_registered(user_id))
        self.bot._send_message.assert_awaited_once()

    async def test_registration_and_prompt_cooldown_survive_bot_restart(self):
        peer_id = 2_000_000_001
        registered_user = 7654327
        unregistered_user = 7654328

        await self.send_message(registered_user, registered_user, "/start", 8)
        self.assertTrue(self.bot.features.store.is_registered(registered_user))
        with self.bot.features.store._connect() as db:
            registration_before = db.execute(
                "SELECT registered_at, source FROM user_registrations WHERE vk_id=?",
                (registered_user,),
            ).fetchone()

        self.bot._send_message.reset_mock()
        await self.send_message(peer_id, unregistered_user, "Привет", 9)
        self.bot._send_message.assert_awaited_once()
        with self.bot.features.store._connect() as db:
            prompt_before = db.execute(
                "SELECT last_prompt_at FROM registration_prompts WHERE peer_id=? AND user_id=?",
                (peer_id, unregistered_user),
            ).fetchone()

        restarted_bot = VKLongPollBot("test-token", 12345)
        restarted_bot._send_message = AsyncMock()
        await restarted_bot._handle_update(
            {
                "type": "message_new",
                "object": {
                    "message": {
                        "peer_id": peer_id,
                        "from_id": registered_user,
                        "id": 10,
                        "text": "Проверка регистрации",
                    }
                },
            }
        )
        await restarted_bot._handle_update(
            {
                "type": "message_new",
                "object": {
                    "message": {
                        "peer_id": peer_id,
                        "from_id": unregistered_user,
                        "id": 11,
                        "text": "Ещё сообщение",
                    }
                },
            }
        )

        self.assertTrue(restarted_bot.features.store.is_registered(registered_user))
        self.assertFalse(restarted_bot.features.store.is_registered(unregistered_user))
        with restarted_bot.features.store._connect() as db:
            registration_after = db.execute(
                "SELECT registered_at, source FROM user_registrations WHERE vk_id=?",
                (registered_user,),
            ).fetchone()
            prompt_after = db.execute(
                "SELECT last_prompt_at FROM registration_prompts WHERE peer_id=? AND user_id=?",
                (peer_id, unregistered_user),
            ).fetchone()

        self.assertEqual(tuple(registration_after), tuple(registration_before))
        self.assertEqual(tuple(prompt_after), tuple(prompt_before))
        restarted_bot._send_message.assert_not_awaited()

    async def test_failed_conversation_prompt_can_be_retried(self):
        peer_id = 2_000_000_001
        user_id = 7654326
        self.bot._send_message.side_effect = [RuntimeError("VK delivery failed"), None]

        await self.send_message(peer_id, user_id, "Привет", 6)
        self.assertFalse(self.bot.features.store.is_registered(user_id))

        await self.send_message(peer_id, user_id, "Ещё сообщение", 7)

        self.assertEqual(self.bot._send_message.await_count, 2)
        self.assertIn("пройдите регистрацию", self.bot._send_message.await_args.args[1].casefold())


if __name__ == "__main__":
    unittest.main()
