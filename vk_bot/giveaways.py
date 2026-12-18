from __future__ import annotations

import time
from typing import Any


STARTING_BALANCE = 1_500_000


class GiveawayManager:
    """Free-entry VK wall giveaways backed by the shared community database."""

    def __init__(self, store: Any) -> None:
        self.store = store

    def active_for_post(self, owner_id: int, post_id: int) -> dict[str, Any] | None:
        with self.store._connect() as db:
            row = db.execute(
                """
                SELECT id, owner_id, post_id, prize_amount, ends_at, status
                FROM giveaways
                WHERE owner_id = ? AND post_id = ? AND status = 'active'
                  AND (ends_at IS NULL OR ends_at > ?)
                ORDER BY id DESC LIMIT 1
                """,
                (owner_id, post_id, time.time()),
            ).fetchone()
        return dict(row) if row else None

    def register_entry(self, giveaway_id: int, user_id: int, comment_id: int) -> bool:
        """Return True only when this VK user was newly added."""
        with self.store._connect() as db:
            cursor = db.execute(
                """
                INSERT OR IGNORE INTO giveaway_entries
                    (giveaway_id, vk_id, comment_id, created_at)
                SELECT ?, ?, ?, ?
                WHERE EXISTS (
                    SELECT 1 FROM giveaways
                    WHERE id = ? AND status = 'active'
                      AND (ends_at IS NULL OR ends_at > ?)
                )
                """,
                (giveaway_id, user_id, comment_id, time.time(), giveaway_id, time.time()),
            )
            return cursor.rowcount > 0

    def comment_was_replied(self, comment_id: int) -> bool:
        with self.store._connect() as db:
            row = db.execute(
                "SELECT 1 FROM giveaway_comment_replies WHERE comment_id = ?",
                (comment_id,),
            ).fetchone()
        return row is not None

    def mark_comment_replied(self, comment_id: int, post_id: int) -> None:
        with self.store._connect() as db:
            db.execute(
                """
                INSERT OR IGNORE INTO giveaway_comment_replies
                    (comment_id, post_id, created_at)
                VALUES (?, ?, ?)
                """,
                (comment_id, post_id, time.time()),
            )

    def start_giveaway(
        self, owner_id: int, post_id: int, prize_amount: int,
        created_by: int, ends_at: float | None = None,
    ) -> int:
        if owner_id >= 0 or post_id <= 0 or prize_amount <= 0 or created_by <= 0:
            raise ValueError("Invalid giveaway parameters.")
        with self.store._connect() as db:
            existing = db.execute(
                "SELECT id FROM giveaways WHERE owner_id = ? AND post_id = ? AND status = 'active'",
                (owner_id, post_id),
            ).fetchone()
            if existing:
                raise ValueError("An active giveaway already exists for this post.")
            db.execute(
                """
                INSERT INTO giveaways
                    (owner_id, post_id, prize_amount, ends_at, status, created_by, created_at)
                VALUES (?, ?, ?, ?, 'active', ?, ?)
                """,
                (owner_id, post_id, prize_amount, ends_at, created_by, time.time()),
            )
            row = db.execute(
                "SELECT id FROM giveaways WHERE owner_id = ? AND post_id = ?",
                (owner_id, post_id),
            ).fetchone()
            if not row:
                raise RuntimeError("Giveaway was not saved.")
            return int(row["id"])

    def finish_giveaway(self, giveaway_id: int, winner_id: int) -> dict[str, Any]:
        """Close an entry period after an administrator selects an eligible entrant."""
        with self.store._connect() as db:
            giveaway = db.execute(
                "SELECT * FROM giveaways WHERE id = ? AND status = 'active'",
                (giveaway_id,),
            ).fetchone()
            if not giveaway:
                raise ValueError("Active giveaway not found.")
            entries = db.execute(
                "SELECT vk_id FROM giveaway_entries WHERE giveaway_id = ? ORDER BY vk_id",
                (giveaway_id,),
            ).fetchall()
            if not entries:
                db.execute(
                    "UPDATE giveaways SET status = 'closed_no_entries', closed_at = ? WHERE id = ?",
                    (time.time(), giveaway_id),
                )
                return {"status": "closed_no_entries", "winner_id": None}
            eligible_ids = {int(row["vk_id"]) for row in entries}
            if winner_id not in eligible_ids:
                raise ValueError("The selected winner is not a registered participant.")
            prize = int(giveaway["prize_amount"])
            now = time.time()
            account_cursor = db.execute(
                """
                INSERT INTO game_accounts (vk_id, balance, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (vk_id) DO NOTHING
                """,
                (winner_id, STARTING_BALANCE, now, now),
            )
            if account_cursor.rowcount > 0:
                db.execute(
                    """
                    INSERT OR IGNORE INTO game_transactions
                        (vk_id, amount, reason, reference_id, created_at)
                    VALUES (?, ?, 'registration_bonus', ?, ?)
                    """,
                    (winner_id, STARTING_BALANCE, winner_id, now),
                )
            cursor = db.execute(
                """
                INSERT OR IGNORE INTO game_transactions
                    (vk_id, amount, reason, reference_id, created_at)
                VALUES (?, ?, 'giveaway_prize', ?, ?)
                """,
                (winner_id, prize, giveaway_id, now),
            )
            if cursor.rowcount <= 0:
                raise ValueError("Приз этого розыгрыша уже выдан.")
            db.execute(
                "UPDATE game_accounts SET balance = balance + ?, updated_at = ? WHERE vk_id = ?",
                (prize, now, winner_id),
            )
            db.execute(
                "UPDATE giveaways SET status = 'finished', winner_id = ?, closed_at = ? WHERE id = ?",
                (winner_id, now, giveaway_id),
            )
            return {"status": "finished", "winner_id": winner_id, "prize_amount": prize}
