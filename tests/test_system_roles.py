import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vk_bot.system_roles import ROLE_DEFINITIONS, ROLE_GROUPS, SystemRoleManager


class SystemRoleManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = Path(self.temp_dir.name) / "roles.sqlite3"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_catalog_contains_56_roles(self):
        self.assertEqual(len(ROLE_DEFINITIONS), 56)

    def test_owner_ids_are_bootstrapped_as_developers(self):
        with patch.dict(os.environ, {"ZENTRIX_OWNER_IDS": "1001,1002"}):
            manager = SystemRoleManager(self.database)
        self.assertTrue(manager.has_permission(1001, "anything"))
        self.assertTrue(manager.can_manage_roles(1002))

    def test_system_admin_can_assign_regular_role(self):
        with patch.dict(os.environ, {"ZENTRIX_OWNER_IDS": "1001"}):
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

    def test_frontline_support_roles_can_view_ticket_history(self):
        roles = {role[0]: set(role[3]) for group in ROLE_GROUPS.values() for role in group}
        self.assertIn("support.view", roles["junior_support"])
        self.assertIn("support.reply", roles["junior_support"])
        self.assertIn("support.view", roles["user_relations"])

    def test_role_can_be_revoked(self):
        with patch.dict(os.environ, {"ZENTRIX_OWNER_IDS": "1001"}):
            manager = SystemRoleManager(self.database)
        manager.grant(1001, 2002, "analyst")
        revoked, _ = manager.revoke(1001, 2002, "analyst")
        self.assertTrue(revoked)
        self.assertFalse(manager.has_permission(2002, "analytics.view"))


if __name__ == "__main__":
    unittest.main()
