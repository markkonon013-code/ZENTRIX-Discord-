import os
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from vk_bot.features import CommunityStore
from vk_bot.service_chats import ServiceChatRegistry
from vk_bot.system_roles import SystemRoleManager


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'PostgreSQL CI service is not configured')
class PostgreSQLServiceChatRegistryTests(unittest.TestCase):
    def setUp(self):
        self.user_id = 1_600_000_000_000 + (uuid.uuid4().int % 1_000_000_000)
        self.peer_id = 2_000_000_001 + (uuid.uuid4().int % 700_000_000)
        self.environment = patch.dict(os.environ, {'DATABASE_URL': os.environ['TEST_DATABASE_URL']})
        self.environment.start()
        self.path = Path('unused-service-chats.sqlite3')
        self.store = CommunityStore(str(self.path))
        self.roles = SystemRoleManager(self.path)
        self.registry = ServiceChatRegistry(self.path)

    def tearDown(self):
        with self.registry._connect() as db:
            db.execute('DELETE FROM service_chats WHERE peer_id=?', (self.peer_id,))
            db.execute('DELETE FROM staff_stats WHERE vk_id=?', (self.user_id,))
            db.execute('DELETE FROM staff_history WHERE vk_id=?', (self.user_id,))
            db.execute('DELETE FROM system_role_assignments WHERE user_id=?', (self.user_id,))
            db.execute('DELETE FROM users WHERE vk_id=?', (self.user_id,))
        self.environment.stop()

    def test_service_chat_access_and_staff_demotion_are_persistent(self):
        self.store.record_message(self.peer_id, self.user_id)
        with self.roles._connect() as db:
            db.execute('INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)', (self.user_id, 'support_agent', self.user_id, 1.0))
        self.registry.register(self.peer_id, 'ZENTRIX staff', 2, self.user_id)
        self.assertEqual(self.registry.get(self.peer_id)['min_role_level'], 2)
        self.assertEqual(self.registry.staff_access(self.user_id)['rank'], 2)
        with self.registry._connect() as db:
            db.execute('INSERT INTO staff_stats(vk_id,hired_at) VALUES(?,?)', (self.user_id, 123.0))
        self.assertEqual(self.registry.demote_staff(self.user_id, self.user_id, 'integration test'), 1)
        self.assertEqual(self.registry.staff_access(self.user_id)['rank'], 0)
        with self.registry._connect() as db:
            row = db.execute('SELECT status,dismissal_reason FROM staff_stats WHERE vk_id=?', (self.user_id,)).fetchone()
            history = db.execute('SELECT COUNT(*) AS total FROM staff_history WHERE vk_id=?', (self.user_id,)).fetchone()
        self.assertEqual(row['status'], 'dismissed')
        self.assertEqual(row['dismissal_reason'], 'integration test')
        self.assertEqual(history['total'], 1)


if __name__ == '__main__':
    unittest.main()