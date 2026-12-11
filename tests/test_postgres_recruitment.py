import os
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from vk_bot.ceo_admin import CEOAdminStore
from vk_bot.features import CommunityStore
from vk_bot.recruitment import RecruitmentManager
from vk_bot.system_roles import SystemRoleManager


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'PostgreSQL CI service is not configured')
class PostgreSQLRecruitmentTests(unittest.TestCase):
    def setUp(self):
        self.user_id = 1_200_000_000_000 + (uuid.uuid4().int % 1_000_000_000)
        self.actor_id = 1_300_000_000_000 + (uuid.uuid4().int % 1_000_000_000)
        self.post_id = 1_400_000_000_000 + (uuid.uuid4().int % 1_000_000_000)
        self.topic_id = 1_500_000_000_000 + (uuid.uuid4().int % 1_000_000_000)
        self.environment = patch.dict(os.environ, {
            'DATABASE_URL': os.environ['TEST_DATABASE_URL'],
            'RECRUITMENT_CURATORS_PEER_ID': '2000000001',
        })
        self.environment.start()
        self.path = Path('unused-recruitment.sqlite3')
        self.store = CommunityStore(str(self.path))
        self.roles = SystemRoleManager(self.path)
        self.ceo = CEOAdminStore(self.path)
        self.manager = RecruitmentManager(self.path)

    def tearDown(self):
        with self.manager._connect() as db:
            db.execute('DELETE FROM recruitment_candidates WHERE user_id=?', (self.user_id,))
            db.execute('DELETE FROM system_role_assignments WHERE user_id=?', (self.user_id,))
            db.execute('DELETE FROM system_role_assignments WHERE user_id=?', (self.actor_id,))
        self.environment.stop()

    def test_invitation_is_idempotent_and_review_grants_department_role(self):
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(
                lambda _: self.manager.create_invitation(self.user_id, self.topic_id, self.post_id, 'support'),
                range(2),
            ))
        self.assertEqual(results[0][0], results[1][0])
        self.assertEqual(sum(1 for _, created in results if created), 1)
        candidate_id = results[0][0]
        with self.manager._connect() as db:
            db.execute("UPDATE recruitment_candidates SET status='review', age='22', timezone='UTC+3', experience='Test', score=5 WHERE id=?", (candidate_id,))
            db.execute('INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)', (self.actor_id, 'support_lead', self.actor_id, 1.0))
        decision = self.manager.handle_message(
            self.actor_id, 2_000_000_001, f'Принять кандидата #{candidate_id}', self.roles, self.store
        )
        self.assertIn('принят', decision['text'])
        self.assertEqual(decision['notify_user_id'], self.user_id)
        self.assertEqual([role['key'] for role in self.roles.user_roles(self.user_id)], ['support_agent'])


if __name__ == '__main__':
    unittest.main()