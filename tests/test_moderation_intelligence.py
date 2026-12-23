import tempfile
import unittest
from pathlib import Path

from vk_bot.features import CommunityStore, VKCommunityFeatures


class ModerationIntelligenceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = CommunityStore(str(Path(self.temp_dir.name) / "moderation.sqlite3"))
        self.features = VKCommunityFeatures(self.store)
        self.peer_id = 2000000001
        self.staff_id = 900
        self.user_id = 101

    async def asyncTearDown(self):
        self.temp_dir.cleanup()

    def assign_role(self, user_id: int, role_key: str) -> None:
        with self.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) "
                "VALUES(?,?,?,?)",
                (user_id, role_key, self.staff_id, 1000.0),
            )

    async def command(self, text: str, user_id: int | None = None) -> str:
        return await self.features.handle_message(
            object(), self.peer_id, user_id or self.staff_id, text, {}
        )

    def create_appeal(self) -> int:
        warning_id = self.store.add_warning(
            self.peer_id, self.user_id, self.staff_id, "Проверка нарушения"
        )
        return self.store.create_appeal(
            self.peer_id, self.user_id, warning_id, "Прошу пересмотреть решение"
        )

    def flag_user(self, user_id: int | None = None, reason: str = "флуд") -> None:
        self.store.audit(
            self.peer_id, user_id or self.user_id, "automod_flag", None, reason
        )

    async def test_moderator_queue_combines_appeals_and_automod_flags(self):
        self.assign_role(self.staff_id, "moderator")
        appeal_id = self.create_appeal()
        self.flag_user()
        result = await self.command("/modreview queue")
        self.assertIn(f"#{appeal_id}", result)
        self.assertIn("СРАБАТЫВАНИЯ AUTOMOD", result)
        self.assertIn("флуд", result)

    async def test_anti_spam_moderator_can_review_flags_without_appeal_queue(self):
        self.assign_role(self.staff_id, "anti_spam_moderator")
        self.flag_user(reason="повторяющиеся сообщения")
        spam = await self.command("/modreview spam")
        appeals = await self.command("/modreview appeals")
        self.assertIn("повторяющиеся сообщения", spam)
        self.assertIn("Недостаточно прав", appeals)

    async def test_appeals_moderator_can_read_appeals_but_not_automod_queue(self):
        self.assign_role(self.staff_id, "appeals_moderator")
        appeal_id = self.create_appeal()
        appeals = await self.command("/modreview appeals")
        spam = await self.command("/modreview spam")
        self.assertIn(f"#{appeal_id}", appeals)
        self.assertIn("Недостаточно прав", spam)

    async def test_member_report_is_scoped_to_current_conversation(self):
        self.assign_role(self.staff_id, "moderator")
        self.store.add_warning(self.peer_id, self.user_id, self.staff_id, "Флуд")
        self.store.add_ban(self.peer_id, self.user_id, self.staff_id, "Повторные нарушения")
        self.flag_user(reason="ссылка")
        report = await self.command(f"/modreview member {self.user_id}")
        self.assertIn("Флуд", report)
        self.assertIn("Повторные нарушения", report)
        self.assertNotIn("ссылка", report)

    async def test_stats_and_workload_require_management_or_analytics(self):
        self.assign_role(self.staff_id, "moderator")
        denied = await self.command("/modreview stats")
        self.assertIn("Недостаточно прав", denied)

        self.assign_role(901, "analyst")
        self.store.add_warning(self.peer_id, self.user_id, 901, "Флуд")
        self.store.audit(self.peer_id, 901, "member_banned", self.user_id, "Спам")
        stats = await self.command("/modreview stats", user_id=901)
        workload = await self.command("/modreview workload", user_id=901)
        self.assertIn("Новые предупреждения: 1", stats)
        self.assertIn("member_banned: 1", workload)

    async def test_unassigned_user_cannot_access_moderation_intelligence(self):
        result = await self.command("/modreview queue", user_id=777)
        self.assertIn("Недостаточно прав", result)


if __name__ == "__main__":
    unittest.main()
