from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from typing import Any


TIER_LEVELS = {"none": 0, "vip": 1, "prime": 2, "ultimate": 3}
TIER_NAMES = {0: "Без подписки", 1: "VIP", 2: "PRIME", 3: "ULTIMATE / SPONSOR"}
TIER_BADGES = {0: "", 1: "💎", 2: "🛡️", 3: "👑"}


class SubscriptionManager:
    """Persistent VK Donut subscription state and feature entitlement checks."""

    def __init__(
        self,
        database_path: str | Path,
        level_ids: dict[str, str] | None = None,
    ) -> None:
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        configured = level_ids or {
            "vip": os.getenv("VK_DONUT_LEVEL_VIP", ""),
            "prime": os.getenv("VK_DONUT_LEVEL_PRIME", ""),
            "ultimate": os.getenv("VK_DONUT_LEVEL_ULTIMATE", ""),
        }
        self.level_ids = {
            str(value): TIER_LEVELS[key]
            for key, value in configured.items()
            if key in TIER_LEVELS and key != "none" and str(value).strip()
        }
        with self._connect() as db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS subscriptions (
                    user_id INTEGER PRIMARY KEY,
                    tier INTEGER NOT NULL DEFAULT 0 CHECK(tier BETWEEN 0 AND 3),
                    status TEXT NOT NULL DEFAULT 'inactive',
                    level_id TEXT NOT NULL DEFAULT '',
                    expires_at REAL,
                    updated_at REAL NOT NULL,
                    last_event TEXT NOT NULL DEFAULT ''
                )
                """
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_subscriptions_tier "
                "ON subscriptions(tier, status, expires_at)"
            )

            db.execute(
                """
                CREATE TABLE IF NOT EXISTS donut_callback_events (
                    event_id TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    processed_at REAL NOT NULL
                )
                """
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_donut_callback_user "
                "ON donut_callback_events(user_id, processed_at)"
            )

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _event_object(payload: dict[str, Any]) -> dict[str, Any]:
        value = payload.get("object", {})
        return value if isinstance(value, dict) else {}

    @staticmethod
    def _timestamp(value: Any) -> float | None:
        if value in (None, ""):
            return None
        try:
            stamp = float(value)
        except (TypeError, ValueError):
            return None
        # VK callback timestamps are Unix seconds; reject implausible values.
        return stamp if stamp > 0 else None

    def apply_event(self, payload: dict[str, Any]) -> dict[str, Any]:
        event = str(payload.get("type", "")).strip()
        if event not in {
            "donut_subscription_create",
            "donut_subscription_prolonged",
            "donut_subscription_expired",
        }:
            return {"handled": False, "reason": "unsupported_event"}

        obj = self._event_object(payload)
        try:
            user_id = int(obj.get("user_id") or obj.get("id") or 0)
        except (TypeError, ValueError):
            user_id = 0
        if user_id <= 0:
            return {"handled": False, "reason": "missing_user_id"}

        # VK may retry Callback API deliveries. event_id makes retries idempotent.
        # The database write lock keeps the duplicate check and entitlement update atomic.
        event_id = str(payload.get("event_id") or "").strip()[:128]
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if event_id:
                duplicate = db.execute(
                    "SELECT user_id,event_type FROM donut_callback_events WHERE event_id=?",
                    (event_id,),
                ).fetchone()
                if duplicate is not None:
                    return {
                        "handled": True,
                        "duplicate": True,
                        "user_id": int(duplicate["user_id"]),
                        "event": str(duplicate["event_type"]),
                    }

            if event == "donut_subscription_expired":
                current = db.execute(
                    "SELECT expires_at,status FROM subscriptions WHERE user_id=?",
                    (user_id,),
                ).fetchone()
                if (
                    current is not None
                    and current["status"] == "active"
                    and current["expires_at"] is not None
                    and float(current["expires_at"]) > now
                ):
                    if event_id:
                        db.execute(
                            "INSERT INTO donut_callback_events(event_id,user_id,event_type,processed_at) "
                            "VALUES(?,?,?,?)",
                            (event_id, user_id, event, now),
                        )
                    return {
                        "handled": False,
                        "reason": "stale_expiry_event",
                        "user_id": user_id,
                    }
                db.execute(
                    """
                    INSERT INTO subscriptions(user_id,tier,status,level_id,expires_at,updated_at,last_event)
                    VALUES(?,0,'expired','',NULL,?,?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        tier=0,status='expired',level_id='',expires_at=NULL,
                        updated_at=excluded.updated_at,last_event=excluded.last_event
                    """,
                    (user_id, now, event),
                )
                if event_id:
                    db.execute(
                        "INSERT INTO donut_callback_events(event_id,user_id,event_type,processed_at) "
                        "VALUES(?,?,?,?)",
                        (event_id, user_id, event, now),
                    )
                return {"handled": True, "user_id": user_id, "tier": 0, "status": "expired"}

            level_id = str(
                obj.get("level_id") or obj.get("subscription_level_id") or ""
            ).strip()
            tier = self.level_ids.get(level_id)
            if tier is None:
                return {
                    "handled": False,
                    "reason": "unmapped_level_id",
                    "user_id": user_id,
                }

            expires_at = self._timestamp(
                obj.get("next_payment_date") or obj.get("expires_at") or obj.get("end_date")
            )
            db.execute(
                """
                INSERT INTO subscriptions(user_id,tier,status,level_id,expires_at,updated_at,last_event)
                VALUES(?,?,'active',?,?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET
                    tier=excluded.tier,status='active',level_id=excluded.level_id,
                    expires_at=excluded.expires_at,updated_at=excluded.updated_at,
                    last_event=excluded.last_event
                """,
                (user_id, tier, level_id, expires_at, now, event),
            )
            if event_id:
                db.execute(
                    "INSERT INTO donut_callback_events(event_id,user_id,event_type,processed_at) "
                    "VALUES(?,?,?,?)",
                    (event_id, user_id, event, now),
                )

        return {
            "handled": True,
            "user_id": user_id,
            "tier": tier,
            "tier_name": TIER_NAMES[tier],
            "status": "active",
            "expires_at": expires_at,
        }

    def get(self, user_id: int) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute(
                "SELECT user_id,tier,status,level_id,expires_at,updated_at,last_event "
                "FROM subscriptions WHERE user_id=?",
                (user_id,),
            ).fetchone()
        if row is None:
            return {
                "user_id": user_id, "tier": 0, "status": "inactive",
                "level_id": "", "expires_at": None, "badge": "",
                "tier_name": TIER_NAMES[0],
            }
        result = dict(row)
        # Expiry is enforced on reads too, even if VK's expiry callback is delayed.
        if result["status"] == "active" and result["expires_at"] is not None:
            if float(result["expires_at"]) <= time.time():
                result["tier"] = 0
                result["status"] = "expired"
                with self._connect() as db:
                    db.execute(
                        "UPDATE subscriptions SET tier=0,status='expired',updated_at=? WHERE user_id=?",
                        (time.time(), user_id),
                    )
        result["badge"] = TIER_BADGES[int(result["tier"])]
        result["tier_name"] = TIER_NAMES[int(result["tier"])]
        return result

    def has_tier(self, user_id: int, minimum_tier: int) -> bool:
        if minimum_tier not in (1, 2, 3):
            return False
        state = self.get(user_id)
        return state["status"] == "active" and int(state["tier"]) >= minimum_tier
