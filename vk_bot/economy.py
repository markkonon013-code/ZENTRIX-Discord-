from __future__ import annotations

import time
from typing import Any


STARTING_BALANCE = 1_500_000


class EconomyManager:
    """Persistent user economy with idempotent administrative adjustments."""

    def __init__(self, store: Any) -> None:
        self.store = store

    def ensure_account(self, user_id: int) -> dict[str, Any]:
        if user_id <= 0:
            raise ValueError("VK ID пользователя должен быть положительным.")
        now = time.time()
        with self.store._connect() as db:
            cursor = db.execute(
                """
                INSERT INTO game_accounts(vk_id,balance,created_at,updated_at)
                VALUES(?,?,?,?)
                ON CONFLICT(vk_id) DO NOTHING
                """,
                (user_id, STARTING_BALANCE, now, now),
            )
            if cursor.rowcount > 0:
                db.execute(
                    """
                    INSERT OR IGNORE INTO game_transactions
                        (vk_id,amount,reason,reference_id,created_at)
                    VALUES(?,?,'registration_bonus',?,?)
                    """,
                    (user_id, STARTING_BALANCE, user_id, now),
                )
            row = db.execute(
                "SELECT vk_id,balance,created_at,updated_at FROM game_accounts WHERE vk_id=?",
                (user_id,),
            ).fetchone()
        return dict(row)

    def balance(self, user_id: int) -> int:
        return int(self.ensure_account(user_id)["balance"])

    def adjust(
        self,
        actor_id: int,
        user_id: int,
        amount: int,
        reason: str,
        reference_id: int | None = None,
    ) -> dict[str, Any]:
        if actor_id <= 0 or user_id <= 0:
            raise ValueError("ID исполнителя и пользователя должны быть положительными.")
        if amount == 0:
            raise ValueError("Сумма изменения не может быть нулевой.")
        clean_reason = reason.strip()
        if not clean_reason or len(clean_reason) > 160:
            raise ValueError("Причина должна содержать от 1 до 160 символов.")
        if abs(amount) > 1_000_000_000_000:
            raise ValueError("Сумма изменения превышает допустимый лимит.")
        now = time.time()
        with self.store._connect() as db:
            cursor = db.execute(
                """
                INSERT INTO game_accounts(vk_id,balance,created_at,updated_at)
                VALUES(?,?,?,?)
                ON CONFLICT(vk_id) DO NOTHING
                """,
                (user_id, STARTING_BALANCE, now, now),
            )
            if cursor.rowcount > 0:
                db.execute(
                    """
                    INSERT OR IGNORE INTO game_transactions
                        (vk_id,amount,reason,reference_id,created_at)
                    VALUES(?,?,'registration_bonus',?,?)
                    """,
                    (user_id, STARTING_BALANCE, user_id, now),
                )
            account_query = "SELECT balance FROM game_accounts WHERE vk_id=?"
            if self.store.database_settings.backend == "postgresql":
                account_query += " FOR UPDATE"
            account = db.execute(account_query, (user_id,)).fetchone()
            current = int(account["balance"])
            if current + amount < 0:
                raise ValueError("Недостаточно средств для списания.")

            if reference_id is not None:
                cursor = db.execute(
                    """
                    INSERT OR IGNORE INTO game_transactions
                        (vk_id,amount,reason,reference_id,created_at)
                    VALUES(?,?,?,?,?)
                    """,
                    (user_id, amount, clean_reason, reference_id, now),
                )
                if cursor.rowcount <= 0:
                    raise ValueError("Такое начисление или списание уже выполнено.")
            else:
                db.execute(
                    """
                    INSERT INTO game_transactions(vk_id,amount,reason,reference_id,created_at)
                    VALUES(?,?,?,?,?)
                    """,
                    (user_id, amount, clean_reason, None, now),
                )
            db.execute(
                "UPDATE game_accounts SET balance=?,updated_at=? WHERE vk_id=?",
                (current + amount, now, user_id),
            )
            row = db.execute(
                "SELECT vk_id,balance,updated_at FROM game_accounts WHERE vk_id=?",
                (user_id,),
            ).fetchone()
        return dict(row)

    def history(self, user_id: int, limit: int = 10) -> list[dict[str, Any]]:
        if user_id <= 0:
            return []
        safe_limit = max(1, min(limit, 50))
        with self.store._connect() as db:
            rows = db.execute(
                """
                SELECT id,amount,reason,reference_id,created_at
                FROM game_transactions
                WHERE vk_id=?
                ORDER BY created_at DESC,id DESC
                LIMIT ?
                """,
                (user_id, safe_limit),
            ).fetchall()
        return [dict(row) for row in rows]
