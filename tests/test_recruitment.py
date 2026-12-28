import json
import os
import tempfile
import unittest
from pathlib import Path

from vk_bot.features import CommunityStore
from vk_bot.ceo_admin import CEOAdminStore
from vk_bot.recruitment import RecruitmentManager
from vk_bot.system_roles import SystemRoleManager


class RecruitmentManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "recruitment.sqlite3"
        self.store = CommunityStore(str(self.db_path))
        self.roles = SystemRoleManager(self.db_path)
        self.manager = RecruitmentManager(self.db_path)

    def tearDown(self):
        os.environ.pop("RECRUITMENT_CURATORS_PEER_ID", None)
        self.temp_dir.cleanup()

    def test_invitation_is_idempotent_and_retry_reuses_pending_candidate(self):
        candidate_id, created = self.manager.create_invitation(101, 55, 900, "support")
        self.assertTrue(created)
        duplicate_id, duplicate_created = self.manager.create_invitation(101, 55, 900, "support")
        self.assertEqual(duplicate_id, candidate_id)
        self.assertFalse(duplicate_created)

        retry_id, retry_created = self.manager.create_invitation(101, 55, 901, "support")
        self.assertEqual(retry_id, candidate_id)
        self.assertTrue(retry_created)

    def test_private_fsm_collects_profile_and_routes_passed_test(self):
        candidate_id, _ = self.manager.create_invitation(101, 55, 900, "support")
        result = self.manager.handle_message(
            101, 101, f"Начать регистрацию {candidate_id}", self.roles, self.store
        )
        self.assertIn("возраст", result["text"].lower())

        result = self.manager.handle_message(101, 101, "22", self.roles, self.store)
        self.assertIn("часовой пояс", result["text"].lower())
        result = self.manager.handle_message(101, 101, "UTC+3", self.roles, self.store)
        self.assertIn("опыт", result["text"].lower())
        result = self.manager.handle_message(101, 101, "Помогал с модерацией сообщества", self.roles, self.store)
        self.assertIn("Вопрос 1/5", result["text"])

        answers = [2, 1, 3, 1, 2]
        for answer in answers:
            result = self.manager.handle_message(
                101, 101, f"{answer}.", self.roles, self.store
            )
        self.assertTrue(result["notify_curators"])
        self.assertEqual(result["candidate_id"], candidate_id)
        candidate = self.manager.candidate(candidate_id)
        self.assertEqual(candidate["status"], "review")
        self.assertEqual(candidate["score"], 5)

    def test_curator_decision_requires_department_permission_and_is_single_use(self):
        candidate_id, _ = self.manager.create_invitation(101, 55, 900, "support")
        with self.manager._connect() as db:
            db.execute(
                "UPDATE recruitment_candidates SET status='review',age='22',timezone='UTC+3',"
                "experience='Опыт',score=5 WHERE id=?",
                (candidate_id,),
            )

        os.environ["RECRUITMENT_CURATORS_PEER_ID"] = "2000000001"
        denied = self.manager.handle_message(
            202, 2000000001, f"Принять кандидата #{candidate_id}", self.roles, self.store
        )
        self.assertIn("Недостаточно прав", denied["text"])

        with self.roles._connect() as db:
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) "
                "VALUES(202,'support_lead',202,1)"
            )
        accepted = self.manager.handle_message(
            202, 2000000001, f"Принять кандидата #{candidate_id}", self.roles, self.store
        )
        self.assertIn("принят", accepted["text"])
        self.assertEqual(accepted["notify_user_id"], 101)
        self.assertEqual(
            [role["key"] for role in self.roles.user_roles(101)],
            ["support_agent"],
        )

        repeated = self.manager.handle_message(
            202, 2000000001, f"Принять кандидата #{candidate_id}", self.roles, self.store
        )
        self.assertIn("уже рассмотрена", repeated["text"])

    def test_department_curator_can_review_without_global_role(self):
        candidate_id, _ = self.manager.create_invitation(101, 55, 900, "support")
        with self.manager._connect() as db:
            db.execute(
                "UPDATE recruitment_candidates SET status='review',age='22',timezone='UTC+3',"
                "experience='Опыт',score=5 WHERE id=?",
                (candidate_id,),
            )
        CEOAdminStore(self.db_path).set_curator(202, "support", 999)
        os.environ["RECRUITMENT_CURATORS_PEER_ID"] = "2000000001"
        accepted = self.manager.handle_message(
            202, 2000000001, f"Принять кандидата #{candidate_id}", self.roles, self.store
        )
        self.assertIn("принят", accepted["text"])
        self.assertEqual(accepted["notify_user_id"], 101)

    def test_review_queue_is_scoped_to_authorized_department(self):
        support_id, _ = self.manager.create_invitation(101, 55, 900, "support")
        chats_id, _ = self.manager.create_invitation(303, 56, 901, "chats")
        with self.manager._connect() as db:
            db.execute(
                "UPDATE recruitment_candidates SET status='review',score=5 WHERE id IN (?,?)",
                (support_id, chats_id),
            )

        denied = self.manager.handle_message(202, 202, "/recruitment queue", self.roles, self.store)
        self.assertIn("Недостаточно прав", denied["text"])

        CEOAdminStore(self.db_path).set_curator(202, "support", 999)
        scoped = self.manager.handle_message(202, 202, "/recruitment queue", self.roles, self.store)
        self.assertIn(f"#{support_id}", scoped["text"])
        self.assertNotIn(f"#{chats_id}", scoped["text"])

        alias = self.manager.handle_message(202, 202, "/applications queue", self.roles, self.store)
        self.assertEqual(alias["text"], scoped["text"])

    def test_review_card_shows_answers_and_is_permission_scoped(self):
        candidate_id, _ = self.manager.create_invitation(101, 55, 900, "support")
        answers = [1, 0, 2, 0, 1]
        with self.manager._connect() as db:
            db.execute(
                "UPDATE recruitment_candidates SET status='review',age='22',timezone='UTC+3',"
                "experience='Опыт поддержки',score=5,answers_json=? WHERE id=?",
                (json.dumps(answers), candidate_id),
            )

        denied = self.manager.handle_message(
            303, 303, f"/recruitment view {candidate_id}", self.roles, self.store
        )
        self.assertIn("Недостаточно прав", denied["text"])

        CEOAdminStore(self.db_path).set_curator(202, "support", 999)
        os.environ["RECRUITMENT_CURATORS_PEER_ID"] = "2000000001"
        card = self.manager.handle_message(
            202, 2000000001, f"/recruitment view #{candidate_id}", self.roles, self.store
        )
        self.assertIn("КАРТОЧКА КАНДИДАТА", card["text"])
        self.assertIn("Уточнить шаги воспроизведения", card["text"])
        self.assertIn("ОТВЕТЫ НА ТЕСТ", card["text"])
        self.assertEqual(card["keyboard"]["buttons"][0][0]["action"]["label"],
                         f"Принять кандидата #{candidate_id}")

        self.store.audit(0, 202, "recruitment_accepted", 101,
                         f"candidate={candidate_id};department=support")
        with self.manager._connect() as db:
            db.execute(
                "UPDATE recruitment_candidates SET status='accepted',reviewed_by=202,reviewed_at=? WHERE id=?",
                (1_800_000_000, candidate_id),
            )
        decided = self.manager.handle_message(
            202, 202, f"/applications view {candidate_id}", self.roles, self.store
        )
        self.assertIn("ИСТОРИЯ РЕШЕНИЙ", decided["text"])
        self.assertIn("Одобрение", decided["text"])
        self.assertIsNone(decided["keyboard"])

    def test_fsm_does_not_advance_from_public_chat(self):
        candidate_id, _ = self.manager.create_invitation(101, 55, 900, "chats")
        result = self.manager.handle_message(
            101, 2000000001, f"Начать регистрацию {candidate_id}", self.roles, self.store
        )
        self.assertIsNone(result)
        self.assertEqual(self.manager.candidate(candidate_id)["status"], "invited")


if __name__ == "__main__":
    unittest.main()
