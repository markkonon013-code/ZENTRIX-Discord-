import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from vk_bot.longpoll import VKLongPollBot
from vk_bot.features import VKCommunityFeatures
from vk_bot.targeting import (
    parse_target_reference,
    rebuild_command,
    target_argument_index,
)


class TargetReferenceTests(unittest.IsolatedAsyncioTestCase):
    def test_numeric_and_vk_mentions(self):
        self.assertEqual(parse_target_reference("123456"), ("id", "123456"))
        self.assertEqual(parse_target_reference("@id123456"), ("id", "123456"))
        self.assertEqual(parse_target_reference("[id123456|Имя]"), ("id", "123456"))
        self.assertEqual(parse_target_reference("https://vk.com/id123456"), ("id", "123456"))

    def test_screen_name_references(self):
        self.assertEqual(parse_target_reference("@some_user"), ("screen_name", "some_user"))
        self.assertEqual(parse_target_reference("vk.com/some_user"), ("screen_name", "some_user"))

    def test_invalid_reference_is_not_guessed(self):
        self.assertIsNone(parse_target_reference("[club123|Сообщество]"))
        self.assertIsNone(parse_target_reference("неизвестно"))

    def test_target_positions_cover_user_management_commands(self):
        self.assertEqual(target_argument_index("givevip", ["2", "30"]), 0)
        self.assertEqual(target_argument_index("notify", ["Поздравление", "текст"]), 0)
        self.assertEqual(target_argument_index("givemoney", ["100", "5000"]), 0)
        self.assertEqual(target_argument_index("giverubles", ["100", "25"]), 0)
        self.assertEqual(target_argument_index("demoteall", ["причина"]), 0)
        self.assertEqual(target_argument_index("gblacklist", ["add", "123"]), 1)
        self.assertEqual(target_argument_index("role", ["set", "123", "moderator"]), 1)
        self.assertEqual(target_argument_index("sysrole", ["grant", "123", "support_agent"]), 1)
        self.assertIsNone(target_argument_index("role", ["create", "helper"]))

    async def test_reply_target_is_inserted_before_command_options(self):
        bot = VKLongPollBot.__new__(VKLongPollBot)
        bot.features = SimpleNamespace(
            store=SimpleNamespace(command_prefix=lambda _peer_id: None),
            parse_command=VKCommunityFeatures.parse_command,
        )
        bot._api = AsyncMock()
        normalized, error = await bot._normalize_target_command(
            "/givevip 2 30", {"reply_message": {"from_id": 7654321}}, 2000000001
        )
        self.assertIsNone(error)
        self.assertEqual(normalized, "/givevip 7654321 2 30")
        bot._api.assert_not_awaited()

    async def test_reply_target_is_inserted_for_currency_grants(self):
        bot = VKLongPollBot.__new__(VKLongPollBot)
        bot.features = SimpleNamespace(
            store=SimpleNamespace(command_prefix=lambda _peer_id: None),
            parse_command=VKCommunityFeatures.parse_command,
        )
        bot._api = AsyncMock()
        normalized, error = await bot._normalize_target_command(
            "/givemoney 5000", {"reply_message": {"from_id": 7654321}}, 7654321
        )
        self.assertIsNone(error)
        self.assertEqual(normalized, "/givemoney 7654321 5000")

    async def test_reply_target_supports_role_subcommand_position(self):
        bot = VKLongPollBot.__new__(VKLongPollBot)
        bot.features = SimpleNamespace(
            store=SimpleNamespace(command_prefix=lambda _peer_id: None),
            parse_command=VKCommunityFeatures.parse_command,
        )
        bot._api = AsyncMock()
        normalized, error = await bot._normalize_target_command(
            "/role set moderator", {"reply_message": {"from_id": 7654321}}, 2000000001
        )
        self.assertIsNone(error)
        self.assertEqual(normalized, "/role set 7654321 moderator")

    async def test_vk_mention_markup_with_spaces_is_normalized(self):
        bot = VKLongPollBot.__new__(VKLongPollBot)
        bot.features = SimpleNamespace(
            store=SimpleNamespace(command_prefix=lambda _peer_id: None),
            parse_command=VKCommunityFeatures.parse_command,
        )
        bot._api = AsyncMock()
        normalized, error = await bot._normalize_target_command(
            "/demoteall [id7654321|Имя Фамилия] причина", {}, 7654321
        )
        self.assertIsNone(error)
        self.assertEqual(normalized, "/demoteall 7654321 причина")
        bot._api.assert_not_awaited()

    async def test_screen_name_is_resolved_to_numeric_vk_id(self):
        bot = VKLongPollBot.__new__(VKLongPollBot)
        bot.features = SimpleNamespace(
            store=SimpleNamespace(command_prefix=lambda _peer_id: None),
            parse_command=VKCommunityFeatures.parse_command,
        )
        bot._api = AsyncMock(return_value=[{"id": 987654, "first_name": "Test"}])
        normalized, error = await bot._normalize_target_command(
            "/demoteall @some_user причина", {}, 7654321
        )
        self.assertIsNone(error)
        self.assertEqual(normalized, "/demoteall 987654 причина")
        bot._api.assert_awaited_once_with("users.get", user_ids="some_user")

    def test_rebuild_preserves_quoted_reason(self):
        self.assertEqual(
            rebuild_command("demoteall", ["123", "грубое нарушение"], "!"),
            "!demoteall 123 'грубое нарушение'",
        )


if __name__ == "__main__":
    unittest.main()
