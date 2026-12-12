import asyncio
import tempfile
import unittest
from pathlib import Path

from vk_bot.economy import EconomyManager, OIL_RIG_PRICE, WORK_COOLDOWN, WORK_REWARD
from vk_bot.ui import menu_command
from vk_bot.features import CommunityStore, VKCommunityFeatures


class GlobalEconomyTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = Path(self.temp_dir.name) / "economy.sqlite3"
        self.economy = EconomyManager(self.database)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_one_vk_account_is_shared_across_conversations(self):
        first_chat_profile = self.economy.profile(101, now=1000)
        second_chat_profile = self.economy.profile(101, now=2000)
        self.assertEqual(first_chat_profile["balance"], 1_000_000)
        self.assertEqual(second_chat_profile["balance"], 1_000_000)
        self.assertEqual(self.economy.profile(202, now=2000)["balance"], 1_000_000)

    def test_work_reward_and_cooldown_are_global(self):
        first = self.economy.work(101, now=1000)
        blocked_from_other_chat = self.economy.work(101, now=1001)
        next_shift = self.economy.work(101, now=1000 + WORK_COOLDOWN)
        self.assertTrue(first["ok"])
        self.assertEqual(first["reward"], WORK_REWARD)
        self.assertFalse(blocked_from_other_chat["ok"])
        self.assertTrue(next_shift["ok"])
        self.assertEqual(next_shift["balance"], 2_000_000)


    def test_bank_deposit_withdraw_and_transaction_ledger(self):
        self.economy.profile(801, now=1000)
        deposited = self.economy.bank_transfer(801, 400_000, "deposit", now=1001)
        self.assertTrue(deposited["ok"])
        self.assertEqual(deposited["balance"], 600_000)
        self.assertEqual(deposited["bank_balance"], 400_000)

        withdrawn = self.economy.bank_transfer(801, 150_000, "withdraw", now=1002)
        self.assertTrue(withdrawn["ok"])
        self.assertEqual(withdrawn["balance"], 750_000)
        self.assertEqual(withdrawn["bank_balance"], 250_000)
        self.assertEqual(self.economy.bank(801, now=1002)["bank_balance"], 250_000)

        with self.economy._connect() as db:
            rows = db.execute(
                "SELECT amount,kind FROM economy_transactions WHERE vk_id=? ORDER BY id",
                (801,),
            ).fetchall()
        self.assertEqual(
            [(int(row["amount"]), str(row["kind"])) for row in rows],
            [(-400_000, "bank_deposit"), (150_000, "bank_withdraw")],
        )

    def test_bank_rejects_insufficient_funds_and_invalid_amounts(self):
        self.economy.profile(802, now=1000)
        poor_wallet = self.economy.bank_transfer(802, 1_000_001, "deposit", now=1001)
        empty_bank = self.economy.bank_transfer(802, 1, "withdraw", now=1001)
        self.assertEqual(poor_wallet["reason"], "funds")
        self.assertEqual(empty_bank["reason"], "bank_funds")
        for amount in (0, -1, 1_000_000_000_000_001):
            with self.subTest(amount=amount):
                with self.assertRaises(ValueError):
                    self.economy.bank_transfer(802, amount, "deposit", now=1002)

    def test_bank_command_and_keyboard_alias(self):
        store = CommunityStore(str(self.database))
        features = VKCommunityFeatures(store)
        features.economy.profile(803, now=1000)
        overview = asyncio.run(features.handle_message(object(), 2000000001, 803, "/bank", {}))
        self.assertIn("БАНК ZENTRIX", overview)
        deposit = asyncio.run(features.handle_message(object(), 2000000001, 803, "/bank deposit 300000", {}))
        self.assertIn("внесено: 300 000 $", deposit)
        menu = asyncio.run(features.handle_message(object(), 2000000001, 803, "🏦 Банк", {}))
        self.assertIn("БАНК ZENTRIX", menu)

    def test_oil_rig_purchase_and_passive_income(self):
        self.economy.profile(101, now=1000)
        with self.economy._connect() as db:
            db.execute("UPDATE economy_accounts SET balance=? WHERE vk_id=?", (20_000_000, 101))
        bought = self.economy.buy_oil_rig(101, now=1000)
        self.assertTrue(bought["ok"])
        self.assertEqual(bought["balance"], 10_000_000)
        profile = self.economy.profile(101, now=4600)
        self.assertEqual(profile["rig_count"], 1)
        self.assertEqual(profile["hourly_income"], 3_500_000)
        self.assertEqual(profile["balance"], 13_500_000)

    def test_upgrade_applies_five_percent_after_old_rate_is_settled(self):
        self.economy.profile(101, now=1000)
        with self.economy._connect() as db:
            db.execute("UPDATE economy_accounts SET balance=? WHERE vk_id=?", (20_000_000, 101))
        bought = self.economy.buy_oil_rig(101, now=1000)
        upgraded = self.economy.upgrade_oil_rig(101, bought["rig_id"], now=1000 + 3600)
        self.assertTrue(upgraded["ok"])
        self.assertEqual(upgraded["level"], 1)
        self.assertEqual(upgraded["hourly_income"], 3_675_000)
        profile = self.economy.profile(101, now=1000 + 7200)
        self.assertEqual(profile["balance"], 20_000_000 - OIL_RIG_PRICE - 2_000_000 + 3_500_000 + 3_675_000)

    def test_rig_cannot_be_upgraded_by_another_player(self):
        self.economy.profile(101, now=1000)
        with self.economy._connect() as db:
            db.execute("UPDATE economy_accounts SET balance=? WHERE vk_id=?", (20_000_000, 101))
        bought = self.economy.buy_oil_rig(101, now=1000)
        result = self.economy.upgrade_oil_rig(202, bought["rig_id"], now=1000)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "missing")

    def test_game_commands_are_available_in_every_conversation(self):
        store = CommunityStore(str(self.database))
        features = VKCommunityFeatures(store)
        first_chat = asyncio.run(features.handle_message(object(), 2000000001, 101, "/balance", {}))
        second_chat = asyncio.run(features.handle_message(object(), 2000000002, 101, "!balance", {}))
        self.assertIn("1 000 000 $", first_chat)
        self.assertIn("1 000 000 $", second_chat)

    def test_help_lists_game_commands(self):
        store = CommunityStore(str(self.database))
        features = VKCommunityFeatures(store)
        help_text = asyncio.run(features.handle_message(object(), 2000000001, 101, "/help 1", {}))
        self.assertIn("/oil buy", help_text)
        self.assertIn("/topmoney", help_text)

    def test_dealership_purchase_adds_vehicle_and_debits_balance(self):
        self.economy.profile(101, now=1000)
        with self.economy._connect() as db:
            db.execute("UPDATE economy_accounts SET balance=? WHERE vk_id=?", (5_000_000, 101))
        result = self.economy.buy_vehicle(101, "sedan", now=1000)
        self.assertTrue(result["ok"])
        self.assertEqual(result["price"], 2_500_000)
        self.assertEqual(result["balance"], 2_500_000)
        garage = self.economy.garage(101, now=1000)
        self.assertEqual(len(garage["vehicles"]), 1)
        self.assertEqual(garage["vehicles"][0]["vehicle_name"], "Zentrix S1")

    def test_player_cannot_buy_same_vehicle_model_twice(self):
        self.economy.profile(101, now=1000)
        with self.economy._connect() as db:
            db.execute("UPDATE economy_accounts SET balance=? WHERE vk_id=?", (20_000_000, 101))
        self.assertTrue(self.economy.buy_vehicle(101, "suv", now=1000)["ok"])
        duplicate = self.economy.buy_vehicle(101, "suv", now=1001)
        self.assertFalse(duplicate["ok"])
        self.assertEqual(duplicate["reason"], "owned")

    def test_vehicle_purchase_rejects_unknown_model_and_insufficient_funds(self):
        self.economy.profile(101, now=1000)
        unknown = self.economy.buy_vehicle(101, "spaceship", now=1000)
        poor = self.economy.buy_vehicle(101, "sport", now=1000)
        self.assertEqual(unknown["reason"], "missing_model")
        self.assertEqual(poor["reason"], "funds")
        self.assertEqual(len(self.economy.garage(101, now=1000)["vehicles"]), 0)

    def test_garage_and_dealership_keyboard_actions(self):
        store = CommunityStore(str(self.database))
        features = VKCommunityFeatures(store)
        features.economy.profile(101, now=1000)
        with features.economy._connect() as db:
            db.execute("UPDATE economy_accounts SET balance=? WHERE vk_id=?", (5_000_000, 101))
        dealership = asyncio.run(features.handle_message(object(), 2000000001, 101, "🚘 Автосалон", {}))
        self.assertIn("Zentrix S1", dealership)
        purchase = asyncio.run(features.handle_message(object(), 2000000001, 101, "🚙 Купить S1", {}))
        self.assertIn("добавлен в гараж", purchase)
        garage = asyncio.run(features.handle_message(object(), 2000000002, 101, "🚗 Гараж", {}))
        self.assertIn("Zentrix S1", garage)

    def test_leaderboard_uses_global_balances(self):
        self.economy.profile(101, now=1000)
        self.economy.profile(202, now=1000)
        with self.economy._connect() as db:
            db.execute("UPDATE economy_accounts SET balance=balance+? WHERE vk_id=?", (5_000_000, 202))
        rows = self.economy.leaderboard(now=1000)
        self.assertEqual(rows[0]["vk_id"], 202)


    def test_business_purchase_and_hourly_income(self):
        self.economy.profile(303, now=1000)
        with self.economy._connect() as db:
            db.execute("UPDATE economy_accounts SET balance=? WHERE vk_id=?", (10_000_000, 303))
        bought = self.economy.buy_business(303, "cafe", now=1000)
        self.assertTrue(bought["ok"])
        self.assertEqual(bought["balance"], 7_000_000)
        state = self.economy.my_businesses(303, now=4600)
        self.assertEqual(state["hourly_income"], 250_000)
        self.assertEqual(state["balance"], 7_250_000)
        self.assertEqual(len(state["businesses"]), 1)

    def test_business_upgrade_changes_rate_only_after_settlement(self):
        self.economy.profile(304, now=1000)
        with self.economy._connect() as db:
            db.execute("UPDATE economy_accounts SET balance=? WHERE vk_id=?", (10_000_000, 304))
        bought = self.economy.buy_business(304, "cafe", now=1000)
        upgraded = self.economy.upgrade_business(304, bought["business_id"], now=4600)
        self.assertTrue(upgraded["ok"])
        self.assertEqual(upgraded["level"], 1)
        self.assertEqual(upgraded["hourly_income"], 262_500)
        state = self.economy.my_businesses(304, now=8200)
        self.assertEqual(state["balance"], 10_000_000 - 3_000_000 + 250_000 - 750_000 + 262_500)

    def test_business_is_global_and_cannot_be_bought_twice(self):
        self.economy.profile(305, now=1000)
        with self.economy._connect() as db:
            db.execute("UPDATE economy_accounts SET balance=? WHERE vk_id=?", (30_000_000, 305))
        self.assertTrue(self.economy.buy_business(305, "store", now=1000)["ok"])
        duplicate = self.economy.buy_business(305, "store", now=1001)
        self.assertFalse(duplicate["ok"])
        self.assertEqual(duplicate["reason"], "owned")

    def test_business_keyboard_purchase_and_listing(self):
        store = CommunityStore(str(self.database))
        features = VKCommunityFeatures(store)
        features.economy.profile(306, now=1000)
        with features.economy._connect() as db:
            db.execute("UPDATE economy_accounts SET balance=? WHERE vk_id=?", (10_000_000, 306))
        result = asyncio.run(features.handle_message(object(), 2000000001, 306, "🏢 Бизнес", {}))
        self.assertIn("БИЗНЕС-ИМПЕРИЯ", result)
        purchase = asyncio.run(features.handle_message(object(), 2000000001, 306, "🛍 Купить кофейню", {}))
        self.assertIn("приобрели", purchase)
        listing = asyncio.run(features.handle_message(object(), 2000000001, 306, "🏢 Бизнес", {}))
        self.assertIn("Кофейня ZENTRIX", listing)


    def test_owner_grants_regular_money_and_premium_rubles_separately(self):
        initial = self.economy.profile(707, now=1000)
        self.assertEqual(initial["balance"], 1_000_000)
        self.assertEqual(initial["rubles"], 0)

        money_state = self.economy.grant_money(707, 2_500_000, 999, now=1001)
        self.assertEqual(money_state["balance"], 3_500_000)
        self.assertEqual(money_state["rubles"], 0)

        ruble_state = self.economy.grant_rubles(707, 125, 999, now=1002)
        self.assertEqual(ruble_state["balance"], 3_500_000)
        self.assertEqual(ruble_state["rubles"], 125)

        with self.economy._connect() as db:
            rows = db.execute(
                "SELECT amount,kind FROM economy_transactions WHERE vk_id=? ORDER BY id",
                (707,),
            ).fetchall()
        grants = [(int(row["amount"]), str(row["kind"])) for row in rows if str(row["kind"]).startswith("admin_grant_")]
        self.assertEqual(grants, [
            (2_500_000, "admin_grant_money"),
            (125, "admin_grant_rubles"),
        ])

    def test_currency_grants_reject_invalid_amounts(self):
        for amount in (0, -1, 1_000_000_000_000_001):
            with self.subTest(amount=amount):
                with self.assertRaises(ValueError):
                    self.economy.grant_money(708, amount, 999, now=1000)

