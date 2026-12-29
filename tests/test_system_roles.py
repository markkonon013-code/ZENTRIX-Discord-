import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vk_bot.system_roles import ROLE_DEFINITIONS, SystemRoleManager


class SystemRoleManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = Path(self.temp_dir.name) / "roles.sqlite3"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_catalog_contains_56_roles(self):
        self.assertEqual(len(ROLE_DEFINITIONS), 56)

    def test_catalog_matches_canonical_departments_and_rank_codes(self):
        from vk_bot.system_roles import ROLE_GROUPS, ROLE_GROUP_CODES

        expected = {
            "Руководство": ("LEAD", 8),
            "Модерация": ("MOD", 8),
            "Поддержка": ("SUP", 8),
            "Технический отдел": ("TECH", 8),
            "Сообщество": ("COMM", 8),
            "Контроль бесед": ("CHAT", 8),
            "Специальные статусы": ("SPEC", 8),
        }
        self.assertEqual(set(ROLE_GROUPS), set(expected))
        for department, (code, count) in expected.items():
            self.assertEqual(ROLE_GROUP_CODES[department], code)
            self.assertEqual(len(ROLE_GROUPS[department]), count)

        self.assertEqual(len({role["rank_code"] for role in ROLE_DEFINITIONS.values()}), 56)
        self.assertEqual(ROLE_DEFINITIONS["developer"]["name"], "Основатель")
        self.assertEqual(ROLE_DEFINITIONS["developer"]["permissions"], ("*",))
        self.assertEqual(ROLE_DEFINITIONS["system_director"]["name"], "Директор системы")
        self.assertEqual(ROLE_DEFINITIONS["backend_developer"]["name"], "Главный разработчик")

    def test_owner_ids_are_bootstrapped_as_developers(self):
        with patch.dict(os.environ, {"ZENTRIX_OWNER_IDS": "1001,1002"}, clear=True):
            manager = SystemRoleManager(self.database)
        self.assertTrue(manager.has_permission(1001, "anything"))
        self.assertTrue(manager.can_manage_roles(1002))

    def test_legacy_owner_ids_are_bootstrapped_as_developers(self):
        with patch.dict(os.environ, {"OWNER_IDS": "9001,9002"}, clear=True):
            manager = SystemRoleManager(self.database)
        self.assertTrue(manager.has_permission(9001, "anything"))
        self.assertTrue(manager.can_manage_roles(9002))

    def test_system_admin_can_assign_regular_role(self):
        with patch.dict(os.environ, {"ZENTRIX_OWNER_IDS": "1001"}, clear=True):
            manager = SystemRoleManager(self.database)
        granted, message = manager.grant(1001, 2002, "support_agent")
        self.assertTrue(granted, message)
        self.assertTrue(manager.has_permission(2002, "support.reply"))
        self.assertFalse(manager.has_permission(2002, "moderation.manage"))

    def test_privileged_roles_are_developer_only(self):
        with patch.dict(os.environ, {"ZENTRIX_OWNER_IDS": "1001"}):
            manager = SystemRoleManager(self.database)
        manager.grant(1001, 2002, "system_admin")
        granted, message = manager.grant(2002, 3003, "developer")
        self.assertFalse(granted)
        self.assertIn("только разработчик", message)

    def test_manager_cannot_delegate_permissions_they_do_not_have(self):
        with patch.dict(os.environ, {"ZENTRIX_OWNER_IDS": "1001"}):
            manager = SystemRoleManager(self.database)
        granted, message = manager.grant(1001, 2002, "system_admin")
        self.assertTrue(granted, message)

        granted, message = manager.grant(2002, 3003, "security_director")
        self.assertFalse(granted)
        self.assertIn("выше ваших собственных", message)

        granted, message = manager.grant(1001, 3003, "security_director")
        self.assertTrue(granted, message)
        revoked, message = manager.revoke(2002, 3003, "security_director")
        self.assertFalse(revoked)
        self.assertIn("выше ваших собственных", message)

    def test_manager_can_delegate_subset_of_their_permissions(self):
        with patch.dict(os.environ, {"ZENTRIX_OWNER_IDS": "1001"}):
            manager = SystemRoleManager(self.database)
        granted, message = manager.grant(1001, 2002, "system_admin")
        self.assertTrue(granted, message)
        granted, message = manager.grant(2002, 3003, "support_agent")
        self.assertTrue(granted, message)
        self.assertTrue(manager.has_permission(3003, "support.reply"))

        granted, message = manager.grant(2002, 3004, "moderator")
        self.assertTrue(granted, message)
        self.assertTrue(manager.has_permission(3004, "moderation.review"))

    def test_role_can_be_revoked(self):
        with patch.dict(os.environ, {"ZENTRIX_OWNER_IDS": "1001"}):
            manager = SystemRoleManager(self.database)
        manager.grant(1001, 2002, "analyst")
        revoked, _ = manager.revoke(1001, 2002, "analyst")
        self.assertTrue(revoked)
        self.assertFalse(manager.has_permission(2002, "analytics.view"))


if __name__ == "__main__":
    unittest.main()
