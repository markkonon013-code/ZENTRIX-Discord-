from __future__ import annotations
import time
from typing import Any

STARTING_BALANCE = 1_500_000
MAX_TRANSACTION_AMOUNT = 1_000_000_000_000


class EconomyManager:
    """Persistent user economy with atomic transfers and auditable adjustments."""

    def __init__(self, store: Any) -> None:
        self.store = store

    def ensure_account(self, user_id: int) -> dict[str, Any]:
        if user_id <= 0:
            raise ValueError("VK ID пользователя должен быть положительным.")
        now = time.time()
        with self.store._connect() as db:
            cursor = db.execute("INSERT INTO game_accounts(vk_id,balance,created_at,updated_at) VALUES(?,?,?,?) ON CONFLICT(vk_id) DO NOTHING", (user_id, STARTING_BALANCE, now, now))
            if cursor.rowcount > 0:
                db.execute("INSERT OR IGNORE INTO game_transactions(vk_id,amount,reason,reference_id,created_at) VALUES(?,?,'registration_bonus',?,?)", (user_id, STARTING_BALANCE, user_id, now))
            row = db.execute("SELECT vk_id,balance,created_at,updated_at FROM game_accounts WHERE vk_id=?", (user_id,)).fetchone()
        return dict(row)

    def balance(self, user_id: int) -> int:
        return int(self.ensure_account(user_id)["balance"])

    def adjust(self, actor_id: int, user_id: int, amount: int, reason: str, reference_id: int | None = None) -> dict[str, Any]:
        if actor_id <= 0 or user_id <= 0:
            raise ValueError("ID исполнителя и пользователя должны быть положительными.")
        if amount == 0:
            raise ValueError("Сумма изменения не может быть нулевой.")
        clean_reason = reason.strip()
        if not clean_reason or len(clean_reason) > 160:
            raise ValueError("Причина должна содержать от 1 до 160 символов.")
        if abs(amount) > MAX_TRANSACTION_AMOUNT:
            raise ValueError("Сумма изменения превышает допустимый лимит.")
        now = time.time()
        self.ensure_account(user_id)
        with self.store._connect() as db:
            if self.store.database_settings.backend == "sqlite":
                db.execute("BEGIN IMMEDIATE")
            query = "SELECT balance FROM game_accounts WHERE vk_id=?"
            if self.store.database_settings.backend == "postgresql":
                query += " FOR UPDATE"
            current = int(db.execute(query, (user_id,)).fetchone()["balance"])
            if current + amount < 0:
                raise ValueError("Недостаточно средств для списания.")
            if current + amount > MAX_TRANSACTION_AMOUNT:
                raise ValueError("Баланс превысит допустимый лимит.")
            if reference_id is not None:
                cursor = db.execute("INSERT OR IGNORE INTO game_transactions(vk_id,amount,reason,reference_id,created_at) VALUES(?,?,?,?,?)", (user_id, amount, clean_reason, reference_id, now))
                if cursor.rowcount <= 0:
                    raise ValueError("Такая операция уже выполнена.")
            else:
                db.execute("INSERT INTO game_transactions(vk_id,amount,reason,reference_id,created_at) VALUES(?,?,?,?,?)", (user_id, amount, clean_reason, None, now))
            db.execute("UPDATE game_accounts SET balance=?,updated_at=? WHERE vk_id=?", (current + amount, now, user_id))
            row = db.execute("SELECT vk_id,balance,updated_at FROM game_accounts WHERE vk_id=?", (user_id,)).fetchone()
        return dict(row)

    def transfer(self, sender_id: int, recipient_id: int, amount: int, reference_id: int | None = None) -> dict[str, int]:
        if sender_id <= 0 or recipient_id <= 0:
            raise ValueError("VK ID отправителя и получателя должны быть положительными.")
        if sender_id == recipient_id:
            raise ValueError("Нельзя переводить средства самому себе.")
        if amount <= 0 or amount > MAX_TRANSACTION_AMOUNT:
            raise ValueError("Сумма перевода должна быть положительной и не превышать лимит.")
        self.ensure_account(sender_id)
        self.ensure_account(recipient_id)
        now = time.time()
        with self.store._connect() as db:
            if self.store.database_settings.backend == "sqlite":
                db.execute("BEGIN IMMEDIATE")
            balances = {}
            for account_id in sorted((sender_id, recipient_id)):
                query = "SELECT balance FROM game_accounts WHERE vk_id=?"
                if self.store.database_settings.backend == "postgresql":
                    query += " FOR UPDATE"
                balances[account_id] = int(db.execute(query, (account_id,)).fetchone()["balance"])
            sender_balance, recipient_balance = balances[sender_id], balances[recipient_id]
            if sender_balance < amount:
                raise ValueError("Недостаточно средств для перевода.")
            if recipient_balance + amount > MAX_TRANSACTION_AMOUNT:
                raise ValueError("Баланс получателя превысит допустимый лимит.")
            for account_id, delta, reason in ((sender_id, -amount, "transfer_out"), (recipient_id, amount, "transfer_in")):
                if reference_id is not None:
                    cursor = db.execute("INSERT OR IGNORE INTO game_transactions(vk_id,amount,reason,reference_id,created_at) VALUES(?,?,?,?,?)", (account_id, delta, reason, reference_id, now))
                    if cursor.rowcount <= 0:
                        raise ValueError("Этот перевод уже был обработан.")
                else:
                    db.execute("INSERT INTO game_transactions(vk_id,amount,reason,reference_id,created_at) VALUES(?,?,?,?,?)", (account_id, delta, reason, None, now))
            db.execute("UPDATE game_accounts SET balance=?,updated_at=? WHERE vk_id=?", (sender_balance - amount, now, sender_id))
            db.execute("UPDATE game_accounts SET balance=?,updated_at=? WHERE vk_id=?", (recipient_balance + amount, now, recipient_id))
        return {"sender_balance": sender_balance - amount, "recipient_balance": recipient_balance + amount}

    def reset_balance(self, actor_id: int, user_id: int, reference_id: int | None = None) -> dict[str, int]:
        if actor_id <= 0 or user_id <= 0:
            raise ValueError("ID исполнителя и пользователя должны быть положительными.")
        self.ensure_account(user_id)
        now = time.time()
        with self.store._connect() as db:
            if self.store.database_settings.backend == "sqlite":
                db.execute("BEGIN IMMEDIATE")
            query = "SELECT balance FROM game_accounts WHERE vk_id=?"
            if self.store.database_settings.backend == "postgresql":
                query += " FOR UPDATE"
            previous = int(db.execute(query, (user_id,)).fetchone()["balance"])
            if reference_id is not None:
                cursor = db.execute("INSERT OR IGNORE INTO game_transactions(vk_id,amount,reason,reference_id,created_at) VALUES(?,?,'admin_reset',?,?)", (user_id, -previous, reference_id, now))
                if cursor.rowcount <= 0:
                    raise ValueError("Сброс этого баланса уже был обработан.")
            else:
                db.execute("INSERT INTO game_transactions(vk_id,amount,reason,reference_id,created_at) VALUES(?,?,'admin_reset',NULL,?)", (user_id, -previous, now))
            db.execute("UPDATE game_accounts SET balance=0,updated_at=? WHERE vk_id=?", (now, user_id))
        return {"previous_balance": previous, "balance": 0}

    def history(self, user_id: int, limit: int = 10) -> list[dict[str, Any]]:
        if user_id <= 0:
            return []
        safe_limit = max(1, min(limit, 50))
        with self.store._connect() as db:
            rows = db.execute("SELECT id,amount,reason,reference_id,created_at FROM game_transactions WHERE vk_id=? ORDER BY created_at DESC,id DESC LIMIT ?", (user_id, safe_limit)).fetchall()
        return [dict(row) for row in rows]
