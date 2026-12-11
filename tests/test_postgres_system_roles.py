import os
import unittest
import uuid
from unittest.mock import patch

from vk_bot.system_roles import SystemRoleManager


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "PostgreSQL CI service is not configured")
class PostgreSQLSystemRoleTests(unittest.TestCase):
    def test_role_bootstrap_grant_revoke_and_permission_checks(self):
        owner_id = 10**12 + (uuid.uuid4().int % 10**9)
        moderator_id = owner_id + 1
        with patch.dict(
            os.environ,
            {
                "DATABASE_URL": os.environ["TEST_DATABASE_URL"],
                "ZENTRIX_OWNER_IDS": str(owner_id),
            },
        ):
            manager = SystemRoleManager("unused/local/path.sqlite3")
            self.assertTrue(manager.has_permission(owner_id, "arbitrary.permission"))

            granted, message = manager.grant(owner_id, moderator_id, "support_agent")
            self.assertTrue(granted, message)
            self.assertTrue(manager.has_permission(moderator_id, "support.reply"))
            self.assertFalse(manager.has_permission(moderator_id, "moderation.manage"))

            duplicate, message = manager.grant(owner_id, moderator_id, "support_agent")
            self.assertFalse(duplicate)
            self.assertIn("уже есть", message)

            revoked, message = manager.revoke(owner_id, moderator_id, "support_agent")
            self.assertTrue(revoked, message)
            self.assertFalse(manager.has_permission(moderator_id, "support.reply"))


if __name__ == "__main__":
    unittest.main()
