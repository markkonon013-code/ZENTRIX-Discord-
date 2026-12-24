import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from vk_bot.economy import EconomyManager, MAX_TRANSACTION_AMOUNT, STARTING_BALANCE
from vk_bot.features import CommunityStore


class EconomyTransactionTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = CommunityStore(str(Path(self.temp_dir.name) / "economy.sqlite3"))
        self.economy = EconomyManager(self.store)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_transfer_moves_balances_and_records_both_sides(self):
        self.economy.ensure_account(101)
        self.economy.ensure_account(202)
        result = self.economy.transfer(101, 202, 250, 9001)
        self.assertEqual(result, {"sender_balance": 1_499_750, "recipient_balance": 1_500_250})
        self.assertEqual(self.economy.history(101)[0]["reason"], "transfer_out")
        self.assertEqual(self.economy.history(202)[0]["reason"], "transfer_in")

    def test_transfer_failure_does_not_partially_update(self):
        self.economy.ensure_account(303)
        self.economy.ensure_account(404)
        self.economy.adjust(1, 303, -1_500_000, "test_empty")
        with self.assertRaisesRegex(ValueError, "Недостаточно средств"):
            self.economy.transfer(303, 404, 1)
        self.assertEqual(self.economy.balance(303), 0)
        self.assertEqual(self.economy.balance(404), 1_500_000)

    def test_transfer_is_idempotent(self):
        self.economy.ensure_account(505)
        self.economy.ensure_account(606)
        self.economy.transfer(505, 606, 100, 7007)
        with self.assertRaisesRegex(ValueError, "уже был обработан"):
            self.economy.transfer(505, 606, 100, 7007)
        self.assertEqual(self.economy.balance(505), 1_499_900)

    def test_reset_records_previous_balance_and_is_idempotent(self):
        self.economy.ensure_account(707)
        self.assertEqual(self.economy.reset_balance(1, 707, 8008), {"previous_balance": 1_500_000, "balance": 0})
        self.assertEqual(self.economy.balance(707), 0)
        self.assertEqual(self.economy.history(707)[0]["reason"], "admin_reset")
        with self.assertRaisesRegex(ValueError, "уже был обработан"):
            self.economy.reset_balance(1, 707, 8008)

    def test_transfer_rejects_self_and_non_positive_amount(self):
        self.economy.ensure_account(808)
        with self.assertRaises(ValueError):
            self.economy.transfer(808, 808, 1)
        with self.assertRaises(ValueError):
            self.economy.transfer(808, 909, 0)

    def test_adjust_enforces_maximum_resulting_balance(self):
        self.economy.ensure_account(909)
        with self.assertRaisesRegex(ValueError, "допустимый лимит"):
            self.economy.adjust(1, 909, MAX_TRANSACTION_AMOUNT, "limit_test")
        self.assertEqual(self.economy.balance(909), STARTING_BALANCE)

    def test_concurrent_adjustments_do_not_lose_updates(self):
        self.economy.ensure_account(1001)

        def grant_one(_):
            self.economy.adjust(1, 1001, 1, "concurrency_test")

        with ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(grant_one, range(40)))

        self.assertEqual(self.economy.balance(1001), STARTING_BALANCE + 40)


if __name__ == "__main__":
    unittest.main()