class VirtualBTCTests(GlobalEconomyTests):
    def test_virtual_btc_buy_sell_and_transfer(self):
        self.economy.profile(901, now=1000)
        self.economy.profile(902, now=1000)
        with self.economy._connect() as db:
            db.execute("UPDATE economy_accounts SET balance=? WHERE vk_id=?", (1_000_000, 901))
        bought = self.economy.btc_trade(901, 2, "buy", now=1001)
        self.assertTrue(bought["ok"])
        self.assertEqual(bought["btc_balance"], 2)
        self.assertEqual(bought["balance"], 500_000)
        moved = self.economy.btc_transfer(901, 902, 1, now=1002)
        self.assertTrue(moved["ok"])
        self.assertEqual(moved["btc_balance"], 0)
        self.assertEqual(self.economy.btc_wallet(902, now=1002)["btc_balance"], 1)
        sold = self.economy.btc_trade(902, 1, "sell", now=1003)
        self.assertTrue(sold["ok"])
        self.assertEqual(sold["balance"], 1_250_000)
        self.assertEqual(sold["btc_balance"], 0)

    def test_virtual_btc_rejects_invalid_and_insufficient_trades(self):
        self.economy.profile(903, now=1000)
        poor = self.economy.btc_trade(903, 10, "buy", now=1001)
        self.assertFalse(poor["ok"])
        with self.assertRaises(ValueError):
            self.economy.btc_trade(903, 0, "buy", now=1001)


    def test_btc_command_and_reference_menu_aliases(self):
        store = CommunityStore(str(self.database))
        features = VKCommunityFeatures(store)
        overview = asyncio.run(features.handle_message(object(), 2000000001, 904, "/btc", {}))
        self.assertIn("ВИРТУАЛЬНЫЙ BTC", overview)
        self.assertIn("250 000 $", overview)
        self.assertEqual(menu_command("₿ Биткоин"), ("btc", []))
        self.assertEqual(menu_command("🏙️ Город"), ("city", []))
        self.assertEqual(menu_command("✈️ Путешествия"), ("travel", []))
        self.assertEqual(menu_command("🧑 Персонаж"), ("character", []))
        self.assertEqual(menu_command("🛍 Магазин вещей"), ("shop", []))
        self.assertEqual(menu_command("🎮 Игры"), ("minigames", []))

if __name__ == "__main__":
    unittest.main()
