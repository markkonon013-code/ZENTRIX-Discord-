from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from vk_bot.antinuke import AntiNukeGuard
from vk_bot.backup import BackupManager
from vk_bot.economy import EconomyManager, STARTING_BALANCE
from vk_bot.features import CommunityStore
from vk_bot.giveaways import GiveawayManager
from vk_bot.notifications import NotificationCenter


class EconomySubsystemTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.store = CommunityStore(str(Path(self.temp.name) / "economy.sqlite3"))
        self.economy = EconomyManager(self.store)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_new_account_starts_with_fixed_balance(self) -> None:
        account = self.economy.ensure_account(101)
        self.assertEqual(account["balance"], STARTING_BALANCE)
        history = self.economy.history(101)
        self.assertEqual(history[0]["reason"], "registration_bonus")
        self.assertEqual(history[0]["amount"], STARTING_BALANCE)

    def test_adjust_is_persistent_and_validates_negative_balance(self) -> None:
        granted = self.economy.adjust(1, 101, 25000, "admin_grant")
        self.assertEqual(granted["balance"], STARTING_BALANCE + 25000)
        history = self.economy.history(101)
        self.assertIn("admin_grant", [item["reason"] for item in history])
        with self.assertRaises(ValueError):
            self.economy.adjust(1, 101, -(STARTING_BALANCE + 25001), "penalty")

    def test_reference_id_prevents_duplicate_adjustment(self) -> None:
        self.economy.adjust(1, 101, 5000, "giveaway_prize", reference_id=77)
        with self.assertRaises(ValueError):
            self.economy.adjust(1, 101, 5000, "giveaway_prize", reference_id=77)
        self.assertEqual(self.economy.balance(101), STARTING_BALANCE + 5000)


class EconomyCommandAccessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.store = CommunityStore(str(Path(self.temp.name) / "economy-command.sqlite3"))
        from vk_bot.features import VKCommunityFeatures

        self.features = VKCommunityFeatures(self.store)

    async def asyncTearDown(self) -> None:
        self.temp.cleanup()

    async def test_admin_adjustment_requires_permission_and_is_message_idempotent(self) -> None:
        self.features.system_roles.has_permission = Mock(return_value=False)
        with patch.dict("os.environ", {"OWNER_IDS": "", "ZENTRIX_OWNER_IDS": ""}):
            denied = await self.features.handle_message(
                object(), 101, 101, "/givemoney 202 5000", {"id": 9001}
            )
            self.assertIn("доступно только администраторам", denied)

            self.features.system_roles.has_permission = Mock(
                side_effect=lambda _user, permission: permission == "economy.manage"
            )
            granted = await self.features.handle_message(
                object(), 101, 101, "/givemoney 202 5000", {"id": 9001}
            )
            self.assertIn("5000", granted.replace(" ", ""))
            duplicate = await self.features.handle_message(
                object(), 101, 101, "/givemoney 202 5000", {"id": 9001}
            )
            self.assertIn("уже выполнена", duplicate)

        self.assertEqual(self.features.economy.balance(202), STARTING_BALANCE + 5000)

    async def test_pay_uses_conversation_scoped_idempotency_key(self) -> None:
        from types import SimpleNamespace

        for user_id in (101, 202, 303):
            self.store.register_user(user_id)

        sent_messages = []

        async def send_message(peer_id: int, text: str) -> None:
            sent_messages.append((peer_id, text))

        bot = SimpleNamespace(_send_message=send_message)
        first = await self.features.handle_message(
            bot, 101, 101, "/pay 303 100", {"conversation_message_id": 1}
        )
        second = await self.features.handle_message(
            bot, 202, 202, "/pay 303 200", {"conversation_message_id": 1}
        )
        duplicate = await self.features.handle_message(
            bot, 101, 101, "/pay 303 100", {"conversation_message_id": 1}
        )

        self.assertIn("Перевод выполнен", first)
        self.assertIn("Перевод выполнен", second)
        self.assertIn("уже был обработан", duplicate)
        self.assertEqual(self.features.economy.balance(101), STARTING_BALANCE - 100)
        self.assertEqual(self.features.economy.balance(202), STARTING_BALANCE - 200)
        self.assertEqual(self.features.economy.balance(303), STARTING_BALANCE + 300)
        self.assertEqual(len(sent_messages), 4)

    async def test_economy_notification_stays_pending_when_vk_delivery_fails(self) -> None:
        from types import SimpleNamespace

        async def fail_delivery(peer_id: int, text: str) -> None:
            raise RuntimeError("VK delivery unavailable")

        bot = SimpleNamespace(_send_message=fail_delivery)
        await self.features._notify_economy_user(
            bot, 202, "✦ Перевод получен", "Зачислено: +100 ZT.", "economy_transfer_in"
        )

        pending = self.features.notifications.pending(user_id=202)
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["kind"], "economy_transfer_in")
        self.assertIn("+100 ZT", pending[0]["body"])

    async def test_economy_notification_is_marked_delivered_after_vk_accepts(self) -> None:
        from types import SimpleNamespace

        delivered = []

        async def accept_delivery(peer_id: int, text: str) -> None:
            delivered.append((peer_id, text))

        bot = SimpleNamespace(_send_message=accept_delivery)
        await self.features._notify_economy_user(
            bot, 202, "✦ Перевод получен", "Зачислено: +100 ZT.", "economy_transfer_in"
        )

        self.assertEqual(len(delivered), 1)
        self.assertEqual(delivered[0][0], 202)
        self.assertEqual(self.features.notifications.pending(user_id=202), [])


class AntiNukeSubsystemTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.store = CommunityStore(str(Path(self.temp.name) / "antinuke.sqlite3"))
        self.guard = AntiNukeGuard(self.store)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_threshold_and_window_configuration(self) -> None:
        state = self.guard.configure(2000000001, threshold=3, window_seconds=30)
        self.assertEqual(state["threshold"], 3)
        self.assertFalse(self.guard.record_action(2000000001, 101, "kick", now=100)["triggered"])
        self.assertFalse(self.guard.record_action(2000000001, 101, "kick", now=101)["triggered"])
        triggered = self.guard.record_action(2000000001, 101, "kick", now=102)
        self.assertTrue(triggered["triggered"])

    def test_disabled_guard_does_not_trigger(self) -> None:
        self.guard.configure(2000000001, enabled=False)
        result = self.guard.record_action(2000000001, 101, "kick")
        self.assertFalse(result["triggered"])


class NotificationSubsystemTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.store = CommunityStore(str(Path(self.temp.name) / "notifications.sqlite3"))
        self.notifications = NotificationCenter(self.store)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_notification_lifecycle(self) -> None:
        notification_id = self.notifications.add(
            title="Обслуживание",
            body="ZENTRIX временно обновляется.",
            kind="system",
            user_id=101,
        )
        pending = self.notifications.pending(user_id=101)
        self.assertEqual(pending[0]["id"], notification_id)
        self.assertTrue(self.notifications.mark_delivered(notification_id))
        self.assertFalse(self.notifications.mark_delivered(notification_id))
        self.assertEqual(self.notifications.pending(user_id=101), [])


class BackupSubsystemTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.store = CommunityStore(str(Path(self.temp.name) / "backup.sqlite3"))
        self.backups = BackupManager(self.store, Path(self.temp.name) / "backups")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_snapshot_is_created_and_integrity_checked(self) -> None:
        snapshot = self.backups.create_snapshot()
        verification = self.backups.verify_snapshot(snapshot["path"])
        self.assertEqual(verification["integrity"], "ok")
        self.assertGreaterEqual(verification["tables"], 1)
        self.assertEqual(len(self.backups.list_snapshots()), 1)

    def test_invalid_snapshot_is_rejected(self) -> None:
        invalid = Path(self.temp.name) / "not-a-backup.sqlite3"
        invalid.write_text("not a database", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            self.backups.verify_snapshot(invalid)


class GiveawayPrizeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.store = CommunityStore(str(Path(self.temp.name) / "giveaway.sqlite3"))
        self.giveaways = GiveawayManager(self.store)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_prize_is_paid_once_and_second_finish_is_rejected(self) -> None:
        giveaway_id = self.giveaways.start_giveaway(-123, 456, 25000, 900)
        self.assertTrue(self.giveaways.register_entry(giveaway_id, 101, 7001))
        result = self.giveaways.finish_giveaway(giveaway_id, 101)
        self.assertEqual(result["winner_id"], 101)
        with self.store._connect() as db:
            balance = db.execute(
                "SELECT balance FROM game_accounts WHERE vk_id=?", (101,)
            ).fetchone()["balance"]
            transaction_count = db.execute(
                "SELECT COUNT(*) AS total FROM game_transactions "
                "WHERE vk_id=? AND reason='giveaway_prize' AND reference_id=?",
                (101, giveaway_id),
            ).fetchone()["total"]
        self.assertEqual(balance, STARTING_BALANCE + 25000)
        self.assertEqual(transaction_count, 1)
        with self.assertRaises(ValueError):
            self.giveaways.finish_giveaway(giveaway_id, 101)


if __name__ == "__main__":
    unittest.main()
