import os
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from vk_bot.economy import EconomyManager, OIL_RIG_PRICE, WORK_COOLDOWN


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "PostgreSQL CI service is not configured")
class PostgreSQLEconomyTests(unittest.TestCase):
    def setUp(self):
        self.vk_id = 1_000_000_000 + (uuid.uuid4().int % 800_000_000)
        self.environment = patch.dict(
            os.environ,
            {"DATABASE_URL": os.environ["TEST_DATABASE_URL"]},
        )
        self.environment.start()
        self.economy = EconomyManager()

    def tearDown(self):
        with self.economy._connect() as db:
            db.execute("DELETE FROM economy_transactions WHERE vk_id=?", (self.vk_id,))
            db.execute("DELETE FROM economy_vehicles WHERE owner_vk_id=?", (self.vk_id,))
            db.execute("DELETE FROM economy_businesses WHERE owner_vk_id=?", (self.vk_id,))
            db.execute("DELETE FROM economy_oil_rigs WHERE owner_vk_id=?", (self.vk_id,))
            db.execute("DELETE FROM economy_accounts WHERE vk_id=?", (self.vk_id,))
        self.environment.stop()

    def test_account_work_cooldown_and_persistence(self):
        self.assertEqual(self.economy.profile(self.vk_id, now=1000)["balance"], 1_000_000)
        first = self.economy.work(self.vk_id, now=1000)
        blocked = self.economy.work(self.vk_id, now=1001)
        next_shift = self.economy.work(self.vk_id, now=1000 + WORK_COOLDOWN)
        self.assertTrue(first["ok"])
        self.assertFalse(blocked["ok"])
        self.assertTrue(next_shift["ok"])
        self.assertEqual(self.economy.profile(self.vk_id, now=1000 + WORK_COOLDOWN)["balance"], 2_000_000)


    def test_bank_deposit_and_withdraw_persist(self):
        self.economy.profile(self.vk_id, now=1000)
        deposited = self.economy.bank_transfer(self.vk_id, 250_000, "deposit", now=1001)
        self.assertTrue(deposited["ok"])
        withdrawn = self.economy.bank_transfer(self.vk_id, 50_000, "withdraw", now=1002)
        self.assertTrue(withdrawn["ok"])
        self.assertEqual(self.economy.bank(self.vk_id, now=1002)["bank_balance"], 200_000)

    def test_oil_rig_purchase_and_passive_income(self):
        self.economy.profile(self.vk_id, now=1000)
        with self.economy._connect() as db:
            db.execute("UPDATE economy_accounts SET balance=? WHERE vk_id=?", (20_000_000, self.vk_id))
        bought = self.economy.buy_oil_rig(self.vk_id, now=1000)
        self.assertTrue(bought["ok"])
        self.assertEqual(bought["balance"], 20_000_000 - OIL_RIG_PRICE)
        profile = self.economy.profile(self.vk_id, now=4600)
        self.assertEqual(profile["balance"], 13_500_000)
        self.assertEqual(profile["rig_count"], 1)

    def test_concurrent_business_purchase_cannot_double_spend_or_duplicate(self):
        self.economy.profile(self.vk_id, now=1000)
        with self.economy._connect() as db:
            db.execute("UPDATE economy_accounts SET balance=? WHERE vk_id=?", (50_000_000, self.vk_id))

        def purchase():
            return self.economy.buy_business(self.vk_id, "cafe", now=1000)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: purchase(), range(2)))
        self.assertEqual(sum(1 for result in results if result["ok"]), 1)
        self.assertEqual(self.economy.my_businesses(self.vk_id, now=1000)["balance"], 47_000_000)
        self.assertEqual(len(self.economy.my_businesses(self.vk_id, now=1000)["businesses"]), 1)

    def test_vehicle_purchase_persists_and_prevents_duplicate_model(self):
        self.economy.profile(self.vk_id, now=1000)
        with self.economy._connect() as db:
            db.execute("UPDATE economy_accounts SET balance=? WHERE vk_id=?", (10_000_000, self.vk_id))
        bought = self.economy.buy_vehicle(self.vk_id, "sedan", now=1000)
        duplicate = self.economy.buy_vehicle(self.vk_id, "sedan", now=1001)
        self.assertTrue(bought["ok"])
        self.assertFalse(duplicate["ok"])
        self.assertEqual(duplicate["reason"], "owned")
        self.assertEqual(len(self.economy.garage(self.vk_id, now=1001)["vehicles"]), 1)


if __name__ == "__main__":
    unittest.main()
