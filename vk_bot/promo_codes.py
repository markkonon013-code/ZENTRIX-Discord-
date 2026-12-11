from __future__ import annotations

import os
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import psycopg

from vk_bot.database import connect_database, resolve_database_settings

from vk_bot.subscriptions import TIER_NAMES


class _PromoConnection:
    def __init__(self, connection: Any, backend: str) -> None:
        self.connection = connection
        self.backend = backend

    def execute(self, statement: str, parameters: tuple[Any, ...] = ()) -> Any:
        if self.backend == "postgresql":
            if statement.strip().upper() == "BEGIN IMMEDIATE":
                statement = "BEGIN"
            else:
                statement = statement.replace("?", "%s")
        return self.connection.execute(statement, parameters)


class PromoManager:
    def __init__(self, database_path: str | Path) -> None:
        self.path = Path(database_path)
        if os.getenv("DATABASE_URL", "").strip():
            self.database_settings = resolve_database_settings()
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.database_settings = resolve_database_settings({"DATABASE_PATH": str(self.path)})
        with self._connect() as db:
            if self.database_settings.backend == "postgresql":
                db.execute("""CREATE TABLE IF NOT EXISTS promocodes (code TEXT PRIMARY KEY, tier SMALLINT NOT NULL CHECK(tier BETWEEN 1 AND 3), days INTEGER NOT NULL CHECK(days BETWEEN 1 AND 3650), max_activations INTEGER NOT NULL CHECK(max_activations BETWEEN 1 AND 100000), activation_count INTEGER NOT NULL DEFAULT 0, created_by BIGINT NOT NULL, created_at DOUBLE PRECISION NOT NULL, active SMALLINT NOT NULL DEFAULT 1)""")
                db.execute("""CREATE TABLE IF NOT EXISTS promo_redemptions (code TEXT NOT NULL, user_id BIGINT NOT NULL, redeemed_at DOUBLE PRECISION NOT NULL, PRIMARY KEY(code, user_id))""")
            else:
                db.execute("""CREATE TABLE IF NOT EXISTS promocodes (code TEXT PRIMARY KEY, tier INTEGER NOT NULL CHECK(tier BETWEEN 1 AND 3), days INTEGER NOT NULL CHECK(days BETWEEN 1 AND 3650), max_activations INTEGER NOT NULL CHECK(max_activations BETWEEN 1 AND 100000), activation_count INTEGER NOT NULL DEFAULT 0, created_by INTEGER NOT NULL, created_at REAL NOT NULL, active INTEGER NOT NULL DEFAULT 1)""")
                db.execute("""CREATE TABLE IF NOT EXISTS promo_redemptions (code TEXT NOT NULL, user_id INTEGER NOT NULL, redeemed_at REAL NOT NULL, PRIMARY KEY(code, user_id))""")

    @contextmanager
    def _connect(self) -> Iterator[_PromoConnection]:
        connection = connect_database(self.database_settings)
        try:
            yield _PromoConnection(connection, self.database_settings.backend)
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _lock_user(self, db: _PromoConnection, user_id: int) -> None:
        if self.database_settings.backend == "postgresql":
            db.execute("SELECT pg_advisory_xact_lock(hashtext(?))", (f"zentrix:promo-user:{user_id}",))
    @staticmethod
    def _validate(tier: int, days: int) -> None:
        if tier not in (1, 2, 3):
            raise ValueError("Уровень подписки должен быть от 1 до 3.")
        if not 1 <= days <= 3650:
            raise ValueError("Срок должен быть от 1 до 3650 дней.")

    def _apply(self, db: _PromoConnection, user_id: int, tier: int, days: int, source: str) -> float:
        now = time.time()
        row = db.execute("SELECT tier,status,expires_at FROM subscriptions WHERE user_id=?", (user_id,)).fetchone()
        current_tier = 0
        base_expiry = now
        if row and row["status"] == "active":
            current_tier = int(row["tier"])
            if row["expires_at"] is not None:
                base_expiry = max(now, float(row["expires_at"]))
        effective_tier = max(current_tier, tier)
        expires_at = base_expiry + days * 86400
        db.execute(
            """INSERT INTO subscriptions(user_id,tier,status,level_id,expires_at,updated_at,last_event)
            VALUES(?,?,'active',?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET
            tier=excluded.tier,status='active',level_id=excluded.level_id,
            expires_at=excluded.expires_at,updated_at=excluded.updated_at,last_event=excluded.last_event""",
            (user_id, effective_tier, source, expires_at, now, source),
        )
        return expires_at

    def grant(self, user_id: int, tier: int, days: int, actor_id: int) -> dict[str, Any]:
        if user_id <= 0:
            raise ValueError("VK ID должен быть положительным числом.")
        self._validate(tier, days)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._lock_user(db, user_id)
            expires_at = self._apply(db, user_id, tier, days, "manual:" + str(actor_id))
            effective_tier = int(db.execute("SELECT tier FROM subscriptions WHERE user_id=?", (user_id,)).fetchone()["tier"])
        return {"user_id": user_id, "tier": effective_tier, "tier_name": TIER_NAMES[effective_tier], "days": days, "expires_at": expires_at}

    def create(self, code: str, tier: int, days: int, limit: int, actor_id: int) -> dict[str, Any]:
        normalized = code.strip().upper()
        self._validate(tier, days)
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{2,31}", normalized):
            raise ValueError("Код должен содержать 3–32 символа: латинские буквы, цифры, дефис или подчёркивание.")
        if not 1 <= limit <= 100000:
            raise ValueError("Лимит активаций должен быть от 1 до 100000.")
        with self._connect() as db:
            try:
                db.execute(
                    "INSERT INTO promocodes(code,tier,days,max_activations,created_by,created_at) VALUES(?,?,?,?,?,?)",
                    (normalized, tier, days, limit, actor_id, time.time()),
                )
            except (sqlite3.IntegrityError, psycopg.IntegrityError) as exc:
                raise ValueError("Промокод с таким кодом уже существует.") from exc
        return {"code": normalized, "tier": tier, "tier_name": TIER_NAMES[tier], "days": days, "limit": limit}

    def redeem(self, user_id: int, code: str) -> dict[str, Any]:
        normalized = code.strip().upper()
        if user_id <= 0:
            return {"ok": False, "message": "Не удалось определить ваш VK ID."}
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{2,31}", normalized):
            return {"ok": False, "message": "Неверный формат промокода."}
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.database_settings.backend == "postgresql":
                db.execute("SELECT pg_advisory_xact_lock(hashtext(?))", (f"zentrix:promo-code:{normalized}",))
            promo = db.execute(
                "SELECT tier,days,max_activations,activation_count,active FROM promocodes WHERE code=?",
                (normalized,),
            ).fetchone()
            if promo is None or not int(promo["active"]):
                return {"ok": False, "message": "Промокод не найден или отключён."}
            used = db.execute("SELECT 1 FROM promo_redemptions WHERE code=? AND user_id=?", (normalized, user_id)).fetchone()
            if used:
                return {"ok": False, "message": "Вы уже активировали этот промокод."}
            if int(promo["activation_count"]) >= int(promo["max_activations"]):
                return {"ok": False, "message": "Лимит активаций промокода исчерпан."}
            tier, days = int(promo["tier"]), int(promo["days"])
            self._lock_user(db, user_id)
            expires_at = self._apply(db, user_id, tier, days, "promo:" + normalized)
            db.execute("INSERT INTO promo_redemptions(code,user_id,redeemed_at) VALUES(?,?,?)", (normalized, user_id, time.time()))
            db.execute("UPDATE promocodes SET activation_count=activation_count+1 WHERE code=?", (normalized,))
            effective_tier = int(db.execute("SELECT tier FROM subscriptions WHERE user_id=?", (user_id,)).fetchone()["tier"])
        return {"ok": True, "tier": effective_tier, "tier_name": TIER_NAMES[effective_tier], "days": days, "expires_at": expires_at}