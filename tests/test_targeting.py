import unittest

from vk_bot.targeting import (
    parse_target_reference,
    rebuild_command,
    target_argument_index,
)


class TargetReferenceTests(unittest.TestCase):
    def test_numeric_and_vk_mentions(self):
        self.assertEqual(parse_target_reference("123456"), ("id", "123456"))
        self.assertEqual(parse_target_reference("@id123456"), ("id", "123456"))
        self.assertEqual(parse_target_reference("[id123456|Имя]"), ("id", "123456"))
        self.assertEqual(parse_target_reference("https://vk.com/id123456"), ("id", "123456"))

    def test_screen_name_references(self):
        self.assertEqual(parse_target_reference("@some_user"), ("screen_name", "some_user"))
        self.assertEqual(parse_target_reference("vk.com/some_user"), ("screen_name", "some_user"))

    def test_invalid_reference_is_not_guessed(self):
        self.assertIsNone(parse_target_reference("@club123"))
        self.assertIsNone(parse_target_reference("неизвестно"))

    def test_target_positions_cover_user_management_commands(self):
        self.assertEqual(target_argument_index("givevip", ["2", "30"]), 0)
        self.assertEqual(target_argument_index("demoteall", ["причина"]), 0)
        self.assertEqual(target_argument_index("gblacklist", ["add", "123"]), 1)
        self.assertEqual(target_argument_index("role", ["set", "123", "moderator"]), 1)
        self.assertEqual(target_argument_index("sysrole", ["grant", "123", "support_agent"]), 1)
        self.assertIsNone(target_argument_index("role", ["create", "helper"]))

    def test_rebuild_preserves_quoted_reason(self):
        self.assertEqual(
            rebuild_command("demoteall", ["123", "грубое нарушение"], "!"),
            "!demoteall 123 'грубое нарушение'",
        )


if __name__ == "__main__":
    unittest.main()
