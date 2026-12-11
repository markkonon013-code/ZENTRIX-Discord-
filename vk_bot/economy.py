from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any


STARTING_BALANCE = 1_000_000
WORK_REWARD = 500_000
WORK_COOLDOWN = 4 * 60 * 60
OIL_RIG_PRICE = 10_000_000
OIL_RIG_HOURLY_INCOME = 3_500_000
MAX_OIL_RIGS = 10
MAX_OIL_LEVEL = 100

BUSINESS_CATALOG = {
    "cafe": {"name": "Кофейня ZENTRIX", "price": 3_000_000, "hourly_income": 250_000},
    "store": {"name": "Мини-маркет ZENTRIX", "price": 8_000_000, "hourly_income": 700_000},
    "factory": {"name": "Завод ZENTRIX", "price": 20_000_000, "hourly_income": 2_000_000},
}
MAX_BUSINESS_LEVEL = 50

VEHICLE_CATALOG = {
    "sedan": {"name": "Zentrix S1", "price": 2_500_000, "class": "Седан"},
    "suv": {"name": "Zentrix X5", "price": 6_000_000, "class": "Внедорожник"},
    "sport": {"name": "Zentrix GT", "price": 12_000_000, "class": "Спорткар"},
}


class EconomyManager:
    """Global, VK-ID keyed game economy shared by every ZENTRIX conversation."""

    def __init__(self, database_path: str | Path) -> None:
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 15000")
        return connection

    def _initialize(self) -> None:
        with self._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS economy_accounts (
                    vk_id INTEGER PRIMARY KEY,
                    balance INTEGER NOT NULL DEFAULT 1000000 CHECK(balance >= 0),
                    last_work_at REAL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS economy_oil_rigs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner_vk_id INTEGER NOT NULL,
                    level INTEGER NOT NULL DEFAULT 0 CHECK(level BETWEEN 0 AND 100),
                    purchase_price INTEGER NOT NULL,
                    base_hourly_income INTEGER NOT NULL,
                    last_accrued_at REAL NOT NULL,
                    total_earned INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    FOREIGN KEY(owner_vk_id) REFERENCES economy_accounts(vk_id)
                );
                CREATE INDEX IF NOT EXISTS idx_economy_oil_owner
                    ON economy_oil_rigs(owner_vk_id, id);
                CREATE TABLE IF NOT EXISTS economy_businesses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner_vk_id INTEGER NOT NULL,
                    business_key TEXT NOT NULL,
                    business_name TEXT NOT NULL,
                    level INTEGER NOT NULL DEFAULT 0 CHECK(level BETWEEN 0 AND 50),
                    purchase_price INTEGER NOT NULL,
                    base_hourly_income INTEGER NOT NULL,
                    last_accrued_at REAL NOT NULL,
                    total_earned INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    FOREIGN KEY(owner_vk_id) REFERENCES economy_accounts(vk_id)
                );
                CREATE INDEX IF NOT EXISTS idx_economy_business_owner
                    ON economy_businesses(owner_vk_id, id);
                CREATE TABLE IF NOT EXISTS economy_vehicles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner_vk_id INTEGER NOT NULL,
                    model_key TEXT NOT NULL,
                    vehicle_name TEXT NOT NULL,
                    purchase_price INTEGER NOT NULL,
                    created_at REAL NOT NULL,
                    FOREIGN KEY(owner_vk_id) REFERENCES economy_accounts(vk_id)
                );
                CREATE INDEX IF NOT EXISTS idx_economy_vehicles_owner
                    ON economy_vehicles(owner_vk_id, id);
                CREATE TABLE IF NOT EXISTS economy_transactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    vk_id INTEGER NOT NULL,
                    amount INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_economy_transactions_user
                    ON economy_transactions(vk_id, id DESC);
                """
            )

    @staticmethod
    def _ensure_account(db: sqlite3.Connection, vk_id: int, now: float) -> None:
        if vk_id <= 0:
            raise ValueError("VK ID должен быть положительным числом.")
        db.execute(
            """
            INSERT OR IGNORE INTO economy_accounts(vk_id, balance, created_at, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            (vk_id, STARTING_BALANCE, now, now),
        )

    @staticmethod
    def _hourly_income(level: int, base_income: int) -> int:
        return int(base_income * (1.05 ** level))

    @classmethod
    def _accrue_user(cls, db: sqlite3.Connection, vk_id: int, now: float) -> int:
        total = 0
        rigs = db.execute(
            "SELECT id, level, base_hourly_income, last_accrued_at FROM economy_oil_rigs WHERE owner_vk_id=?",
            (vk_id,),
        ).fetchall()
        for rig in rigs:
            rate = cls._hourly_income(int(rig["level"]), int(rig["base_hourly_income"]))
            elapsed = max(0.0, now - float(rig["last_accrued_at"]))
            earned = int(rate * elapsed / 3600)
            if earned <= 0:
                continue
            # Keep the fractional part of elapsed production for the next collection.
            consumed_seconds = earned * 3600 / rate
            next_accrual = float(rig["last_accrued_at"]) + consumed_seconds
            db.execute(
                "UPDATE economy_oil_rigs SET last_accrued_at=?, total_earned=total_earned+? WHERE id=?",
                (next_accrual, earned, int(rig["id"])),
            )
            total += earned
        if total:
            db.execute(
                "UPDATE economy_accounts SET balance=balance+?, updated_at=? WHERE vk_id=?",
                (total, now, vk_id),
            )
            db.execute(
                "INSERT INTO economy_transactions(vk_id,amount,kind,details,created_at) VALUES(?,?,?,?,?)",
                (vk_id, total, "passive_income", "Доход от нефтевышек", now),
            )
        businesses = db.execute(
            "SELECT id, level, base_hourly_income, last_accrued_at FROM economy_businesses WHERE owner_vk_id=?",
            (vk_id,),
        ).fetchall()
        business_total = 0
        for business in businesses:
            rate = cls._hourly_income(int(business["level"]), int(business["base_hourly_income"]))
            elapsed = max(0.0, now - float(business["last_accrued_at"]))
            earned = int(rate * elapsed / 3600)
            if earned <= 0:
                continue
            next_accrual = float(business["last_accrued_at"]) + earned * 3600 / rate
            db.execute(
                "UPDATE economy_businesses SET last_accrued_at=?, total_earned=total_earned+? WHERE id=?",
                (next_accrual, earned, int(business["id"])),
            )
            business_total += earned
        if business_total:
            db.execute(
                "UPDATE economy_accounts SET balance=balance+?, updated_at=? WHERE vk_id=?",
                (business_total, now, vk_id),
            )
            db.execute(
                "INSERT INTO economy_transactions(vk_id,amount,kind,details,created_at) VALUES(?,?,?,?,?)",
                (vk_id, business_total, "business_income", "Доход от предприятий", now),
            )
        return total + business_total

    def profile(self, vk_id: int, now: float | None = None) -> dict[str, Any]:
        stamp = time.time() if now is None else float(now)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._ensure_account(db, vk_id, stamp)
            accrued = self._accrue_user(db, vk_id, stamp)
            account = db.execute(
                "SELECT balance, last_work_at FROM economy_accounts WHERE vk_id=?",
                (vk_id,),
            ).fetchone()
            rigs = db.execute(
                "SELECT id, level, purchase_price, base_hourly_income, total_earned FROM economy_oil_rigs WHERE owner_vk_id=? ORDER BY id",
                (vk_id,),
            ).fetchall()
            hourly = sum(self._hourly_income(int(r["level"]), int(r["base_hourly_income"])) for r in rigs)
            return {
                "vk_id": vk_id,
                "balance": int(account["balance"]),
                "last_work_at": account["last_work_at"],
                "rigs": [dict(r) for r in rigs],
                "rig_count": len(rigs),
                "hourly_income": hourly,
                "accrued": accrued,
            }

    def work(self, vk_id: int, now: float | None = None) -> dict[str, Any]:
        stamp = time.time() if now is None else float(now)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._ensure_account(db, vk_id, stamp)
            self._accrue_user(db, vk_id, stamp)
            account = db.execute(
                "SELECT balance,last_work_at FROM economy_accounts WHERE vk_id=?",
                (vk_id,),
            ).fetchone()
            last_work = account["last_work_at"]
            if last_work is not None and stamp - float(last_work) < WORK_COOLDOWN:
                remaining = max(1, int(WORK_COOLDOWN - (stamp - float(last_work))))
                return {"ok": False, "balance": int(account["balance"]), "remaining": remaining}
            db.execute(
                "UPDATE economy_accounts SET balance=balance+?,last_work_at=?,updated_at=? WHERE vk_id=?",
                (WORK_REWARD, stamp, stamp, vk_id),
            )
            db.execute(
                "INSERT INTO economy_transactions(vk_id,amount,kind,details,created_at) VALUES(?,?,?,?,?)",
                (vk_id, WORK_REWARD, "work", "Награда за работу", stamp),
            )
            return {"ok": True, "reward": WORK_REWARD, "balance": int(account["balance"]) + WORK_REWARD}

    def buy_oil_rig(self, vk_id: int, now: float | None = None) -> dict[str, Any]:
        stamp = time.time() if now is None else float(now)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._ensure_account(db, vk_id, stamp)
            self._accrue_user(db, vk_id, stamp)
            account = db.execute("SELECT balance FROM economy_accounts WHERE vk_id=?", (vk_id,)).fetchone()
            count = int(db.execute("SELECT COUNT(*) FROM economy_oil_rigs WHERE owner_vk_id=?", (vk_id,)).fetchone()[0])
            if count >= MAX_OIL_RIGS:
                return {"ok": False, "reason": "limit", "balance": int(account["balance"])}
            if int(account["balance"]) < OIL_RIG_PRICE:
                return {"ok": False, "reason": "funds", "balance": int(account["balance"]), "price": OIL_RIG_PRICE}
            db.execute("UPDATE economy_accounts SET balance=balance-?,updated_at=? WHERE vk_id=?", (OIL_RIG_PRICE, stamp, vk_id))
            cursor = db.execute(
                """INSERT INTO economy_oil_rigs(owner_vk_id,level,purchase_price,base_hourly_income,last_accrued_at,created_at)
                   VALUES(?,0,?,?,?,?)""",
                (vk_id, OIL_RIG_PRICE, OIL_RIG_HOURLY_INCOME, stamp, stamp),
            )
            rig_id = int(cursor.lastrowid)
            db.execute(
                "INSERT INTO economy_transactions(vk_id,amount,kind,details,created_at) VALUES(?,?,?,?,?)",
                (vk_id, -OIL_RIG_PRICE, "oil_rig_purchase", f"Нефтевышка #{rig_id}", stamp),
            )
            return {"ok": True, "rig_id": rig_id, "balance": int(account["balance"]) - OIL_RIG_PRICE}

    def upgrade_oil_rig(self, vk_id: int, rig_id: int, now: float | None = None) -> dict[str, Any]:
        stamp = time.time() if now is None else float(now)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._ensure_account(db, vk_id, stamp)
            self._accrue_user(db, vk_id, stamp)
            rig = db.execute(
                "SELECT id,level,base_hourly_income,last_accrued_at FROM economy_oil_rigs WHERE id=? AND owner_vk_id=?",
                (rig_id, vk_id),
            ).fetchone()
            account = db.execute("SELECT balance FROM economy_accounts WHERE vk_id=?", (vk_id,)).fetchone()
            if not rig:
                return {"ok": False, "reason": "missing", "balance": int(account["balance"])}
            level = int(rig["level"])
            if level >= MAX_OIL_LEVEL:
                return {"ok": False, "reason": "max_level", "balance": int(account["balance"]), "level": level}
            price = 2_000_000 * (level + 1)
            if int(account["balance"]) < price:
                return {"ok": False, "reason": "funds", "balance": int(account["balance"]), "price": price}
            # Settle the old production rate before changing the level.
            db.execute(
                "UPDATE economy_accounts SET balance=balance-?,updated_at=? WHERE vk_id=?",
                (price, stamp, vk_id),
            )
            db.execute("UPDATE economy_oil_rigs SET level=level+1,last_accrued_at=? WHERE id=?", (stamp, rig_id))
            db.execute(
                "INSERT INTO economy_transactions(vk_id,amount,kind,details,created_at) VALUES(?,?,?,?,?)",
                (vk_id, -price, "oil_rig_upgrade", f"Улучшение нефтевышки #{rig_id} до уровня {level + 1}", stamp),
            )
            return {
                "ok": True,
                "level": level + 1,
                "price": price,
                "balance": int(account["balance"]) - price,
                "hourly_income": self._hourly_income(level + 1, int(rig["base_hourly_income"])),
            }

    def leaderboard(self, limit: int = 10, now: float | None = None) -> list[dict[str, int]]:
        stamp = time.time() if now is None else float(now)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            ids = [int(row[0]) for row in db.execute("SELECT vk_id FROM economy_accounts").fetchall()]
            for vk_id in ids:
                self._accrue_user(db, vk_id, stamp)
            rows = db.execute(
                "SELECT vk_id,balance FROM economy_accounts ORDER BY balance DESC,vk_id ASC LIMIT ?",
                (max(1, min(int(limit), 20)),),
            ).fetchall()
            return [{"vk_id": int(r["vk_id"]), "balance": int(r["balance"])} for r in rows]


    def garage(self, vk_id: int, now: float | None = None) -> dict[str, Any]:
        stamp = time.time() if now is None else float(now)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._ensure_account(db, vk_id, stamp)
            self._accrue_user(db, vk_id, stamp)
            account = db.execute("SELECT balance FROM economy_accounts WHERE vk_id=?", (vk_id,)).fetchone()
            rows = db.execute(
                "SELECT id,model_key,vehicle_name,purchase_price,created_at FROM economy_vehicles WHERE owner_vk_id=? ORDER BY id",
                (vk_id,),
            ).fetchall()
            return {"balance": int(account["balance"]), "vehicles": [dict(row) for row in rows]}

    def dealership(self) -> list[dict[str, Any]]:
        return [{"key": key, **value} for key, value in VEHICLE_CATALOG.items()]

    def buy_vehicle(self, vk_id: int, model_key: str, now: float | None = None) -> dict[str, Any]:
        stamp = time.time() if now is None else float(now)
        key = str(model_key).casefold()
        vehicle = VEHICLE_CATALOG.get(key)
        if vehicle is None:
            return {"ok": False, "reason": "missing_model"}
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._ensure_account(db, vk_id, stamp)
            self._accrue_user(db, vk_id, stamp)
            account = db.execute("SELECT balance FROM economy_accounts WHERE vk_id=?", (vk_id,)).fetchone()
            already_owned = db.execute(
                "SELECT 1 FROM economy_vehicles WHERE owner_vk_id=? AND model_key=? LIMIT 1",
                (vk_id, key),
            ).fetchone()
            if already_owned:
                return {"ok": False, "reason": "owned", "balance": int(account["balance"])}
            price = int(vehicle["price"])
            if int(account["balance"]) < price:
                return {"ok": False, "reason": "funds", "balance": int(account["balance"]), "price": price}
            db.execute("UPDATE economy_accounts SET balance=balance-?,updated_at=? WHERE vk_id=?", (price, stamp, vk_id))
            cursor = db.execute(
                "INSERT INTO economy_vehicles(owner_vk_id,model_key,vehicle_name,purchase_price,created_at) VALUES(?,?,?,?,?)",
                (vk_id, key, vehicle["name"], price, stamp),
            )
            vehicle_id = int(cursor.lastrowid)
            db.execute(
                "INSERT INTO economy_transactions(vk_id,amount,kind,details,created_at) VALUES(?,?,?,?,?)",
                (vk_id, -price, "vehicle_purchase", f"{vehicle['name']} #{vehicle_id}", stamp),
            )
            return {"ok": True, "vehicle_id": vehicle_id, "vehicle_name": vehicle["name"], "price": price, "balance": int(account["balance"]) - price}

    def business_catalog(self) -> list[dict[str, Any]]:
        return [{"key": key, **value} for key, value in BUSINESS_CATALOG.items()]

    def my_businesses(self, vk_id: int, now: float | None = None) -> dict[str, Any]:
        stamp = time.time() if now is None else float(now)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._ensure_account(db, vk_id, stamp)
            self._accrue_user(db, vk_id, stamp)
            account = db.execute("SELECT balance FROM economy_accounts WHERE vk_id=?", (vk_id,)).fetchone()
            rows = db.execute(
                "SELECT id,business_key,business_name,level,purchase_price,base_hourly_income,total_earned "
                "FROM economy_businesses WHERE owner_vk_id=? ORDER BY id", (vk_id,),
            ).fetchall()
            items = [dict(row) for row in rows]
            hourly = sum(self._hourly_income(int(row["level"]), int(row["base_hourly_income"])) for row in items)
            return {"balance": int(account["balance"]), "businesses": items, "hourly_income": hourly}

    def buy_business(self, vk_id: int, business_key: str, now: float | None = None) -> dict[str, Any]:
        stamp = time.time() if now is None else float(now)
        key = str(business_key).casefold()
        item = BUSINESS_CATALOG.get(key)
        if item is None:
            return {"ok": False, "reason": "missing_business"}
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._ensure_account(db, vk_id, stamp)
            self._accrue_user(db, vk_id, stamp)
            account = db.execute("SELECT balance FROM economy_accounts WHERE vk_id=?", (vk_id,)).fetchone()
            owned = db.execute(
                "SELECT 1 FROM economy_businesses WHERE owner_vk_id=? AND business_key=? LIMIT 1",
                (vk_id, key),
            ).fetchone()
            if owned:
                return {"ok": False, "reason": "owned", "balance": int(account["balance"])}
            price = int(item["price"])
            if int(account["balance"]) < price:
                return {"ok": False, "reason": "funds", "balance": int(account["balance"]), "price": price}
            db.execute("UPDATE economy_accounts SET balance=balance-?,updated_at=? WHERE vk_id=?", (price, stamp, vk_id))
            cursor = db.execute(
                "INSERT INTO economy_businesses(owner_vk_id,business_key,business_name,level,purchase_price,"
                "base_hourly_income,last_accrued_at,created_at) VALUES(?,?,?,0,?,?,?,?)",
                (vk_id, key, item["name"], price, int(item["hourly_income"]), stamp, stamp),
            )
            business_id = int(cursor.lastrowid)
            db.execute(
                "INSERT INTO economy_transactions(vk_id,amount,kind,details,created_at) VALUES(?,?,?,?,?)",
                (vk_id, -price, "business_purchase", f"{item['name']} #{business_id}", stamp),
            )
            return {"ok": True, "business_id": business_id, "business_name": item["name"],
                    "price": price, "balance": int(account["balance"]) - price}

    def upgrade_business(self, vk_id: int, business_id: int, now: float | None = None) -> dict[str, Any]:
        stamp = time.time() if now is None else float(now)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._ensure_account(db, vk_id, stamp)
            self._accrue_user(db, vk_id, stamp)
            business = db.execute(
                "SELECT id,level,base_hourly_income,purchase_price FROM economy_businesses WHERE id=? AND owner_vk_id=?",
                (business_id, vk_id),
            ).fetchone()
            account = db.execute("SELECT balance FROM economy_accounts WHERE vk_id=?", (vk_id,)).fetchone()
            if not business:
                return {"ok": False, "reason": "missing", "balance": int(account["balance"])}
            level = int(business["level"])
            if level >= MAX_BUSINESS_LEVEL:
                return {"ok": False, "reason": "max_level", "level": level, "balance": int(account["balance"])}
            price = max(100_000, int(int(business["purchase_price"]) * (0.25 + level * 0.05)))
            if int(account["balance"]) < price:
                return {"ok": False, "reason": "funds", "price": price, "balance": int(account["balance"])}
            db.execute("UPDATE economy_accounts SET balance=balance-?,updated_at=? WHERE vk_id=?", (price, stamp, vk_id))
            db.execute("UPDATE economy_businesses SET level=level+1,last_accrued_at=? WHERE id=?", (stamp, business_id))
            db.execute(
                "INSERT INTO economy_transactions(vk_id,amount,kind,details,created_at) VALUES(?,?,?,?,?)",
                (vk_id, -price, "business_upgrade", f"Предприятие #{business_id}, уровень {level + 1}", stamp),
            )
            return {"ok": True, "level": level + 1, "price": price,
                    "balance": int(account["balance"]) - price,
                    "hourly_income": self._hourly_income(level + 1, int(business["base_hourly_income"]))}
