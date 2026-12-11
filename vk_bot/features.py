from __future__ import annotations

import json
import math
import os
import re
import shlex
import sqlite3
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

from vk_bot.system_roles import ROLE_GROUPS, SystemRoleManager
from vk_bot.ui import card, menu_command, success, warning
from vk_bot.subscriptions import SubscriptionManager
from vk_bot.economy import EconomyManager


PREFIXES = ("/", "!", "+", "-")
LINK_RE = re.compile(r"(https?://|www\.|vk\.com/)", re.IGNORECASE)


class CommunityStore:
    """Small SQLite store for chat settings, activity, moderation and tickets."""

    def __init__(self, path: str | None = None) -> None:
        configured = path or os.getenv("DATABASE_PATH", "data/zentrix.sqlite3")
        self.path = Path(configured)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS chat_settings (
                    peer_id INTEGER PRIMARY KEY,
                    automod_enabled INTEGER NOT NULL DEFAULT 1,
                    links_enabled INTEGER NOT NULL DEFAULT 1,
                    caps_enabled INTEGER NOT NULL DEFAULT 1,
                    blocked_words TEXT NOT NULL DEFAULT '[]'
                );
                CREATE TABLE IF NOT EXISTS user_stats (
                    peer_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    message_count INTEGER NOT NULL DEFAULT 0,
                    first_seen REAL NOT NULL,
                    last_seen REAL NOT NULL,
                    PRIMARY KEY (peer_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS activity_buckets (
                    peer_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    activity_day TEXT NOT NULL,
                    activity_hour INTEGER NOT NULL,
                    message_count INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (peer_id, user_id, activity_day, activity_hour)
                );
                CREATE INDEX IF NOT EXISTS idx_activity_buckets_user_day
                    ON activity_buckets(peer_id, user_id, activity_day);
                CREATE TABLE IF NOT EXISTS chat_command_prefixes (
                    peer_id INTEGER PRIMARY KEY,
                    prefix TEXT NOT NULL,
                    updated_by INTEGER NOT NULL,
                    updated_at REAL NOT NULL
                );
                                CREATE TABLE IF NOT EXISTS custom_commands (
                    peer_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    response TEXT NOT NULL,
                    created_by INTEGER NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (peer_id, name)
                );
                CREATE TABLE IF NOT EXISTS subscription_preferences (
                    user_id INTEGER NOT NULL,
                    option_key TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (user_id, option_key)
                );
                                CREATE TABLE IF NOT EXISTS warnings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    peer_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    moderator_id INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tickets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    peer_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    message TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at REAL NOT NULL,
                    closed_by INTEGER,
                    is_priority INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS chat_roles (
                    peer_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    role_key TEXT NOT NULL,
                    granted_by INTEGER NOT NULL,
                    granted_at REAL NOT NULL,
                    PRIMARY KEY (peer_id, user_id)
                );
                CREATE INDEX IF NOT EXISTS idx_chat_roles_peer
                    ON chat_roles(peer_id, role_key);
                CREATE TABLE IF NOT EXISTS custom_chat_roles (
                    peer_id INTEGER NOT NULL,
                    role_key TEXT NOT NULL,
                    name TEXT NOT NULL,
                    priority INTEGER NOT NULL CHECK(priority BETWEEN 1 AND 99),
                    permissions_json TEXT NOT NULL DEFAULT '[]',
                    created_by INTEGER NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (peer_id, role_key),
                    UNIQUE (peer_id, name)
                );
                CREATE TABLE IF NOT EXISTS appeals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    peer_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    warning_id INTEGER NOT NULL,
                    message TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at REAL NOT NULL,
                    reviewed_by INTEGER,
                    decision_note TEXT NOT NULL DEFAULT '',
                    reviewed_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_appeals_status
                    ON appeals(peer_id, status, id DESC);
                CREATE TABLE IF NOT EXISTS chat_bans (
                    peer_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    moderator_id INTEGER NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    expires_at REAL,
                    active INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY (peer_id, user_id)
                );
                CREATE INDEX IF NOT EXISTS idx_chat_bans_active
                    ON chat_bans(peer_id, active, expires_at);
                CREATE TABLE IF NOT EXISTS chat_rules (
                    peer_id INTEGER PRIMARY KEY,
                    rules TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS user_nicknames (
                    peer_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    nickname TEXT NOT NULL,
                    updated_by INTEGER NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (peer_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    peer_id INTEGER NOT NULL,
                    actor_id INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    target_id INTEGER,
                    details TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_stats_top
                    ON user_stats(peer_id, message_count DESC);
                CREATE INDEX IF NOT EXISTS idx_warnings_user
                    ON warnings(peer_id, user_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_tickets_status
                    ON tickets(peer_id, status, id DESC);
                CREATE TABLE IF NOT EXISTS ticket_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticket_id INTEGER NOT NULL,
                    peer_id INTEGER NOT NULL,
                    author_id INTEGER NOT NULL,
                    is_staff INTEGER NOT NULL DEFAULT 0,
                    message TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_ticket_messages
                    ON ticket_messages(peer_id, ticket_id, id);
                CREATE TABLE IF NOT EXISTS ticket_ratings (
                    ticket_id INTEGER PRIMARY KEY,
                    peer_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS staff_activity (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    vk_id INTEGER NOT NULL,
                    peer_id INTEGER NOT NULL,
                    action TEXT NOT NULL CHECK(action IN ('warning_issued','ticket_closed','ticket_rated')),
                    reference_id INTEGER NOT NULL,
                    value INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    UNIQUE(action, peer_id, reference_id)
                );
                CREATE INDEX IF NOT EXISTS idx_staff_activity_time
                    ON staff_activity(created_at, vk_id);
                """
            )
            columns = {row["name"] for row in db.execute("PRAGMA table_info(tickets)").fetchall()}
            from vk_bot.schema_v2 import migrate_schema_v2
            migrate_schema_v2(db)
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS user_registrations (
                    vk_id INTEGER PRIMARY KEY,
                    registered_at REAL NOT NULL,
                    source TEXT NOT NULL DEFAULT 'dm_start'
                );
                CREATE TABLE IF NOT EXISTS registration_prompts (
                    peer_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    last_prompt_at REAL NOT NULL,
                    PRIMARY KEY (peer_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS registration_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at REAL NOT NULL DEFAULT (unixepoch())
                );
                """
            )
            # Serialize the marker check and data copy across bot processes.
            db.execute("BEGIN IMMEDIATE")
            migrated = db.execute(
                "SELECT 1 FROM registration_migrations WHERE version=1"
            ).fetchone()
            if not migrated:
                # Copy legacy rows defensively: damaged timestamps must not block startup.
                user_columns = {
                    row["name"] for row in db.execute("PRAGMA table_info(users)")
                }
                if "vk_id" in user_columns:
                    if "created_at" in user_columns:
                        legacy_rows = db.execute(
                            "SELECT vk_id, created_at FROM users"
                        ).fetchall()
                    else:
                        legacy_rows = db.execute("SELECT vk_id FROM users").fetchall()
                    for legacy_row in legacy_rows:
                        try:
                            legacy_id = int(legacy_row["vk_id"])
                        except (TypeError, ValueError, OverflowError):
                            continue
                        if legacy_id <= 0:
                            continue
                        legacy_timestamp = time.time()
                        if "created_at" in user_columns:
                            try:
                                candidate = float(legacy_row["created_at"])
                                if math.isfinite(candidate) and candidate > 0:
                                    legacy_timestamp = candidate
                            except (TypeError, ValueError, OverflowError):
                                pass
                        db.execute(
                            """
                            INSERT OR IGNORE INTO user_registrations(vk_id, registered_at, source)
                            VALUES(?, ?, 'legacy')
                            """,
                            (legacy_id, legacy_timestamp),
                        )
                db.execute("INSERT INTO registration_migrations(version) VALUES (1)")
            if "is_priority" not in columns:
                db.execute("ALTER TABLE tickets ADD COLUMN is_priority INTEGER NOT NULL DEFAULT 0")

    def migrate_known_users(self) -> int:
        """Preserve access for accounts already known to ZENTRIX before registration."""
        migrated_count = 0
        with self._connect() as db:
            # The migration marker and row copies form one serialized transaction.
            db.execute("BEGIN IMMEDIATE")
            applied = db.execute(
                "SELECT 1 FROM registration_migrations WHERE version=2"
            ).fetchone()
            if applied:
                return 0

            sources = (
                ("users", "vk_id", "created_at"),
                ("user_stats", "user_id", "first_seen"),
                ("chat_members", "vk_id", None),
                ("chat_roles", "user_id", "granted_at"),
                ("system_role_assignments", "user_id", "granted_at"),
            )
            existing_tables = {
                row["name"]
                for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            for table, id_column, timestamp_column in sources:
                if table not in existing_tables:
                    continue
                columns = {
                    row["name"] for row in db.execute(f"PRAGMA table_info({table})")
                }
                if id_column not in columns:
                    continue
                if timestamp_column and timestamp_column in columns:
                    rows = db.execute(
                        f"SELECT {id_column}, {timestamp_column} FROM {table}"
                    ).fetchall()
                else:
                    rows = db.execute(f"SELECT {id_column} FROM {table}").fetchall()
                for row in rows:
                    try:
                        user_id = int(row[id_column])
                    except (TypeError, ValueError, OverflowError):
                        continue
                    if user_id <= 0:
                        continue
                    registered_at = time.time()
                    if timestamp_column and timestamp_column in columns:
                        try:
                            candidate_timestamp = float(row[timestamp_column])
                            if math.isfinite(candidate_timestamp) and candidate_timestamp > 0:
                                registered_at = candidate_timestamp
                        except (TypeError, ValueError, OverflowError):
                            # A malformed legacy timestamp must not block the remaining migration.
                            pass
                    cursor = db.execute(
                        """
                        INSERT OR IGNORE INTO user_registrations(vk_id, registered_at, source)
                        VALUES(?, ?, 'legacy')
                        """,
                        (user_id, registered_at),
                    )
                    migrated_count += max(0, cursor.rowcount)
            db.execute("INSERT INTO registration_migrations(version) VALUES (2)")
        return migrated_count

    def is_registered(self, user_id: int) -> bool:
        with self._connect() as db:
            row = db.execute(
                "SELECT 1 FROM user_registrations WHERE vk_id=?",
                (int(user_id),),
            ).fetchone()
        return row is not None

    def register_user(
        self, user_id: int, source: str = "dm_start", now: float | None = None
    ) -> bool:
        if int(user_id) <= 0:
            raise ValueError("VK user ID must be positive")
        stamp = time.time() if now is None else float(now)
        with self._connect() as db:
            cursor = db.execute(
                """
                INSERT OR IGNORE INTO user_registrations(vk_id, registered_at, source)
                VALUES(?,?,?)
                """,
                (int(user_id), stamp, str(source)[:32]),
            )
        return cursor.rowcount > 0

    def claim_registration_prompt(
        self,
        peer_id: int,
        user_id: int,
        cooldown_seconds: int = 86400,
        now: float | None = None,
    ) -> bool:
        """Atomically allow at most one registration reminder per cooldown window."""
        stamp = time.time() if now is None else float(now)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT last_prompt_at FROM registration_prompts WHERE peer_id=? AND user_id=?",
                (int(peer_id), int(user_id)),
            ).fetchone()
            if row and stamp - float(row["last_prompt_at"]) < max(1, int(cooldown_seconds)):
                return False
            db.execute(
                """
                INSERT INTO registration_prompts(peer_id, user_id, last_prompt_at)
                VALUES(?,?,?)
                ON CONFLICT(peer_id, user_id)
                DO UPDATE SET last_prompt_at=excluded.last_prompt_at
                """,
                (int(peer_id), int(user_id), stamp),
            )
        return True

    def release_registration_prompt(
        self,
        peer_id: int,
        user_id: int,
        claimed_at: float | None = None,
    ) -> bool:
        """Release only the failed reminder claim, preserving any newer claim."""
        with self._connect() as db:
            if claimed_at is None:
                cursor = db.execute(
                    "DELETE FROM registration_prompts WHERE peer_id=? AND user_id=?",
                    (int(peer_id), int(user_id)),
                )
            else:
                cursor = db.execute(
                    "DELETE FROM registration_prompts "
                    "WHERE peer_id=? AND user_id=? AND last_prompt_at=?",
                    (int(peer_id), int(user_id), float(claimed_at)),
                )
        return cursor.rowcount > 0

    def active_chat_peer_ids(self) -> list[int]:
        """Return active VK group conversation peer IDs known to ZENTRIX."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT peer_id FROM chats WHERE is_active=1 AND peer_id>=2000000000 "
                "ORDER BY peer_id"
            ).fetchall()
        return [int(row["peer_id"]) for row in rows]

    def get_settings(self, peer_id: int) -> dict[str, Any]:
        with self._connect() as db:
            db.execute("INSERT OR IGNORE INTO chat_settings(peer_id) VALUES (?)", (peer_id,))
            row = db.execute("SELECT * FROM chat_settings WHERE peer_id=?", (peer_id,)).fetchone()
        settings = dict(row)
        settings["blocked_words"] = json.loads(settings["blocked_words"])
        return settings

    def set_setting(self, peer_id: int, field: str, enabled: bool) -> None:
        if field not in {"automod_enabled", "links_enabled", "caps_enabled"}:
            raise ValueError("Unsupported chat setting")
        with self._connect() as db:
            db.execute("INSERT OR IGNORE INTO chat_settings(peer_id) VALUES (?)", (peer_id,))
            db.execute(f"UPDATE chat_settings SET {field}=? WHERE peer_id=?", (int(enabled), peer_id))

    def change_blocked_word(self, peer_id: int, word: str, add: bool) -> bool:
        normalized = word.strip().casefold()
        if not normalized or len(normalized) > 48:
            return False
        settings = self.get_settings(peer_id)
        words = settings["blocked_words"]
        if add and normalized not in words:
            words.append(normalized)
        elif not add and normalized in words:
            words.remove(normalized)
        else:
            return False
        with self._connect() as db:
            db.execute(
                "UPDATE chat_settings SET blocked_words=? WHERE peer_id=?",
                (json.dumps(words, ensure_ascii=False), peer_id),
            )
        return True

    def record_message(self, peer_id: int, user_id: int, now: float | None = None) -> None:
        stamp = now or time.time()
        with self._connect() as db:
            db.execute(
                """
                INSERT INTO user_stats(peer_id,user_id,message_count,first_seen,last_seen)
                VALUES(?,?,1,?,?)
                ON CONFLICT(peer_id,user_id) DO UPDATE SET
                    message_count=message_count+1,last_seen=excluded.last_seen
                """,
                (peer_id, user_id, stamp, stamp),
            )
            db.execute(
                "INSERT INTO users(vk_id, msg_count) VALUES(?, 1) "
                "ON CONFLICT(vk_id) DO UPDATE SET msg_count=msg_count+1, updated_at=excluded.updated_at",
                (user_id,),
            )
            db.execute(
                "INSERT OR IGNORE INTO chats(peer_id, is_active) VALUES(?, 1)",
                (peer_id,),
            )
            db.execute(
                "INSERT INTO chat_members(peer_id, vk_id, last_msg_at) VALUES(?,?,?) "
                "ON CONFLICT(peer_id, vk_id) DO UPDATE SET last_msg_at=excluded.last_msg_at",
                (peer_id, user_id, stamp),
            )
            local = time.localtime(stamp)
            activity_day = time.strftime("%Y-%m-%d", local)
            activity_hour = int(local.tm_hour)
            db.execute(
                """
                INSERT INTO activity_buckets(peer_id,user_id,activity_day,activity_hour,message_count)
                VALUES(?,?,?,?,1)
                ON CONFLICT(peer_id,user_id,activity_day,activity_hour)
                DO UPDATE SET message_count=message_count+1
                """,
                (peer_id, user_id, activity_day, activity_hour),
            )

    def activity_by_hour(self, peer_id: int, user_id: int, days: int = 7) -> list[dict[str, int]]:
        cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
        with self._connect() as db:
            rows = db.execute(
                "SELECT activity_hour, SUM(message_count) AS messages FROM activity_buckets "
                "WHERE peer_id=? AND user_id=? AND activity_day>=? "
                "GROUP BY activity_hour ORDER BY activity_hour",
                (peer_id, user_id, cutoff),
            ).fetchall()
        return [{"hour": int(row["activity_hour"]), "messages": int(row["messages"])} for row in rows]

    def activity_by_day(self, peer_id: int, user_id: int, days: int = 7) -> list[dict[str, Any]]:
        cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
        with self._connect() as db:
            rows = db.execute(
                "SELECT activity_day, SUM(message_count) AS messages FROM activity_buckets "
                "WHERE peer_id=? AND user_id=? AND activity_day>=? "
                "GROUP BY activity_day ORDER BY activity_day DESC LIMIT ?",
                (peer_id, user_id, cutoff, max(1, min(days, 30))),
            ).fetchall()
        return [{"day": str(row["activity_day"]), "messages": int(row["messages"])} for row in rows]

    SUBSCRIPTION_OPTIONS = {"profile_badge", "extended_stats", "ticket_priority"}

    def command_prefix(self, peer_id: int) -> str | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT prefix FROM chat_command_prefixes WHERE peer_id=?", (peer_id,)
            ).fetchone()
        return str(row["prefix"]) if row else None

    def set_command_prefix(self, peer_id: int, prefix: str, actor_id: int) -> None:
        value = prefix.strip()
        if not value or len(value) > 3 or any(char.isspace() for char in value):
            raise ValueError("Префикс должен содержать от 1 до 3 символов без пробелов.")
        if value in PREFIXES:
            raise ValueError("Этот префикс уже используется по умолчанию.")
        with self._connect() as db:
            db.execute(
                "INSERT INTO chat_command_prefixes(peer_id,prefix,updated_by,updated_at) "
                "VALUES(?,?,?,?) ON CONFLICT(peer_id) DO UPDATE SET "
                "prefix=excluded.prefix,updated_by=excluded.updated_by,updated_at=excluded.updated_at",
                (peer_id, value, actor_id, time.time()),
            )

    def reset_command_prefix(self, peer_id: int) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM chat_command_prefixes WHERE peer_id=?", (peer_id,))

    def subscription_option(self, user_id: int, option_key: str) -> bool:
        if option_key not in self.SUBSCRIPTION_OPTIONS:
            raise ValueError("Unsupported subscription option")
        with self._connect() as db:
            row = db.execute(
                "SELECT enabled FROM subscription_preferences WHERE user_id=? AND option_key=?",
                (user_id, option_key),
            ).fetchone()
        return bool(row["enabled"]) if row else True

    def set_subscription_option(self, user_id: int, option_key: str, enabled: bool) -> None:
        if option_key not in self.SUBSCRIPTION_OPTIONS:
            raise ValueError("Unsupported subscription option")
        with self._connect() as db:
            db.execute(
                "INSERT INTO subscription_preferences(user_id,option_key,enabled,updated_at) "
                "VALUES(?,?,?,?) ON CONFLICT(user_id,option_key) DO UPDATE SET "
                "enabled=excluded.enabled,updated_at=excluded.updated_at",
                (user_id, option_key, int(enabled), time.time()),
            )

    def user_stats(self, peer_id: int, user_id: int) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM user_stats WHERE peer_id=? AND user_id=?",
                (peer_id, user_id),
            ).fetchone()
        return dict(row) if row else None

    def inactive_users(
        self, peer_id: int, days: int = 7, limit: int = 15,
    ) -> list[dict[str, Any]]:
        cutoff = time.time() - days * 86400
        with self._connect() as db:
            rows = db.execute(
                "SELECT user_id,message_count,last_seen FROM user_stats "
                "WHERE peer_id=? AND last_seen<? ORDER BY last_seen ASC LIMIT ?",
                (peer_id, cutoff, max(1, min(limit, 30))),
            ).fetchall()
        return [dict(row) for row in rows]

    def active_users(
        self, peer_id: int, hours: int = 24, limit: int = 15,
    ) -> list[dict[str, Any]]:
        cutoff = time.time() - hours * 3600
        with self._connect() as db:
            rows = db.execute(
                "SELECT user_id,message_count,last_seen FROM user_stats "
                "WHERE peer_id=? AND last_seen>=? ORDER BY message_count DESC LIMIT ?",
                (peer_id, cutoff, max(1, min(limit, 30))),
            ).fetchall()
        return [dict(row) for row in rows]

    def activity_summary(self, peer_id: int) -> dict[str, int]:
        now = time.time()
        with self._connect() as db:
            row = db.execute(
                "SELECT COUNT(*) AS users, COALESCE(SUM(message_count),0) AS messages, "
                "SUM(CASE WHEN last_seen>=? THEN 1 ELSE 0 END) AS active_24h, "
                "SUM(CASE WHEN last_seen>=? THEN 1 ELSE 0 END) AS active_7d "
                "FROM user_stats WHERE peer_id=?",
                (now - 86400, now - 7 * 86400, peer_id),
            ).fetchone()
        return {
            "users": int(row["users"] or 0),
            "messages": int(row["messages"] or 0),
            "active_24h": int(row["active_24h"] or 0),
            "active_7d": int(row["active_7d"] or 0),
        }

    def top_users(self, peer_id: int, limit: int = 5) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT user_id,message_count FROM user_stats WHERE peer_id=? "
                "ORDER BY message_count DESC,user_id ASC LIMIT ?",
                (peer_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def add_warning(self, peer_id: int, user_id: int, moderator_id: int, reason: str) -> int:
        stamp = time.time()
        with self._connect() as db:
            cursor = db.execute(
                "INSERT INTO warnings(peer_id,user_id,moderator_id,reason,created_at) VALUES(?,?,?,?,?)",
                (peer_id, user_id, moderator_id, reason[:300], stamp),
            )
            warning_id = int(cursor.lastrowid)
            db.execute(
                "INSERT INTO staff_activity(vk_id,peer_id,action,reference_id,value,created_at) "
                "VALUES(?,?,'warning_issued',?,1,?)",
                (moderator_id, peer_id, warning_id, stamp),
            )
            return warning_id

    def warnings(self, peer_id: int, user_id: int, limit: int = 10) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT id,moderator_id,reason,created_at FROM warnings "
                "WHERE peer_id=? AND user_id=? ORDER BY id DESC LIMIT ?",
                (peer_id, user_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def clear_warnings(self, peer_id: int, user_id: int) -> int:
        with self._connect() as db:
            cursor = db.execute(
                "DELETE FROM warnings WHERE peer_id=? AND user_id=?",
                (peer_id, user_id),
            )
            return cursor.rowcount

    def create_ticket(self, peer_id: int, user_id: int, message: str, is_priority: bool = False) -> int:
        with self._connect() as db:
            cursor = db.execute(
                "INSERT INTO tickets(peer_id,user_id,message,created_at,is_priority) VALUES(?,?,?,?,?)",
                (peer_id, user_id, message[:1000], time.time(), int(is_priority)),
            )
            return int(cursor.lastrowid)

    def ticket_by_id(self, ticket_id: int) -> dict[str, Any] | None:
        """Find a ticket by its globally unique ID and include its stored peer scope."""
        with self._connect() as db:
            row = db.execute("SELECT peer_id FROM tickets WHERE id=?", (ticket_id,)).fetchone()
        return self.ticket(int(row["peer_id"]), ticket_id) if row else None

    def open_tickets_all(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT id,peer_id,user_id,message,created_at,is_priority FROM tickets "
                "WHERE status='open' ORDER BY is_priority DESC,id ASC LIMIT ?",
                (max(1, min(limit, 50)),),
            ).fetchall()
        return [dict(row) for row in rows]

    def add_ticket_message_by_id(self, ticket_id: int, author_id: int, message: str, is_staff: bool) -> bool:
        ticket = self.ticket_by_id(ticket_id)
        return bool(ticket and self.add_ticket_message(int(ticket["peer_id"]), ticket_id, author_id, message, is_staff))

    def rate_ticket_by_id(self, ticket_id: int, user_id: int, rating: int) -> tuple[bool, str]:
        ticket = self.ticket_by_id(ticket_id)
        return self.rate_ticket(int(ticket["peer_id"]), ticket_id, user_id, rating) if ticket else (False, "Тикет не найден.")

    def close_ticket_by_id(self, ticket_id: int, moderator_id: int) -> bool:
        ticket = self.ticket_by_id(ticket_id)
        return bool(ticket and self.close_ticket(int(ticket["peer_id"]), ticket_id, moderator_id))

    def open_tickets(self, peer_id: int, limit: int = 10) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT id,user_id,message,created_at,is_priority FROM tickets "
                "WHERE peer_id=? AND status='open' ORDER BY is_priority DESC,id ASC LIMIT ?",
                (peer_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def ticket(self, peer_id: int, ticket_id: int) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM tickets WHERE peer_id=? AND id=?",
                (peer_id, ticket_id),
            ).fetchone()
            if row is None:
                return None
            result = dict(row)
            messages = db.execute(
                "SELECT author_id,is_staff,message,created_at FROM ticket_messages "
                "WHERE peer_id=? AND ticket_id=? ORDER BY id",
                (peer_id, ticket_id),
            ).fetchall()
            rating = db.execute(
                "SELECT rating FROM ticket_ratings WHERE peer_id=? AND ticket_id=?",
                (peer_id, ticket_id),
            ).fetchone()
        result["messages"] = [dict(item) for item in messages]
        result["rating"] = int(rating["rating"]) if rating else None
        return result

    def add_ticket_message(
        self, peer_id: int, ticket_id: int, author_id: int, message: str, is_staff: bool
    ) -> bool:
        body = message.strip()
        if not body or len(body) > 1000:
            return False
        with self._connect() as db:
            ticket = db.execute(
                "SELECT status FROM tickets WHERE peer_id=? AND id=?",
                (peer_id, ticket_id),
            ).fetchone()
            if ticket is None or ticket["status"] != "open":
                return False
            db.execute(
                "INSERT INTO ticket_messages(ticket_id,peer_id,author_id,is_staff,message,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (ticket_id, peer_id, author_id, int(is_staff), body, time.time()),
            )
        return True

    def rate_ticket(self, peer_id: int, ticket_id: int, user_id: int, rating: int) -> tuple[bool, str]:
        if not 1 <= rating <= 5:
            return False, "Оценка должна быть от 1 до 5."
        stamp = time.time()
        with self._connect() as db:
            ticket = db.execute(
                "SELECT user_id,status,closed_by FROM tickets WHERE peer_id=? AND id=?",
                (peer_id, ticket_id),
            ).fetchone()
            if ticket is None:
                return False, "Тикет не найден в этой беседе."
            if int(ticket["user_id"]) != user_id:
                return False, "Оценить этот тикет может только его автор."
            if ticket["status"] != "closed":
                return False, "Оценка доступна после закрытия тикета."
            db.execute(
                "INSERT INTO ticket_ratings(ticket_id,peer_id,user_id,rating,created_at) "
                "VALUES(?,?,?,?,?) ON CONFLICT(ticket_id) DO UPDATE SET "
                "rating=excluded.rating,created_at=excluded.created_at",
                (ticket_id, peer_id, user_id, rating, stamp),
            )
            moderator_id = int(ticket["closed_by"] or 0)
            if moderator_id > 0:
                db.execute(
                    "INSERT INTO staff_activity(vk_id,peer_id,action,reference_id,value,created_at) "
                    "VALUES(?,?,'ticket_rated',?,?,?) "
                    "ON CONFLICT(action,peer_id,reference_id) DO UPDATE SET "
                    "vk_id=excluded.vk_id,value=excluded.value,created_at=excluded.created_at",
                    (moderator_id, peer_id, ticket_id, rating, stamp),
                )
        return True, "Спасибо! Оценка ответа сохранена."

    def close_ticket(self, peer_id: int, ticket_id: int, moderator_id: int) -> bool:
        stamp = time.time()
        with self._connect() as db:
            cursor = db.execute(
                "UPDATE tickets SET status='closed',closed_by=? "
                "WHERE id=? AND peer_id=? AND status='open'",
                (moderator_id, ticket_id, peer_id),
            )
            if cursor.rowcount:
                db.execute(
                    "INSERT INTO staff_activity(vk_id,peer_id,action,reference_id,value,created_at) "
                    "VALUES(?,?,'ticket_closed',?,1,?)",
                    (moderator_id, peer_id, ticket_id, stamp),
                )
            return cursor.rowcount > 0

    CHAT_ROLE_LEVELS = {
        "member": 0,
        "helper": 20,
        "moderator": 40,
        "senior_moderator": 60,
        "administrator": 80,
        "owner": 100,
    }

    CHAT_ROLE_NAMES = {
        "member": "Участник",
        "helper": "Помощник",
        "moderator": "Модератор",
        "senior_moderator": "Старший модератор",
        "administrator": "Администратор",
        "owner": "Владелец беседы",
    }

    CHAT_PERMISSION_KEYS = {
        "moderation.read", "support.view", "moderation.review", "appeals.review",
        "moderation.manage", "chat.manage", "settings.manage", "audit.view",
    }

    def custom_chat_role(self, peer_id: int, role_key: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM custom_chat_roles WHERE peer_id=? AND role_key=?",
                (peer_id, role_key.casefold()),
            ).fetchone()
        if not row:
            return None
        result = dict(row)
        result["permissions"] = json.loads(result.pop("permissions_json"))
        return result

    def list_custom_chat_roles(self, peer_id: int) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT role_key,name,priority,permissions_json FROM custom_chat_roles "
                "WHERE peer_id=? ORDER BY priority DESC, name LIMIT 50",
                (peer_id,),
            ).fetchall()
        return [
            {
                "role_key": str(row["role_key"]),
                "name": str(row["name"]),
                "priority": int(row["priority"]),
                "permissions": json.loads(row["permissions_json"]),
            }
            for row in rows
        ]

    def create_custom_chat_role(
        self, peer_id: int, role_key: str, name: str, priority: int,
        permissions: list[str], actor_id: int,
    ) -> None:
        key = role_key.strip().casefold()
        label = name.strip()
        allowed = set(self.CHAT_PERMISSION_KEYS)
        normalized = sorted(set(permissions))
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,23}", key):
            raise ValueError("Ключ роли: 2–24 латинских символа, цифры или _.")
        if key in self.CHAT_ROLE_LEVELS or key in {"owner", "member"}:
            raise ValueError("Этот ключ уже занят системной ролью.")
        if len(label) < 2 or len(label) > 32:
            raise ValueError("Название роли должно содержать от 2 до 32 символов.")
        if not isinstance(priority, int) or not 1 <= priority <= 99:
            raise ValueError("Приоритет собственной роли должен быть от 1 до 99. Приоритет 100 закреплён за владельцем.")
        if not set(normalized).issubset(allowed):
            raise ValueError("В списке есть неизвестное разрешение.")
        with self._connect() as db:
            try:
                db.execute(
                    "INSERT INTO custom_chat_roles(peer_id,role_key,name,priority,permissions_json,created_by,created_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (peer_id, key, label, priority, json.dumps(normalized), actor_id, time.time()),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("Роль с таким ключом или названием уже существует.") from exc

    def delete_custom_chat_role(self, peer_id: int, role_key: str) -> bool:
        key = role_key.strip().casefold()
        with self._connect() as db:
            assigned = db.execute(
                "SELECT 1 FROM chat_roles WHERE peer_id=? AND role_key=? LIMIT 1",
                (peer_id, key),
            ).fetchone()
            if assigned:
                return False
            cursor = db.execute(
                "DELETE FROM custom_chat_roles WHERE peer_id=? AND role_key=?",
                (peer_id, key),
            )
        return cursor.rowcount > 0

    def chat_role(self, peer_id: int, user_id: int) -> str:
        with self._connect() as db:
            row = db.execute(
                "SELECT role_key FROM chat_roles WHERE peer_id=? AND user_id=?",
                (peer_id, user_id),
            ).fetchone()
        return str(row["role_key"]) if row else "member"

    def chat_role_level(self, peer_id: int, user_id: int) -> int:
        key = self.chat_role(peer_id, user_id)
        custom = self.custom_chat_role(peer_id, key) if key not in self.CHAT_ROLE_LEVELS else None
        return int(custom["priority"]) if custom else self.CHAT_ROLE_LEVELS.get(key, 0)

    def chat_role_name(self, peer_id: int, role_key: str) -> str:
        custom = self.custom_chat_role(peer_id, role_key) if role_key not in self.CHAT_ROLE_NAMES else None
        return str(custom["name"]) if custom else self.CHAT_ROLE_NAMES.get(role_key, "Участник")

    def has_chat_permission(self, peer_id: int, user_id: int, permission: str) -> bool:
        role_key = self.chat_role(peer_id, user_id)
        custom = self.custom_chat_role(peer_id, role_key) if role_key not in self.CHAT_ROLE_LEVELS else None
        thresholds = {
            "moderation.read": 20,
            "support.view": 20,
            "moderation.review": 40,
            "appeals.review": 40,
            "moderation.manage": 60,
            "chat.manage": 80,
            "settings.manage": 80,
            "audit.view": 60,
        }
        if custom is not None:
            return (
                permission in custom["permissions"]
                and int(custom["priority"]) >= thresholds.get(permission, 101)
            )
        level = self.chat_role_level(peer_id, user_id)
        return level >= thresholds.get(permission, 101)

    def set_chat_role(self, peer_id: int, user_id: int, role_key: str, actor_id: int) -> None:
        key = role_key.casefold()
        if key == "member":
            with self._connect() as db:
                db.execute(
                    "DELETE FROM chat_roles WHERE peer_id=? AND user_id=?",
                    (peer_id, user_id),
                )
            return
        if key == "owner" or (
            key not in self.CHAT_ROLE_LEVELS and self.custom_chat_role(peer_id, key) is None
        ):
            raise ValueError("This conversation role cannot be assigned.")
        with self._connect() as db:
            db.execute(
                "INSERT INTO chat_roles(peer_id,user_id,role_key,granted_by,granted_at) "
                "VALUES(?,?,?,?,?) ON CONFLICT(peer_id,user_id) DO UPDATE SET "
                "role_key=excluded.role_key,granted_by=excluded.granted_by,granted_at=excluded.granted_at",
                (peer_id, user_id, key, actor_id, time.time()),
            )

    def chat_role_assignments(self, peer_id: int, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT user_id,role_key,granted_by,granted_at FROM chat_roles "
                "WHERE peer_id=? ORDER BY granted_at DESC LIMIT ?",
                (peer_id, max(1, min(limit, 50))),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["name"] = self.chat_role_name(peer_id, item["role_key"])
            item["priority"] = self.chat_role_level_for_key(peer_id, item["role_key"])
            result.append(item)
        return sorted(result, key=lambda item: (-item["priority"], -item["granted_at"]))

    def chat_role_level_for_key(self, peer_id: int, role_key: str) -> int:
        custom = self.custom_chat_role(peer_id, role_key) if role_key not in self.CHAT_ROLE_LEVELS else None
        return int(custom["priority"]) if custom else self.CHAT_ROLE_LEVELS.get(role_key, 0)

    def warning_belongs_to(self, peer_id: int, user_id: int, warning_id: int) -> bool:
        with self._connect() as db:
            row = db.execute(
                "SELECT 1 FROM warnings WHERE id=? AND peer_id=? AND user_id=?",
                (warning_id, peer_id, user_id),
            ).fetchone()
        return row is not None

    def create_appeal(self, peer_id: int, user_id: int, warning_id: int, message: str) -> int:
        with self._connect() as db:
            cursor = db.execute(
                "INSERT INTO appeals(peer_id,user_id,warning_id,message,created_at) VALUES(?,?,?,?,?)",
                (peer_id, user_id, warning_id, message[:1000], time.time()),
            )
            return int(cursor.lastrowid)

    def open_appeals(self, peer_id: int, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT id,user_id,warning_id,message,created_at FROM appeals "
                "WHERE peer_id=? AND status='open' ORDER BY id DESC LIMIT ?",
                (peer_id, max(1, min(limit, 50))),
            ).fetchall()
        return [dict(row) for row in rows]

    def decide_appeal(
        self, peer_id: int, appeal_id: int, reviewer_id: int,
        accepted: bool, note: str = "",
    ) -> bool:
        with self._connect() as db:
            row = db.execute(
                "SELECT warning_id FROM appeals WHERE id=? AND peer_id=? AND status='open'",
                (appeal_id, peer_id),
            ).fetchone()
            if row is None:
                return False
            if accepted:
                db.execute(
                    "DELETE FROM warnings WHERE id=? AND peer_id=?",
                    (row["warning_id"], peer_id),
                )
            cursor = db.execute(
                "UPDATE appeals SET status=?,reviewed_by=?,decision_note=?,reviewed_at=? "
                "WHERE id=? AND peer_id=? AND status='open'",
                ("accepted" if accepted else "rejected", reviewer_id, note[:300],
                 time.time(), appeal_id, peer_id),
            )
        return cursor.rowcount > 0

    def add_ban(
        self, peer_id: int, user_id: int, moderator_id: int, reason: str = "",
        expires_at: float | None = None,
    ) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO chat_bans(peer_id,user_id,moderator_id,reason,created_at,expires_at,active) "
                "VALUES(?,?,?,?,?,?,1) ON CONFLICT(peer_id,user_id) DO UPDATE SET "
                "moderator_id=excluded.moderator_id,reason=excluded.reason,"
                "created_at=excluded.created_at,expires_at=excluded.expires_at,active=1",
                (peer_id, user_id, moderator_id, reason[:300], time.time(), expires_at),
            )

    def active_ban(self, peer_id: int, user_id: int) -> dict[str, Any] | None:
        now = time.time()
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM chat_bans WHERE peer_id=? AND user_id=? AND active=1",
                (peer_id, user_id),
            ).fetchone()
            if row and row["expires_at"] is not None and float(row["expires_at"]) <= now:
                db.execute(
                    "UPDATE chat_bans SET active=0 WHERE peer_id=? AND user_id=?",
                    (peer_id, user_id),
                )
                return None
        return dict(row) if row else None

    def remove_ban(self, peer_id: int, user_id: int) -> bool:
        with self._connect() as db:
            cursor = db.execute(
                "UPDATE chat_bans SET active=0 WHERE peer_id=? AND user_id=? AND active=1",
                (peer_id, user_id),
            )
        return cursor.rowcount > 0

    def active_bans(self, peer_id: int, limit: int = 20) -> list[dict[str, Any]]:
        now = time.time()
        with self._connect() as db:
            db.execute(
                "UPDATE chat_bans SET active=0 WHERE peer_id=? AND active=1 "
                "AND expires_at IS NOT NULL AND expires_at<=?",
                (peer_id, now),
            )
            rows = db.execute(
                "SELECT user_id,moderator_id,reason,created_at,expires_at "
                "FROM chat_bans WHERE peer_id=? AND active=1 ORDER BY created_at DESC LIMIT ?",
                (peer_id, max(1, min(limit, 50))),
            ).fetchall()
        return [dict(row) for row in rows]

    def set_chat_rules(self, peer_id: int, rules: str) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO chat_rules(peer_id,rules) VALUES(?,?) "
                "ON CONFLICT(peer_id) DO UPDATE SET rules=excluded.rules",
                (peer_id, rules[:2000]),
            )

    def get_chat_rules(self, peer_id: int) -> str:
        with self._connect() as db:
            row = db.execute("SELECT rules FROM chat_rules WHERE peer_id=?", (peer_id,)).fetchone()
        return str(row["rules"]) if row else ""

    def set_nickname(self, peer_id: int, user_id: int, nickname: str, actor_id: int) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO user_nicknames(peer_id,user_id,nickname,updated_by,updated_at) "
                "VALUES(?,?,?,?,?) ON CONFLICT(peer_id,user_id) DO UPDATE SET "
                "nickname=excluded.nickname,updated_by=excluded.updated_by,updated_at=excluded.updated_at",
                (peer_id, user_id, nickname[:32], actor_id, time.time()),
            )

    def get_nickname(self, peer_id: int, user_id: int) -> str | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT nickname FROM user_nicknames WHERE peer_id=? AND user_id=?",
                (peer_id, user_id),
            ).fetchone()
        return str(row["nickname"]) if row else None

    def delete_nickname(self, peer_id: int, user_id: int) -> bool:
        with self._connect() as db:
            cursor = db.execute(
                "DELETE FROM user_nicknames WHERE peer_id=? AND user_id=?",
                (peer_id, user_id),
            )
        return cursor.rowcount > 0

    CUSTOM_COMMAND_RESERVED = {
        "help", "start", "ping", "stats", "me", "rank", "top", "active", "inactive",
        "chatstats", "report", "ticket", "ticketmsg", "ticketrate", "tickets",
        "ticketclose", "ticketreply", "automod", "links", "caps", "badword", "warn",
        "warnings", "clearwarn", "kick", "ban", "unban", "bans", "appeal", "appeals",
        "appealaccept", "appealreject", "role", "roles", "sysroles", "myroles",
        "sysrole", "members", "admins", "who", "rules", "setrules", "delrules",
        "nick", "setnick", "delnick", "settings", "audit", "vip", "profile",
        "statsplus", "antiraid", "raidstatus", "customcmd", "game", "balance", "work", "oil", "topmoney",
    }

    def set_custom_command(self, peer_id: int, name: str, response: str, actor_id: int) -> None:
        key = name.strip().casefold()
        body = response.strip()
        if not re.fullmatch(r"[a-zа-яё0-9_]{2,24}", key):
            raise ValueError("Имя команды: 2–24 символа, буквы, цифры или _.")
        if key in self.CUSTOM_COMMAND_RESERVED:
            raise ValueError("Это имя уже занято системной командой.")
        if not body or len(body) > 1000:
            raise ValueError("Ответ должен содержать от 1 до 1000 символов.")
        with self._connect() as db:
            db.execute(
                "INSERT INTO custom_commands(peer_id,name,response,created_by,updated_at) "
                "VALUES(?,?,?,?,?) ON CONFLICT(peer_id,name) DO UPDATE SET "
                "response=excluded.response,created_by=excluded.created_by,updated_at=excluded.updated_at",
                (peer_id, key, body, actor_id, time.time()),
            )

    def get_custom_command(self, peer_id: int, name: str) -> str | None:
        key = name.strip().casefold()
        with self._connect() as db:
            row = db.execute(
                "SELECT response FROM custom_commands WHERE peer_id=? AND name=?",
                (peer_id, key),
            ).fetchone()
        return str(row["response"]) if row else None

    def delete_custom_command(self, peer_id: int, name: str) -> bool:
        with self._connect() as db:
            cursor = db.execute(
                "DELETE FROM custom_commands WHERE peer_id=? AND name=?",
                (peer_id, name.strip().casefold()),
            )
        return cursor.rowcount > 0

    def list_custom_commands(self, peer_id: int, limit: int = 30) -> list[dict[str, str]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT name,response FROM custom_commands WHERE peer_id=? ORDER BY name LIMIT ?",
                (peer_id, max(1, min(limit, 50))),
            ).fetchall()
        return [{"name": str(row["name"]), "response": str(row["response"])} for row in rows]

    def recent_audit(self, peer_id: int, limit: int = 10) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT actor_id,action,target_id,details,created_at FROM audit_logs "
                "WHERE peer_id=? ORDER BY id DESC LIMIT ?",
                (peer_id, max(1, min(limit, 50))),
            ).fetchall()
        return [dict(row) for row in rows]

    def dashboard_summary(self, peer_id: int) -> dict[str, Any]:
        settings = self.get_settings(peer_id)
        with self._connect() as db:
            stats = db.execute(
                "SELECT COUNT(*) AS users, COALESCE(SUM(message_count),0) AS messages "
                "FROM user_stats WHERE peer_id=?",
                (peer_id,),
            ).fetchone()
            warnings = db.execute(
                "SELECT COUNT(*) AS total FROM warnings WHERE peer_id=?",
                (peer_id,),
            ).fetchone()["total"]
            tickets = db.execute(
                "SELECT COUNT(*) AS total FROM tickets WHERE peer_id=? AND status='open'",
                (peer_id,),
            ).fetchone()["total"]
        return {
            "peer_id": peer_id,
            "users_tracked": int(stats["users"]),
            "messages_tracked": int(stats["messages"]),
            "warnings_total": int(warnings),
            "open_tickets": int(tickets),
            "automod_enabled": bool(settings["automod_enabled"]),
            "links_enabled": bool(settings["links_enabled"]),
            "caps_enabled": bool(settings["caps_enabled"]),
            "blocked_words_count": len(settings["blocked_words"]),
            "top_users": self.top_users(peer_id, limit=5),
            "recent_audit": self.recent_audit(peer_id, limit=8),
        }

    def audit(self, peer_id: int, actor_id: int, action: str, target_id: int | None = None, details: str = "") -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO audit_logs(peer_id,actor_id,action,target_id,details,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (peer_id, actor_id, action, target_id, details[:500], time.time()),
            )


class VKCommunityFeatures:
    """Grand-inspired community management features with original ZENTRIX behavior."""

    def __init__(self, store: CommunityStore | None = None) -> None:
        self.store = store or CommunityStore()
        self.system_roles = SystemRoleManager(self.store.path)
        self.store.migrate_known_users()
        self.subscriptions = SubscriptionManager(self.store.path)
        self.economy = EconomyManager(self.store.path)
        self._message_times: dict[tuple[int, int], deque[float]] = defaultdict(deque)
        self._recent_texts: dict[tuple[int, int], deque[tuple[float, str]]] = defaultdict(deque)
        self._automod_notice_times: dict[tuple[int, int], float] = {}
        self._automod_inspections = 0

    @staticmethod
    def parse_command(text: str, custom_prefix: str | None = None) -> tuple[str, list[str]] | None:
        raw = text.strip()
        prefix = next((item for item in (custom_prefix, *PREFIXES) if item and raw.startswith(item)), None)
        if prefix is None:
            return None
        try:
            parts = shlex.split(raw[len(prefix):])
        except ValueError:
            parts = raw[len(prefix):].split()
        if not parts:
            return None
        return parts[0].casefold(), parts[1:]

    def _should_notify_automod(
        self, peer_id: int, user_id: int, now: float | None = None
    ) -> bool:
        """Limit repeated AutoMod notices per participant without disabling detection."""
        stamp = time.time() if now is None else now
        key = (peer_id, user_id)
        previous = self._automod_notice_times.get(key)
        if previous is not None and stamp - previous < 30:
            return False

        self._automod_notice_times[key] = stamp
        if len(self._automod_notice_times) > 4096:
            cutoff = stamp - 120
            self._automod_notice_times = {
                item: seen_at
                for item, seen_at in self._automod_notice_times.items()
                if seen_at >= cutoff
            }
            while len(self._automod_notice_times) > 4096:
                self._automod_notice_times.pop(next(iter(self._automod_notice_times)))
        return True

    def _prune_automod_state(self, now: float | None = None) -> None:
        """Remove expired per-user state and enforce hard cache-size limits."""
        stamp = time.time() if now is None else now
        cutoff = stamp - 60
        for cache in (self._message_times, self._recent_texts):
            stale_keys = []
            for key, entries in cache.items():
                last_seen = entries[-1] if cache is self._message_times and entries else (
                    entries[-1][0] if entries else None
                )
                if last_seen is None or last_seen < cutoff:
                    stale_keys.append(key)
            for key in stale_keys:
                cache.pop(key, None)
            while len(cache) > 4096:
                cache.pop(next(iter(cache)))
        notice_cutoff = stamp - 120
        self._automod_notice_times = {
            key: seen_at for key, seen_at in self._automod_notice_times.items()
            if seen_at >= notice_cutoff
        }
        while len(self._automod_notice_times) > 4096:
            self._automod_notice_times.pop(next(iter(self._automod_notice_times)))

    def inspect_message(self, peer_id: int, user_id: int, text: str, now: float | None = None) -> str | None:
        settings = self.store.get_settings(peer_id)
        if not settings["automod_enabled"] or self.parse_command(text, self.store.command_prefix(peer_id)):
            return None
        stamp = time.time() if now is None else now
        key = (peer_id, user_id)
        times = self._message_times[key]
        while times and stamp - times[0] > 10:
            times.popleft()
        times.append(stamp)
        if len(times) > 7:
            times.popleft()
        self._automod_inspections += 1
        if self._automod_inspections % 128 == 0:
            self._prune_automod_state(stamp)
        if len(times) >= 7:
            return "флуд (слишком много сообщений за короткое время)"

        normalized = re.sub(r"\s+", " ", text.casefold()).strip()
        recent = self._recent_texts[key]
        while recent and stamp - recent[0][0] > 60:
            recent.popleft()
        recent.append((stamp, normalized))
        if len(recent) > 50:
            recent.popleft()
        if normalized and sum(1 for _, item in recent if item == normalized) >= 3:
            return "повторяющиеся сообщения"

        if settings["links_enabled"] and LINK_RE.search(text):
            return "ссылка (фильтр ссылок включён)"

        letters = [char for char in text if char.isalpha()]
        if settings["caps_enabled"] and len(letters) >= 12:
            upper_ratio = sum(1 for char in letters if char.isupper()) / len(letters)
            if upper_ratio >= 0.8:
                return "сообщение заглавными буквами"

        for word in settings["blocked_words"]:
            if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, re.IGNORECASE):
                return "слово из фильтра сообщества"
        return None

    async def handle_message(
        self,
        bot: Any,
        peer_id: int,
        user_id: int,
        text: str,
        message: dict[str, Any],
    ) -> str | None:
        self.store.record_message(peer_id, user_id)
        violation = self.inspect_message(peer_id, user_id, text)
        if violation:
            if not self._should_notify_automod(peer_id, user_id):
                return None
            self.store.audit(peer_id, user_id, "automod_flag", None, violation)
            return warning("Автоматическая модерация", f"Обнаружено возможное нарушение: {violation}.\nПожалуйста, соблюдайте правила беседы.")

        parsed = menu_command(text) or self.parse_command(text, self.store.command_prefix(peer_id))
        if not parsed:
            return None
        command, args = parsed
        aliases = {
            "начать": "start", "старт": "start", "команды": "help", "помощь": "help",
            "пинг": "ping", "стат": "stats", "статистика": "stats", "топ": "top", "донат": "vip", "подписка": "vip", "вип": "vip",
            "пред": "warn", "предупреждения": "warnings", "жалоба": "report",
            "автомод": "automod", "ссылки": "links", "капс": "caps", "слово": "badword",
            "системроли": "sysroles", "системные-роли": "sysroles", "мои-роли": "myroles", "системроль": "sysrole",
            "команда": "customcmd", "командычата": "customcmd",
            "профиль": "profile", "стата+": "statsplus", "стата-плюс": "statsplus",
            "ранг": "rank", "правила": "rules", "установитьправила": "setrules",
            "снятьправила": "delrules", "ник": "nick", "установитьник": "setnick",
            "снятьник": "delnick", "настройки": "settings", "аудит": "audit",
            "игра": "game", "игровойпрофиль": "game", "баланс": "balance", "деньги": "balance", "работа": "work", "гараж": "garage", "автосалон": "cars",
            "нефтевышка": "oil", "нефтевышки": "oil", "богачи": "topmoney",
            "участники": "members", "состав": "members", "админы": "admins",
            "администраторы": "admins", "кто": "who", "модлог": "audit", "кик": "kick", "исключить": "kick", "бан": "ban", "разбан": "unban", "баны": "bans", "апелляция": "appeal", "апелляции": "appeals", "принятьапелляцию": "appealaccept", "отклонитьапелляцию": "appealreject", "роль": "role", "роли": "roles", "неактив": "inactive", "неактивные": "inactive", "актив": "active", "активные": "active", "статистикабеседы": "chatstats",
        }
        command = aliases.get(command, command)

        if command in {"game", "balance", "work", "oil", "topmoney", "garage", "cars", "car", "business", "businesses"}:
            def money(value: int) -> str:
                return f"{int(value):,}".replace(",", " ") + " $"

            if command == "game":
                state = self.economy.profile(user_id)
                return (
                    "🎮 ИГРОВОЙ МИР ZENTRIX\\n\\n"
                    f"Баланс: {money(state['balance'])}\\n"
                    f"Нефтевышек: {state['rig_count']}\\n"
                    f"Пассивный доход: {money(state['hourly_income'])}/час\\n\\n"
                    "Команды: /balance, /work, /oil, /topmoney"
                )
            if command == "balance":
                state = self.economy.profile(user_id)
                return (
                    f"💰 ГЛОБАЛЬНЫЙ БАЛАНС\\n"
                    f"На счету: {money(state['balance'])}\\n"
                    f"Доход предприятий: {money(state['hourly_income'])}/час"
                )
            if command == "work":
                result = self.economy.work(user_id)
                if not result["ok"]:
                    remaining = int(result["remaining"])
                    hours, remainder = divmod(remaining, 3600)
                    minutes = remainder // 60
                    return f"⌛ Вы уже работали. Следующая смена через {hours} ч. {minutes} мин.\\nБаланс: {money(result['balance'])}"
                return f"🧰 Смена завершена! Вы получили {money(result['reward'])}.\\nБаланс: {money(result['balance'])}"
            if command == "oil":
                if args and args[0].casefold() in {"buy", "купить"}:
                    result = self.economy.buy_oil_rig(user_id)
                    if not result["ok"]:
                        if result["reason"] == "limit":
                            return "⚠️ Достигнут лимит: не более 10 нефтевышек."
                        return (
                            f"Недостаточно средств. Нефтевышка стоит {money(result['price'])}.\\n"
                            f"Ваш баланс: {money(result['balance'])}"
                        )
                    return (
                        f"🛢 Нефтевышка #{result['rig_id']} приобретена!\\n"
                        f"Баланс: {money(result['balance'])}\\n"
                        "Базовый доход: 3 500 000 $/час. Улучшение увеличивает доход на 5%."
                    )
                if args and args[0].casefold() in {"upgrade", "улучшить", "улучшение"}:
                    if len(args) < 2 or not args[1].isdigit():
                        state = self.economy.profile(user_id)
                        if not state["rigs"]:
                            return "У вас пока нет нефтевышек. Сначала нажмите «Купить вышку»."
                        ids = ", ".join(f"#{rig['id']}" for rig in state["rigs"])
                        return f"Ваши нефтевышки: {ids}. Для улучшения отправьте: /oil upgrade ID"
                    result = self.economy.upgrade_oil_rig(user_id, int(args[1]))
                    if not result["ok"]:
                        if result["reason"] == "missing":
                            return "Нефтевышка с таким ID не найдена в вашем владении."
                        if result["reason"] == "max_level":
                            return "Эта нефтевышка уже достигла максимального уровня."
                        return f"Не хватает средств. Улучшение стоит {money(result['price'])}. Баланс: {money(result['balance'])}"
                    return (
                        f"✅ Нефтевышка улучшена до уровня {result['level']}.\\n"
                        f"Новый доход: {money(result['hourly_income'])}/час\\n"
                        f"Списано: {money(result['price'])}\\nБаланс: {money(result['balance'])}"
                    )
                state = self.economy.profile(user_id)
                if not state["rigs"]:
                    return (
                        "🛢 ВАШИ НЕФТЕВЫШКИ\\nПока у вас нет нефтевышек.\\n"
                        f"Покупка: {money(10_000_000)}\\n"
                        "Доход: 3 500 000 $/час\\n"
                        "Команды: /oil buy"
                    )
                lines = [
                    f"• #{rig['id']} — уровень {rig['level']} — "
                    f"{money(EconomyManager._hourly_income(int(rig['level']), int(rig['base_hourly_income'])) )}/час"
                    for rig in state["rigs"]
                ]
                return (
                    "🛢 ВАШИ НЕФТЕВЫШКИ\\n" + "\\n".join(lines) +
                    f"\\nОбщий доход: {money(state['hourly_income'])}/час\\n"
                    "Улучшение: /oil upgrade ID"
                )
            if command == "business" or command == "businesses":
                if args and args[0].casefold() in {"buy", "купить"}:
                    if len(args) < 2:
                        return "Укажите предприятие: cafe, store или factory."
                    result = self.economy.buy_business(user_id, args[1])
                    if not result["ok"]:
                        if result["reason"] == "owned":
                            return "Это предприятие уже находится в вашей собственности."
                        if result["reason"] == "missing_business":
                            return "Такого предприятия нет в каталоге."
                        return f"Недостаточно средств. Цена: {money(result['price'])}. Баланс: {money(result['balance'])}"
                    return f"✦ Вы приобрели {result['business_name']}!\nСписано: {money(result['price'])}\nБаланс: {money(result['balance'])}"
                if args and args[0].casefold() in {"upgrade", "улучшить"}:
                    if len(args) < 2 or not args[1].isdigit():
                        return "Укажите ID предприятия: /business upgrade ID"
                    result = self.economy.upgrade_business(user_id, int(args[1]))
                    if not result["ok"]:
                        if result["reason"] == "missing":
                            return "Предприятие с таким ID не найдено в вашей собственности."
                        if result["reason"] == "max_level":
                            return "Достигнут максимальный уровень предприятия."
                        return f"Недостаточно средств. Улучшение стоит {money(result['price'])}. Баланс: {money(result['balance'])}"
                    return f"✦ Предприятие улучшено до уровня {result['level']}.\nДоход: {money(result['hourly_income'])}/час\nСписано: {money(result['price'])}"
                state = self.economy.my_businesses(user_id)
                if not state["businesses"]:
                    options = [f"{item['name']} — {money(item['price'])} | {money(item['hourly_income'])}/час (ID: {item['key']})" for item in self.economy.business_catalog()]
                    return "🏢 БИЗНЕС-ИМПЕРИЯ\nПока нет предприятий.\n\n" + "\n".join(options) + "\nПокупка: /business buy cafe"
                lines = [f"• #{item['id']} {item['business_name']} — ур. {item['level']} — {money(EconomyManager._hourly_income(int(item['level']), int(item['base_hourly_income'])))}/час" for item in state["businesses"]]
                return "🏢 МОИ ПРЕДПРИЯТИЯ\n" + "\n".join(lines) + f"\nОбщий доход: {money(state['hourly_income'])}/час\nУлучшение: /business upgrade ID"

            if command == "garage":
                state = self.economy.garage(user_id)
                if not state["vehicles"]:
                    return (
                        "🚗 ВАШ ГАРАЖ\\nПока здесь пусто.\\n"
                        "Откройте «Автосалон», чтобы выбрать первую машину."
                    )
                lines = [
                    f"• #{vehicle['id']} — {vehicle['vehicle_name']} — {money(vehicle['purchase_price'])}"
                    for vehicle in state["vehicles"]
                ]
                return "🚗 ВАШ ГАРАЖ\\n" + "\\n".join(lines) + f"\\nБаланс: {money(state['balance'])}"

            if command == "cars":
                items = self.economy.dealership()
                purchase_labels = {"sedan": "Купить S1", "suv": "Купить X5", "sport": "Купить GT"}
                lines = [
                    f"{item['name']} ({item['class']}) — {money(item['price'])}\\nКнопка: «{purchase_labels[item['key']]}»"
                    for item in items
                ]
                return "🚘 АВТОСАЛОН ZENTRIX\\n\\n" + "\\n".join(lines) + "\\nОдну машину каждой модели можно приобрести один раз."

            if command == "car":
                if len(args) < 2 or args[0].casefold() not in {"buy", "купить"}:
                    return "Выберите автомобиль в автосалоне."
                result = self.economy.buy_vehicle(user_id, args[1])
                if not result["ok"]:
                    if result["reason"] == "missing_model":
                        return "Такой модели нет в автосалоне."
                    if result["reason"] == "owned":
                        return "Эта модель уже есть в вашем гараже."
                    return f"Недостаточно средств. Цена: {money(result['price'])}. Баланс: {money(result['balance'])}"
                return f"✦ Автомобиль {result['vehicle_name']} добавлен в гараж.\\nСписано: {money(result['price'])}\\nБаланс: {money(result['balance'])}"

            if command == "topmoney":
                rows = self.economy.leaderboard(10)
                if not rows:
                    return "🏆 Рейтинг пока пуст. Начните с команды /work."
                lines = [
                    f"{index}. VK ID {row['vk_id']} — {money(row['balance'])}"
                    for index, row in enumerate(rows, 1)
                ]
                return "🏆 ТОП ИГРОКОВ ZENTRIX\\n" + "\\n".join(lines)

        # Support commands must stay in private messages.
        ticket_commands = {"report", "ticket", "ticketmsg", "ticketrate", "tickets", "ticketreply", "ticketclose"}
        if command in ticket_commands and peer_id != user_id:
            return "🔒 Для приватности используйте личные сообщения боту: откройте диалог с ZENTRIX и повторите команду там."
        support_permissions = {"tickets": "support.view", "ticketreply": "support.reply", "ticketclose": "support.manage"}
        required_support_permission = support_permissions.get(command)
        if required_support_permission:
            has_support_access = (
                self.system_roles.has_permission(user_id, required_support_permission)
                or self.system_roles.has_permission(user_id, "support.manage")
                or self.system_roles.has_permission(user_id, "*")
            )
            if not has_support_access:
                return "⛔ Недостаточно прав. Эта команда доступна только системной команде поддержки."

        if command == "customcmd":
            if not args:
                return "Использование: /customcmd add|remove|list ..."
            action = args[0].casefold()
            if action not in {"list", "список"}:
                is_chat_admin = await bot.is_chat_admin(peer_id, user_id)
                has_management_access = (
                    self.system_roles.has_permission(user_id, "moderation.manage")
                    or self.store.has_chat_permission(peer_id, user_id, "moderation.manage")
                )
                if not is_chat_admin and not has_management_access:
                    return "⛔ Создавать и удалять команды может только администратор беседы или модератор ZENTRIX."
            if action in {"list", "список"}:
                rows = self.store.list_custom_commands(peer_id)
                if not rows:
                    return "В этой беседе пока нет пользовательских команд."
                return "📚 КОМАНДЫ БЕСЕДЫ\n" + "\n".join(
                    f"• /{row['name']} — {row['response'][:90]}" for row in rows
                )
            if action in {"add", "set", "добавить"}:
                if len(args) < 3:
                    return "Использование: /customcmd add имя текст ответа"
                try:
                    self.store.set_custom_command(peer_id, args[1], " ".join(args[2:]), user_id)
                except ValueError as exc:
                    return "⚠️ " + str(exc)
                self.store.audit(peer_id, user_id, "custom_command_set", None, args[1])
                return f"✅ Пользовательская команда /{args[1].casefold()} сохранена."
            if action in {"remove", "delete", "удалить"}:
                if len(args) != 2:
                    return "Использование: /customcmd remove имя"
                if not self.store.delete_custom_command(peer_id, args[1]):
                    return "Команда с таким именем не найдена."
                self.store.audit(peer_id, user_id, "custom_command_removed", None, args[1])
                return f"✅ Команда /{args[1].casefold()} удалена."
            return "Действия: add, remove, list."

        custom_response = self.store.get_custom_command(peer_id, command)
        if custom_response is not None:
            return re.sub(
                r"\{(user_id|chat_id)\}",
                lambda match: str(user_id if match.group(1) == "user_id" else peer_id),
                custom_response,
            )

        if command == "sysroles":
            groups = list(ROLE_GROUPS.items())
            try:
                page = max(1, int(args[0])) if args else 1
            except ValueError:
                page = 1
            page = min(page, len(groups))
            group_name, roles = groups[page - 1]
            lines = [f"• {key} — {name}" for key, name, _description, _permissions in roles]
            return (
                f"🛡 СИСТЕМНЫЕ РОЛИ ZENTRIX · {page}/{len(groups)}\n"
                f"Раздел: {group_name}\n" + "\n".join(lines) +
                "\n\nКоманда: /sysroles номер_раздела"
            )
        if command == "myroles":
            roles = self.system_roles.user_roles(user_id)
            if not roles:
                return "У вас пока нет системных ролей ZENTRIX."
            lines = [f"• {role['name']} — {role['description']}" for role in roles]
            return "🪪 ВАШИ СИСТЕМНЫЕ РОЛИ\n" + "\n".join(lines)
        if command == "sysrole":
            if len(args) < 3 or args[0].casefold() not in {"grant", "revoke", "назначить", "снять"}:
                return "Использование: /sysrole grant|revoke ID ключ_роли\nПример: /sysrole grant 123 support_agent"
            try:
                target_id = int(args[1])
            except ValueError:
                return "ID пользователя должен быть числом."
            if target_id <= 0:
                return "Укажите корректный положительный VK ID."
            action = args[0].casefold()
            role_key = args[2].casefold()
            if action in {"grant", "назначить"}:
                role_success, role_message = self.system_roles.grant(user_id, target_id, role_key)
            else:
                role_success, role_message = self.system_roles.revoke(user_id, target_id, role_key)
            if role_success:
                self.store.audit(peer_id, user_id, "system_role_" + ("granted" if action in {"grant", "назначить"} else "revoked"), target_id, role_key)
                return f"🛡 {role_message}\nПользователь: ID {target_id}\nРоль: {role_key}"
            return "⛔ " + role_message

        if command in {"members", "admins", "who"}:
            if command == "who" and not args:
                return "Использование: /who ID"
            target_id = None
            if command == "who":
                try:
                    target_id = int(args[0].lstrip("@"))
                except ValueError:
                    return "VK ID должен быть числом."
                if target_id <= 0:
                    return "Укажите корректный положительный VK ID."
            try:
                payload = await bot.get_conversation_members(peer_id)
            except Exception:
                return "Не удалось получить состав беседы. Проверьте права сообщества и доступ к сообщениям."
            items = payload.get("items", []) if isinstance(payload, dict) else []
            profiles = payload.get("profiles", []) if isinstance(payload, dict) else []
            names = {
                int(profile.get("id", 0)): " ".join(
                    part for part in (str(profile.get("first_name", "")).strip(),
                                      str(profile.get("last_name", "")).strip()) if part
                )
                for profile in profiles if isinstance(profile, dict) and profile.get("id")
            }
            if command == "who":
                member = next((item for item in items if int(item.get("member_id", 0)) == target_id), None)
                if not member:
                    return f"Участник ID {target_id} не найден в этой беседе."
                role = "Владелец беседы" if member.get("is_owner") else "Администратор" if member.get("is_admin") else "Участник"
                joined = member.get("join_date")
                joined_text = time.strftime("%d.%m.%Y", time.localtime(joined)) if joined else "нет данных"
                nickname = self.store.get_nickname(peer_id, target_id)
                return (
                    f"👤 КАРТОЧКА УЧАСТНИКА\nID: {target_id}\n"
                    f"Имя: {names.get(target_id) or 'не указано'}\n"
                    f"Статус: {role}\nДата входа: {joined_text}\n"
                    f"Ник ZENTRIX: {nickname or 'не установлен'}"
                )
            selected = [
                item for item in items
                if command == "members" or item.get("is_admin") or item.get("is_owner")
            ]
            title = "СОСТАВ БЕСЕДЫ" if command == "members" else "АДМИНИСТРАТОРЫ БЕСЕДЫ"
            if not selected:
                return "В этой беседе не найдено участников для отображения."
            lines = []
            for item in selected[:25]:
                member_id = int(item.get("member_id", 0))
                role = " · владелец" if item.get("is_owner") else " · админ" if item.get("is_admin") else ""
                display = names.get(member_id) or f"ID {member_id}"
                lines.append(f"• {display}{role}")
            suffix = f"\nПоказано: {min(len(selected), 25)} из {len(selected)}"
            return f"👥 {title}\n" + "\n".join(lines) + suffix

        if command == "roles":
            if args:
                try:
                    target = int(args[0].lstrip("@"))
                except ValueError:
                    return "Укажите числовой VK ID: /roles ID"
                try:
                    members = await bot.get_conversation_members(peer_id)
                except Exception:
                    members = {"items": []}
                member = next(
                    (item for item in members.get("items", [])
                     if int(item.get("member_id", 0)) == target),
                    None,
                )
                if member and member.get("is_owner"):
                    key, label = "owner", self.store.CHAT_ROLE_NAMES["owner"]
                elif member and member.get("is_admin"):
                    key, label = "administrator", "Администратор VK"
                else:
                    key = self.store.chat_role(peer_id, target)
                    label = self.store.chat_role_name(peer_id, key)
                level = (
                    100 if member and member.get("is_owner")
                    else 80 if member and member.get("is_admin")
                    else self.store.chat_role_level(peer_id, target)
                )
                return f"🪪 Роль ID {target}: {label}\nПриоритет: {level}/100"
            assignments = self.store.chat_role_assignments(peer_id)
            lines = [
                f"• ID {row['user_id']} — {row['name']} ({row['priority']}/100)"
                for row in assignments
            ]
            custom = self.store.list_custom_chat_roles(peer_id)
            custom_lines = [
                f"• {row['name']} · ключ {row['role_key']} · {row['priority']}/100 · "
                f"разрешения: {', '.join(row['permissions']) or 'нет'}"
                for row in custom
            ]
            return (
                "🛡 ИЕРАРХИЯ БЕСЕДЫ\n"
                "Участник 0 · Помощник 20 · Модератор 40 · Старший модератор 60 · "
                "Администратор 80 · Владелец 100\n\n"
                "СОБСТВЕННЫЕ РОЛИ\n"
                + ("\n".join(custom_lines) if custom_lines else "Собственных ролей пока нет.")
                + "\n\nНАЗНАЧЕНИЯ\n"
                + ("\n".join(lines) if lines else "Дополнительные роли ещё не назначены.")
            )

        if command == "role":
            if not args:
                return (
                    "Использование:\n"
                    "/role create ключ название приоритет разрешения\n"
                    "/role delete ключ\n"
                    "/role set ID ключ\n"
                    "/role remove ID"
                )
            action = args[0].casefold()
            if action in {"create", "создать"}:
                if len(args) != 5:
                    return "Формат: /role create key \"Название роли\" приоритет permission1,permission2"
                try:
                    members = await bot.get_conversation_members(peer_id)
                except Exception:
                    return "Не удалось проверить права в беседе."
                items = members.get("items", []) if isinstance(members, dict) else []
                actor_member = next(
                    (item for item in items if int(item.get("member_id", 0)) == user_id),
                    None,
                )
                if actor_member is None:
                    return "Не удалось подтвердить ваше участие в беседе. Операция отменена."
                actor_level = (
                    100 if actor_member and actor_member.get("is_owner")
                    else 80 if actor_member and actor_member.get("is_admin")
                    else max(
                        self.store.chat_role_level(peer_id, user_id),
                        80 if self.system_roles.has_permission(user_id, "chat.manage") else 0,
                    )
                )
                try:
                    priority = int(args[3])
                    permissions = [] if args[4] in {"-", "none", "нет"} else args[4].split(",")
                    if actor_level < 100 and priority >= actor_level:
                        return "Можно создавать роли только с приоритетом ниже вашего."
                    permission_ceiling = {
                        "moderation.read": 20,
                        "support.view": 20,
                        "moderation.review": 40,
                        "appeals.review": 40,
                        "moderation.manage": 60,
                        "audit.view": 60,
                        "chat.manage": 80,
                        "settings.manage": 80,
                    }
                    if actor_member and actor_member.get("is_owner"):
                        delegable_permissions = set(self.store.CHAT_PERMISSION_KEYS)
                    else:
                        delegable_permissions = {
                            permission for permission in self.store.CHAT_PERMISSION_KEYS
                            if (
                                (actor_member and actor_member.get("is_admin")
                                 and permission_ceiling.get(permission, 101) <= 80)
                                or self.store.has_chat_permission(peer_id, user_id, permission)
                                or self.system_roles.has_permission(user_id, permission)
                            )
                        }
                    if not set(permissions).issubset(delegable_permissions):
                        return "Нельзя передавать разрешения, которых нет у вас."
                    self.store.create_custom_chat_role(
                        peer_id, args[1], args[2], priority, permissions, user_id
                    )
                except ValueError as exc:
                    return "⚠️ " + str(exc)
                self.store.audit(peer_id, user_id, "custom_chat_role_created", None, args[1])
                return f"✅ Создана роль «{args[2]}» с приоритетом {priority}/100."
            if action in {"delete", "удалить"}:
                if len(args) != 2:
                    return "Формат: /role delete ключ"
                custom = self.store.custom_chat_role(peer_id, args[1])
                if custom is None:
                    return "Собственная роль с таким ключом не найдена."
                try:
                    members = await bot.get_conversation_members(peer_id)
                except Exception:
                    return "Не удалось проверить права в беседе."
                items = members.get("items", []) if isinstance(members, dict) else []
                actor_member = next(
                    (item for item in items if int(item.get("member_id", 0)) == user_id),
                    None,
                )
                actor_level = (
                    100 if actor_member and actor_member.get("is_owner")
                    else 80 if actor_member and actor_member.get("is_admin")
                    else max(
                        self.store.chat_role_level(peer_id, user_id),
                        80 if self.system_roles.has_permission(user_id, "chat.manage") else 0,
                    )
                )
                if actor_level < 100 and actor_level <= int(custom["priority"]):
                    return "Нельзя удалять роль с равным или более высоким приоритетом."
                if not self.store.delete_custom_chat_role(peer_id, args[1]):
                    return "Сначала снимите эту роль со всех участников."
                self.store.audit(peer_id, user_id, "custom_chat_role_deleted", None, args[1])
                return f"✅ Собственная роль {args[1]} удалена."
            if action not in {"set", "remove", "назначить", "снять"} or len(args) < 2:
                return "Использование: /role set ID ключ или /role remove ID"
            try:
                target = int(args[1].lstrip("@"))
            except ValueError:
                return "VK ID должен быть числом."
            if target <= 0 or target == user_id:
                return "Укажите корректный ID другого участника."
            try:
                members = await bot.get_conversation_members(peer_id)
            except Exception:
                return "Не удалось проверить состав беседы. Повторите попытку позже."
            items = members.get("items", []) if isinstance(members, dict) else []
            target_member = next(
                (item for item in items if int(item.get("member_id", 0)) == target),
                None,
            )
            actor_member = next(
                (item for item in items if int(item.get("member_id", 0)) == user_id),
                None,
            )
            if actor_member is None:
                return "Не удалось подтвердить ваше участие в беседе. Операция отменена."
            if target_member is None:
                return "Назначать роли можно только участникам этой беседы."
            if target_member.get("is_owner"):
                return "Приоритет владельца — 100. Его роль неизменяема."
            if target_member.get("is_admin"):
                return "Участник уже администратор VK. Измените его права через настройки VK-беседы."
            actor_level = (
                100 if actor_member and actor_member.get("is_owner")
                else 80 if actor_member and actor_member.get("is_admin")
                else max(
                    self.store.chat_role_level(peer_id, user_id),
                    80 if self.system_roles.has_permission(user_id, "chat.manage") else 0,
                )
            )
            target_level = self.store.chat_role_level(peer_id, target)
            if actor_level < 100 and actor_level <= target_level:
                return "Нельзя менять роль участника с равным или более высоким приоритетом."
            if action in {"remove", "снять"}:
                self.store.set_chat_role(peer_id, target, "member", user_id)
                self.store.audit(peer_id, user_id, "chat_role_removed", target)
                return f"✅ Роль ID {target} сброшена до «Участник» (0/100)."
            if len(args) < 3:
                return "Укажите ключ роли: helper, moderator, senior_moderator, administrator или ключ собственной роли."
            role_key = args[2].casefold()
            new_level = self.store.chat_role_level_for_key(peer_id, role_key)
            custom_to_assign = (
                self.store.custom_chat_role(peer_id, role_key)
                if role_key not in self.store.CHAT_ROLE_LEVELS else None
            )
            if role_key not in self.store.CHAT_ROLE_LEVELS and custom_to_assign is None:
                return "Роль не найдена. Посмотрите список через /roles."
            if actor_level < 100 and new_level >= actor_level:
                return "Можно назначать только роли с приоритетом ниже вашего."
            if custom_to_assign is not None:
                delegable_permissions = set(self.store.CHAT_PERMISSION_KEYS) if actor_member.get("is_owner") else {
                    permission for permission in self.store.CHAT_PERMISSION_KEYS
                    if (
                        (actor_member.get("is_admin") and permission in {
                            "moderation.read", "support.view", "moderation.review",
                            "appeals.review", "moderation.manage", "audit.view",
                            "chat.manage", "settings.manage",
                        })
                        or self.store.has_chat_permission(peer_id, user_id, permission)
                        or self.system_roles.has_permission(user_id, permission)
                    )
                }
                if not set(custom_to_assign["permissions"]).issubset(delegable_permissions):
                    return "Нельзя назначить роль с разрешениями выше ваших полномочий."
            if role_key == "administrator" and not (actor_member and actor_member.get("is_owner")):
                return "Назначать администратора беседы может только её владелец."
            self.store.set_chat_role(peer_id, target, role_key, user_id)
            self.store.audit(peer_id, user_id, "chat_role_assigned", target, role_key)
            return (
                f"✅ Для ID {target} назначена роль «{self.store.chat_role_name(peer_id, role_key)}» "
                f"с приоритетом {new_level}/100."
            )

        if command == "rules":
            rules = self.store.get_chat_rules(peer_id)
            return "📜 ПРАВИЛА БЕСЕДЫ\n\n" + rules if rules else "Правила для этой беседы пока не настроены."

        if command == "settings":
            if args and args[0].casefold() in {"донат", "подписка", "vip"}:
                option_labels = {
                    "profile_badge": "Значок в профиле и топе",
                    "extended_stats": "Расширенная статистика",
                    "ticket_priority": "Приоритет обращений [VIP]",
                }
                aliases = {
                    "профиль": "profile_badge", "значок": "profile_badge", "badge": "profile_badge",
                    "стата": "extended_stats", "стата+": "extended_stats", "stats": "extended_stats",
                    "приоритет": "ticket_priority", "тикеты": "ticket_priority", "priority": "ticket_priority",
                }
                if len(args) == 1:
                    state = self.subscriptions.get(user_id)
                    lines = [
                        f"• {label}: {'включено' if self.store.subscription_option(user_id, key) else 'выключено'}"
                        for key, label in option_labels.items()
                    ]
                    return (
                        "💎 ПЛАТНЫЕ МОДУЛИ ZENTRIX\n"
                        f"Ваш уровень: {state['tier_name']}\n"
                        + "\n".join(lines)
                        + "\n\nУправление: !настройки донат профиль вкл|выкл"
                        + "\nДоступны владельцам активной подписки VIP и выше."
                        + "\nPRIME: !настройки донат префикс # (сброс — вернуть стандартный)."
                    )
                if len(args) >= 2 and args[1].casefold() in {"префикс", "prefix"}:
                    is_chat_admin = await bot.is_chat_admin(peer_id, user_id)
                    has_settings_access = (
                        self.system_roles.has_permission(user_id, "settings.manage")
                        or self.system_roles.has_permission(user_id, "chat.manage")
                        or self.store.has_chat_permission(peer_id, user_id, "settings.manage")
                        or self.store.has_chat_permission(peer_id, user_id, "chat.manage")
                    )
                    if not is_chat_admin and not has_settings_access:
                        return "⛔ Менять общий префикс беседы может только администратор или пользователь с правом управления настройками."
                    if not self.subscriptions.has_tier(user_id, 2):
                        return "⛔ Свой префикс доступен на уровне PRIME и выше."
                    if len(args) == 2 or args[2].casefold() in {"сброс", "reset", "default"}:
                        self.store.reset_command_prefix(peer_id)
                        return "✅ Собственный префикс сброшен. Действуют стандартные: / ! + -"
                    if len(args) != 3:
                        return "Использование: !настройки донат префикс <символы|сброс>"
                    try:
                        self.store.set_command_prefix(peer_id, args[2], user_id)
                    except ValueError as exc:
                        return f"⛔ {exc}"
                    return (
                        f"✅ Префикс беседы изменён на «{args[2]}». "
                        f"Команда проверки: {args[2]}пинг. Стандартные префиксы также работают."
                    )
                if len(args) != 3:
                    return "Использование: !настройки донат профиль|стата|приоритет вкл|выкл"
                option_key = aliases.get(args[1].casefold())
                action = args[2].casefold()
                if option_key is None or action not in {"вкл", "выкл", "on", "off"}:
                    return "Укажите модуль: профиль, стата или приоритет; действие: вкл/выкл."
                if not self.subscriptions.has_tier(user_id, 1):
                    return "⛔ Управление платными модулями доступно при активной подписке VIP или выше."
                enabled = action in {"вкл", "on"}
                self.store.set_subscription_option(user_id, option_key, enabled)
                return f"✅ Модуль «{option_labels[option_key]}» {'включён' if enabled else 'выключен'}."

            settings = self.store.get_settings(peer_id)
            return (
                "⚙️ НАСТРОЙКИ ZENTRIX\n"
                f"AutoMod: {'включён' if settings['automod_enabled'] else 'выключен'}\n"
                f"Фильтр ссылок: {'включён' if settings['links_enabled'] else 'выключен'}\n"
                f"Фильтр CAPS: {'включён' if settings['caps_enabled'] else 'выключен'}\n"
                f"Запрещённых слов: {len(settings['blocked_words'])}\n"
                f"Правила: {'заданы' if self.store.get_chat_rules(peer_id) else 'не заданы'}\n"
                f"Ваш уровень ZENTRIX: {self.subscriptions.get(user_id)['tier_name']}"
            )

        if command == "nick":
            target = user_id
            if args:
                try:
                    target = int(args[0].lstrip("@"))
                except ValueError:
                    return "Укажите числовой VK ID: /nick ID"
            nickname = self.store.get_nickname(peer_id, target)
            return f"🏷 Ник участника ID {target}: {nickname}" if nickname else f"Для ID {target} ник в ZENTRIX не установлен."

        if command in {"setrules", "delrules", "setnick", "delnick"}:
            is_chat_admin = await bot.is_chat_admin(peer_id, user_id)
            has_moderation_access = (
                self.system_roles.has_permission(user_id, "moderation.manage")
                or self.store.has_chat_permission(peer_id, user_id, "moderation.manage")
            )
            if not is_chat_admin and not has_moderation_access:
                return "⛔ Недостаточно прав. Нужна роль администратора беседы или разрешение moderation.manage."

        if command == "setrules":
            rules = " ".join(args).strip()
            if not rules:
                return "Использование: /setrules текст правил"
            self.store.set_chat_rules(peer_id, rules)
            self.store.audit(peer_id, user_id, "chat_rules_updated", None, rules[:120])
            return "✅ Правила беседы сохранены."

        if command == "delrules":
            self.store.set_chat_rules(peer_id, "")
            self.store.audit(peer_id, user_id, "chat_rules_deleted")
            return "✅ Правила беседы очищены."

        if command == "setnick":
            if len(args) < 2:
                return "Использование: /setnick ID новый_ник"
            try:
                target = int(args[0].lstrip("@"))
            except ValueError:
                return "VK ID должен быть числом."
            nickname = " ".join(args[1:]).strip()
            if target <= 0 or not 2 <= len(nickname) <= 32:
                return "Укажите корректный ID и ник длиной от 2 до 32 символов."
            self.store.set_nickname(peer_id, target, nickname, user_id)
            self.store.audit(peer_id, user_id, "nickname_set", target, nickname)
            return f"✅ Для участника ID {target} установлен ник «{nickname}»."

        if command == "delnick":
            if not args:
                return "Использование: /delnick ID"
            try:
                target = int(args[0].lstrip("@"))
            except ValueError:
                return "VK ID должен быть числом."
            removed = self.store.delete_nickname(peer_id, target)
            if removed:
                self.store.audit(peer_id, user_id, "nickname_removed", target)
            return "✅ Ник удалён." if removed else "У этого участника нет ника ZENTRIX."

        if command == "audit":
            is_chat_admin = await bot.is_chat_admin(peer_id, user_id)
            has_audit_access = (
                self.system_roles.has_permission(user_id, "audit.view")
                or self.store.has_chat_permission(peer_id, user_id, "audit.view")
            )
            if not is_chat_admin and not has_audit_access:
                return "⛔ Недостаточно прав. Для просмотра журнала нужна роль аудитора или администратора беседы."
            rows = self.store.recent_audit(peer_id, limit=8)
            if not rows:
                return "📋 Журнал действий пока пуст."
            lines = [
                f"• {time.strftime('%d.%m %H:%M', time.localtime(row['created_at']))} — "
                f"ID {row['actor_id']}: {row['action']}"
                + (f" → ID {row['target_id']}" if row["target_id"] else "")
                + (f" ({row['details'][:70]})" if row["details"] else "")
                for row in rows
            ]
            return "📋 ПОСЛЕДНИЕ ДЕЙСТВИЯ\n" + "\n".join(lines)

        if command in {"start", "help"}:
            try:
                page = int(args[0]) if args else 1
            except ValueError:
                page = 1
            pages = {
                1: (
                    "Основные команды",
                    "ОСНОВНОЕ И СТАТИСТИКА\n"
                    "• /ping — проверка связи\n"
                    "• /me или /stats [ID] — статистика участника\n"
                    "• /rank [ID] — звание участника по активности\n"
                    "• /profile [ID] — профиль ZENTRIX\n"
                    "• /statsplus [ID] — расширенная статистика VIP+\n"
                    "• /top — рейтинг активности\n"
                    "• /active, /inactive [дни] — активность участников\n"
                    "• /chatstats — сводка беседы\n"
                    "• /members, /admins, /who ID — состав и карточка участника\n"
                    "• /rules, /settings — правила и настройки\n"
                    "• /vip — информация о подписках\n\n"
                    "ИГРОВАЯ ЭКОНОМИКА (ЕДИНАЯ ДЛЯ ВСЕХ БЕСЕД)\n"
                    "• /game — игровой профиль и доход\n"
                    "• /balance — глобальный баланс\n"
                    "• /work — получить награду за работу (раз в 4 часа)\n"
                    "• /oil — ваши нефтевышки\n"
                    "• /oil buy — купить нефтевышку за 10 млн\n"
                    "• /oil upgrade ID — улучшить нефтевышку (+5%)\n"
                    "• /topmoney — рейтинг по игровому балансу\n\n"
                    "ПОДДЕРЖКА\n"
                    "• /report текст — создать обращение\n"
                    "• /ticket ID — посмотреть своё обращение\n"
                    "• /ticketmsg ID текст — дополнить обращение\n"
                    "• /ticketrate ID 1–5 — оценить закрытое обращение"
                ),
                2: (
                    "Модерация и защита",
                    "АВТОМОДЕРАЦИЯ\n"
                    "• /automod on|off — общая автомодерация\n"
                    "• /links on|off — фильтр ссылок\n"
                    "• /caps on|off — фильтр CAPS\n"
                    "• /badword add|remove слово — фильтр слов\n"
                    "• /antiraid on|off|status — защита от рейдов\n\n"
                    "НАКАЗАНИЯ\n"
                    "• /warn ID причина — выдать предупреждение\n"
                    "• /warnings ID — посмотреть предупреждения\n"
                    "• /clearwarn ID — снять предупреждения\n"
                    "• /kick ID [причина] — исключить участника\n"
                    "• /ban ID [время] причина — заблокировать участника\n"
                    "• /unban ID — снять блокировку ZENTRIX\n"
                    "• /bans — список активных блокировок\n\n"
                    "КОНТРОЛЬ\n"
                    "• /audit — журнал действий\n"
                    "• /appeal ID текст — подать апелляцию\n"
                    "• /appeals — очередь апелляций\n"
                    "• /appealaccept ID, /appealreject ID текст — решение"
                ),
                3: (
                    "Роли и управление",
                    "РОЛИ БЕСЕДЫ\n"
                    "• /roles [ID] — список ролей или роль участника\n"
                    "• /role create ключ название приоритет разрешения — создать роль\n"
                    "• /role set ID ключ — назначить роль\n"
                    "• /role remove ID — снять роль\n\n"
                    "• /role delete ключ — удалить собственную роль\n"
                    "СИСТЕМНЫЕ РОЛИ\n"
                    "• /sysroles [страница] — каталог системных ролей\n"
                    "• /myroles — ваши системные роли\n"
                    "• /sysrole grant|revoke ID ключ — назначить или снять роль\n\n"
                    "УПРАВЛЕНИЕ БЕСЕДОЙ И КОМАНДАМИ\n"
                    "• /setrules текст, /delrules — изменить правила\n"
                    "• /nick [ID] — посмотреть ник ZENTRIX\n"
                    "• /setnick ID ник, /delnick ID — никнеймы ZENTRIX\n"
                    "• /tickets, /ticketreply ID текст, /ticketclose ID — поддержка\n"
                    "• /customcmd list — список пользовательских команд\n"
                    "• /customcmd add имя ответ — создать команду\n"
                    "• /customcmd remove имя — удалить команду\n\n"
                    "Префиксы команд: / ! + - (если не настроен свой префикс)"
                ),
            }
            if page not in pages:
                page = 1
            _title, body = pages[page]
            return card(
                f"Центр команд · {page}/3",
                body + f"\n\nСтраницы: /help 1, /help 2, /help 3",
                "Префиксы команд: /  !  +  -"
            )
        if command == "vip":
            state = self.subscriptions.get(user_id)
            expires = (
                time.strftime("%d.%m.%Y %H:%M", time.localtime(state["expires_at"]))
                if state["expires_at"] else "не указана"
            )
            donut_url = os.getenv("VK_DONUT_URL", "").strip()
            link_line = f"\nОформление: {donut_url}" if donut_url else "\nСсылка на оформление будет добавлена администрацией."
            return (
                "💎 ПОДПИСКИ ZENTRIX\n\n"
                "1. VIP — личный статус и расширенная статистика.\n"
                "2. PRIME — инструменты владельца беседы и расширенная защита.\n"
                "3. ULTIMATE / SPONSOR — функции для сеток бесед и проектов.\n\n"
                f"Ваш уровень: {state['tier_name']} {state['badge']}\n"
                f"Состояние: {state['status']}\n"
                f"Действует до: {expires}"
                + link_line
            )

        if command == "ping":
            return success("Связь активна", "ZENTRIX отвечает на команды.\nСервис доступен в этой беседе.", "Проверка завершена.")
        if command == "profile":
            target = user_id
            if args:
                try:
                    target = int(args[0].lstrip("@"))
                except ValueError:
                    return "Укажите числовой ID пользователя: !профиль ID"
            stats = self.store.user_stats(peer_id, target)
            subscription = self.subscriptions.get(target)
            count = int(stats["message_count"]) if stats else 0
            rank = (
                "Легенда беседы" if count >= 1000 else
                "Ветеран" if count >= 300 else
                "Активист" if count >= 100 else
                "Участник" if count >= 20 else
                "Новичок"
            )
            expires = (
                time.strftime("%d.%m.%Y %H:%M", time.localtime(subscription["expires_at"]))
                if subscription.get("expires_at") else "—"
            )
            status = subscription.get("status", "inactive")
            tier = subscription.get("tier_name", "Без подписки")
            badge = subscription.get("badge", "")
            if not self.store.subscription_option(target, "profile_badge"):
                badge = ""
            last_seen = (
                time.strftime("%d.%m.%Y %H:%M", time.localtime(stats["last_seen"]))
                if stats else "нет данных"
            )
            return (
                f"👤 ПРОФИЛЬ ZENTRIX · ID {target}\n"
                f"Статус: {badge} {tier}\n"
                f"Подписка: {status}\n"
                f"Действует до: {expires}\n"
                f"Звание в беседе: {rank}\n"
                f"Сообщений в этой беседе: {count}\n"
                f"Последняя активность: {last_seen}"
            )

        if command == "statsplus":
            target = user_id
            if args:
                try:
                    target = int(args[0].lstrip("@"))
                except ValueError:
                    return "Укажите числовой ID пользователя: !стата+ ID"
            if not self.subscriptions.has_tier(target, 1):
                return f"📈 Расширенная статистика доступна пользователям с VIP или выше. ID {target}."
            if not self.store.subscription_option(target, "extended_stats"):
                return f"Расширенная статистика отключена в настройках пользователя ID {target}."
            stats = self.store.user_stats(peer_id, target)
            if not stats:
                return f"📈 Для ID {target} пока нет статистики."
            days = self.store.activity_by_day(peer_id, target, 7)
            hours = self.store.activity_by_hour(peer_id, target, 7)
            day_lines = [
                f"• {row['day']}: {row['messages']} сообщ."
                for row in days
            ] or ["• За последние 7 дней активности нет."]
            peak = sorted(hours, key=lambda row: row["messages"], reverse=True)[:3]
            hour_lines = [
                f"• {row['hour']:02d}:00–{(row['hour'] + 1) % 24:02d}:00 — {row['messages']}"
                for row in peak
            ] or ["• Пока недостаточно данных."]
            return (
                f"📈 РАСШИРЕННАЯ СТАТИСТИКА · ID {target}\n"
                "Период: последние 7 дней\n\n"
                "Активность по дням:\n" + "\n".join(day_lines) +
                "\n\nСамые активные часы:\n" + "\n".join(hour_lines) +
                "\n\nДанные собираются с момента обновления ZENTRIX."
            )

        if command in {"me", "stats", "rank"}:
            target = user_id
            if args:
                try:
                    target = int(args[0].lstrip("@"))
                except ValueError:
                    return "Укажите числовой ID пользователя: /stats ID"
            stats = self.store.user_stats(peer_id, target)
            if not stats:
                return f"📊 Для ID {target} пока нет статистики."
            count = int(stats["message_count"])
            rank = (
                "Легенда беседы" if count >= 1000 else
                "Ветеран" if count >= 300 else
                "Активист" if count >= 100 else
                "Участник" if count >= 20 else
                "Новичок"
            )
            subscription = self.subscriptions.get(target)
            badge_line = f"\nСтатус ZENTRIX: {subscription['badge']} {subscription['tier_name']}" if subscription["tier"] else ""
            return (
                f"📊 Карточка участника ID {target}\n"
                f"Звание: {rank}\n"
                f"Сообщений: {stats['message_count']}\n"
                f"Последняя активность: {time.strftime('%d.%m.%Y %H:%M', time.localtime(stats['last_seen']))}"
                + badge_line
            )
        if command == "inactive":
            try:
                days = int(args[0]) if args else 7
            except ValueError:
                return "Количество дней должно быть числом: /inactive 7"
            if not 1 <= days <= 365:
                return "Период должен быть от 1 до 365 дней."
            rows = self.store.inactive_users(peer_id, days, 15)
            if not rows:
                return f"За последние {days} дн. не найдено участников с более давней активностью."
            lines = [
                f"• ID {row['user_id']} — последнее сообщение "
                f"{time.strftime('%d.%m.%Y %H:%M', time.localtime(row['last_seen']))}; "
                f"всего {row['message_count']}"
                for row in rows
            ]
            return f"🌙 НЕАКТИВНЫЕ УЧАСТНИКИ · {days} ДНЕЙ\n" + "\n".join(lines)

        if command == "active":
            rows = self.store.active_users(peer_id, 24, 15)
            if not rows:
                return "За последние 24 часа активность не зафиксирована."
            lines = [
                f"• ID {row['user_id']} — {row['message_count']} сообщ.; "
                f"{time.strftime('%H:%M', time.localtime(row['last_seen']))}"
                for row in rows
            ]
            return "🟢 АКТИВНЫЕ ЗА 24 ЧАСА\n" + "\n".join(lines)

        if command == "chatstats":
            summary = self.store.activity_summary(peer_id)
            return (
                "📊 СТАТИСТИКА БЕСЕДЫ\n"
                f"Участников в базе: {summary['users']}\n"
                f"Зафиксировано сообщений: {summary['messages']}\n"
                f"Активны за 24 часа: {summary['active_24h']}\n"
                f"Активны за 7 дней: {summary['active_7d']}"
            )

        if command == "top":
            rows = self.store.top_users(peer_id)
            if not rows:
                return "Пока статистики нет."
            lines = [
                f"{index}. {(self.subscriptions.get(int(row['user_id']))['badge'] if self.store.subscription_option(int(row['user_id']), 'profile_badge') else '')} "
                f"ID {row['user_id']} — {row['message_count']} сообщ."
                for index, row in enumerate(rows, 1)
            ]
            return "🏆 Актив беседы:\n" + "\n".join(lines)

        if command == "report":
            body = " ".join(args).strip()
            if len(body) < 5:
                return "Опишите вопрос или проблему: /report текст обращения"
            priority = self.subscriptions.has_tier(user_id, 1) and self.store.subscription_option(user_id, "ticket_priority")
            ticket_id = self.store.create_ticket(user_id, user_id, body, is_priority=priority)
            self.store.add_ticket_message(user_id, ticket_id, user_id, body, False)
            self.store.audit(peer_id, user_id, "ticket_opened", ticket_id, body)
            return (
                f"📨 ТИКЕТ #{ticket_id} УСПЕШНО СОЗДАН\n"
                + ("Ваше обращение отмечено как приоритетное [VIP] и передано в начало очереди.\n" if priority else "Ваше обращение передано администрации ZENTRIX.\n")
                + "Ответ администратора придёт вам в личные сообщения.\n\n"
                + f"Посмотреть обращение: /ticket {ticket_id}\n"
                + f"Чтобы дополнить открытый тикет, используйте /ticketmsg {ticket_id} текст."
            )

        if command == "ticket":
            if not args or not args[0].isdigit():
                return "Использование: /ticket ID"
            ticket = self.store.ticket_by_id(int(args[0]))
            if ticket is None:
                return "Тикет не найден."
            is_staff = (
                self.system_roles.has_permission(user_id, "support.view")
                or self.system_roles.has_permission(user_id, "support.manage")
                or self.system_roles.has_permission(user_id, "*")
            )
            if int(ticket["user_id"]) != user_id and not is_staff:
                return "⛔ Просматривать этот тикет может только его автор и команда поддержки."
            state = "открыт" if ticket["status"] == "open" else "закрыт"
            lines = [
                f"{'🛡 Администрация' if item['is_staff'] else '👤 Пользователь'} (ID {item['author_id']}): {item['message']}"
                for item in ticket["messages"][-6:]
            ]
            result = f"📨 ТИКЕТ #{ticket['id']} · {state.upper()}\nТема: {ticket['message']}\n" + ("\n".join(lines) if lines else "История сообщений пока пуста.")
            if ticket["status"] == "closed" and int(ticket["user_id"]) == user_id:
                result += f"\n\nОцените ответ от 1 до 5: /ticketrate {ticket['id']} 5"
            return result

        if command == "ticketmsg":
            if len(args) < 2 or not args[0].isdigit():
                return "Использование: /ticketmsg ID текст"
            ticket_id = int(args[0])
            ticket = self.store.ticket_by_id(ticket_id)
            if ticket is None or int(ticket["user_id"]) != user_id:
                return "Тикет с таким ID не найден или принадлежит другому пользователю."
            body = " ".join(args[1:]).strip()
            if not self.store.add_ticket_message_by_id(ticket_id, user_id, body, False):
                return "Тикет закрыт или сообщение пустое. Создайте новое обращение через /report."
            self.store.audit(peer_id, user_id, "ticket_message_added", ticket_id, body)
            return f"✉️ Сообщение добавлено в тикет #{ticket_id} и передано поддержке ZENTRIX."

        if command == "ticketrate":
            if len(args) != 2 or not args[0].isdigit() or not args[1].isdigit():
                return "Использование: /ticketrate ID оценка (от 1 до 5)"
            ok, message = self.store.rate_ticket_by_id(int(args[0]), user_id, int(args[1]))
            if ok:
                self.store.audit(peer_id, user_id, "ticket_rated", int(args[0]), args[1])
            return ("⭐ " if ok else "⚠️ ") + message

        if command in {"automod", "links", "caps", "badword", "warn", "warnings", "clearwarn", "tickets", "ticketclose", "ticketreply", "setrules", "delrules", "setnick", "delnick", "audit", "kick", "ban", "unban", "bans", "appeals", "appealaccept", "appealreject", "role"}:
            if command in {"automod", "links", "caps", "badword", "setrules", "delrules", "setnick", "delnick", "kick", "ban", "unban", "warn", "clearwarn"}:
                required_permission = "moderation.manage"
            elif command == "role":
                required_permission = "chat.manage"
            elif command in {"appeals", "appealaccept", "appealreject"}:
                required_permission = "appeals.review"
            elif command == "bans":
                required_permission = "moderation.review"
            elif command == "tickets":
                required_permission = "support.view"
            elif command in {"ticketclose", "ticketreply"}:
                required_permission = "support.manage" if command == "ticketclose" else "support.reply"
            elif command == "audit":
                required_permission = "audit.view"
            else:
                required_permission = "moderation.review"
            is_chat_admin = await bot.is_chat_admin(peer_id, user_id)
            has_system_access = (
                self.system_roles.has_permission(user_id, required_permission)
                or self.store.has_chat_permission(peer_id, user_id, required_permission)
            )
            # Keep permission inheritance within its own domain. Moderation
            # management may review moderation records, but must not grant
            # access to support, appeals, or audit data.
            if required_permission == "moderation.review":
                has_system_access = has_system_access or self.system_roles.has_permission(
                    user_id, "moderation.manage"
                )
            elif required_permission in {"support.view", "support.reply"}:
                has_system_access = has_system_access or self.system_roles.has_permission(
                    user_id, "support.manage"
                )
            if not is_chat_admin and not has_system_access:
                return "⛔ Недостаточно прав. Нужна роль администратора беседы или соответствующая системная роль ZENTRIX."
            if command in {"warn", "clearwarn", "kick", "ban", "unban"}:
                try:
                    member_response = await bot.get_conversation_members(peer_id)
                except Exception:
                    return "Не удалось проверить иерархию беседы. Операция отменена."
                member_items = member_response.get("items") if isinstance(member_response, dict) else None
                if not isinstance(member_items, list) or not member_items:
                    return "Не удалось проверить состав беседы. Операция отменена."
                actor_member = next(
                    (item for item in member_items if int(item.get("member_id", 0)) == user_id),
                    None,
                )
                if actor_member is None:
                    return "Не удалось подтвердить ваши права в беседе. Операция отменена."
                actor_level = (
                    100 if actor_member.get("is_owner")
                    else 80 if actor_member.get("is_admin")
                    else self.store.chat_role_level(peer_id, user_id)
                )
                if command != "unban" and args:
                    try:
                        target_id = int(args[0].lstrip("@"))
                    except ValueError:
                        target_id = 0
                    target_member = next(
                        (item for item in member_items if int(item.get("member_id", 0)) == target_id),
                        None,
                    )
                    if target_member is None:
                        return "Участник не найден в этой беседе. Операция отменена."
                    if target_member.get("is_owner") or target_member.get("is_admin"):
                        return "Нельзя применять это действие к владельцу или администратору VK."
                    target_level = self.store.chat_role_level(peer_id, target_id)
                    if actor_level < 100 and actor_level <= target_level:
                        return "Нельзя применять это действие к участнику с равным или более высоким приоритетом."

        if command == "ticketreply":
            if len(args) < 2 or not args[0].isdigit():
                return "Использование: /ticketreply ID текст ответа"
            ticket_id = int(args[0])
            ticket = self.store.ticket_by_id(ticket_id)
            if ticket is None or ticket["status"] != "open":
                return "Открытый тикет с таким ID не найден."
            body = " ".join(args[1:]).strip()
            if not self.store.add_ticket_message_by_id(ticket_id, user_id, body, True):
                return "Ответ пустой или превышает 1000 символов."
            self.store.audit(peer_id, user_id, "ticket_answered", ticket_id, body)
            return f"✅ Ответ сохранён в тикете #{ticket_id}. Выполняется отправка автору в личные сообщения."

        if command in {"automod", "links", "caps"}:
            if not args or args[0].casefold() not in {"on", "off", "вкл", "выкл"}:
                return f"Использование: /{command} on|off"
            enabled = args[0].casefold() in {"on", "вкл"}
            field = {"automod": "automod_enabled", "links": "links_enabled", "caps": "caps_enabled"}[command]
            self.store.set_setting(peer_id, field, enabled)
            self.store.audit(peer_id, user_id, f"{command}_{'on' if enabled else 'off'}")
            return f"✅ {command}: {'включён' if enabled else 'выключен'}."

        if command == "badword":
            if len(args) < 2 or args[0].casefold() not in {"add", "remove", "добавить", "удалить"}:
                return "Использование: /badword add|remove слово"
            add = args[0].casefold() in {"add", "добавить"}
            word = " ".join(args[1:]).strip()
            changed = self.store.change_blocked_word(peer_id, word, add)
            if changed:
                self.store.audit(peer_id, user_id, "filter_word_added" if add else "filter_word_removed", None, word)
            return ("✅ Слово добавлено в фильтр." if add else "✅ Слово удалено из фильтра.") if changed else "Ничего не изменилось: проверьте слово или его наличие в фильтре."

        if command == "appeal":
            if len(args) < 2:
                return "Использование: /appeal ID_предупреждения объяснение"
            try:
                warning_id = int(args[0])
            except ValueError:
                return "ID предупреждения должен быть числом."
            explanation = " ".join(args[1:]).strip()
            if warning_id <= 0 or len(explanation) < 10:
                return "Укажите ID предупреждения и объяснение не короче 10 символов."
            if not self.store.warning_belongs_to(peer_id, user_id, warning_id):
                return "Это предупреждение не найдено или не относится к вашему профилю в этой беседе."
            appeal_id = self.store.create_appeal(peer_id, user_id, warning_id, explanation)
            self.store.audit(peer_id, user_id, "appeal_submitted", warning_id, f"appeal_id={appeal_id}")
            return f"📨 Апелляция #{appeal_id} зарегистрирована. Решение появится после проверки модератором."

        if command == "appeals":
            rows = self.store.open_appeals(peer_id)
            if not rows:
                return "📭 Открытых апелляций нет."
            lines = [
                f"• #{row['id']} — ID {row['user_id']}, предупреждение #{row['warning_id']}: "
                f"{row['message'][:100]}"
                for row in rows
            ]
            return "📨 АПЕЛЛЯЦИИ НА РАССМОТРЕНИИ\n" + "\n".join(lines)

        if command in {"appealaccept", "appealreject"}:
            if not args:
                return f"Использование: /{command} ID [комментарий]"
            try:
                appeal_id = int(args[0])
            except ValueError:
                return "ID апелляции должен быть числом."
            note = " ".join(args[1:]).strip()
            accepted = command == "appealaccept"
            changed = self.store.decide_appeal(peer_id, appeal_id, user_id, accepted, note)
            if not changed:
                return "Открытая апелляция с таким ID не найдена."
            self.store.audit(
                peer_id, user_id, "appeal_accepted" if accepted else "appeal_rejected",
                appeal_id, note,
            )
            if accepted:
                return f"✅ Апелляция #{appeal_id} принята. Связанное предупреждение снято."
            return f"⛔ Апелляция #{appeal_id} отклонена." + (f" Комментарий: {note[:180]}" if note else "")

        if command == "ban":
            if len(args) < 1:
                return "Использование: /ban ID [время] причина\nПример: /ban 123 7d спам"
            try:
                target = int(args[0].lstrip("@"))
            except ValueError:
                return "VK ID участника должен быть числом."
            if target <= 0 or target == user_id:
                return "Укажите корректный ID другого участника."
            duration = None
            reason_parts = args[1:]
            if reason_parts and re.fullmatch(r"\d+[mhdw]", reason_parts[0].casefold()):
                amount = int(reason_parts[0][:-1])
                unit = reason_parts[0][-1].casefold()
                multiplier = {"m": 60, "h": 3600, "d": 86400, "w": 604800}[unit]
                seconds = amount * multiplier
                if amount <= 0 or seconds > 365 * 86400:
                    return "Срок бана должен быть от 1 минуты до 365 дней."
                duration = time.time() + seconds
                reason_parts = reason_parts[1:]
            reason = " ".join(reason_parts).strip() or "Причина не указана"
            action_success, result = await bot.remove_chat_member(peer_id, target)
            if not action_success:
                return "⛔ " + result
            self.store.add_ban(peer_id, target, user_id, reason, duration)
            self.store.audit(peer_id, user_id, "member_banned", target, reason)
            until = time.strftime("%d.%m.%Y %H:%M", time.localtime(duration)) if duration else "бессрочно"
            return (
                f"⛔ Участник ID {target} заблокирован.\n"
                f"Срок: {until}\nПричина: {reason[:180]}"
            )

        if command == "unban":
            if not args:
                return "Использование: /unban ID"
            try:
                target = int(args[0].lstrip("@"))
            except ValueError:
                return "VK ID участника должен быть числом."
            removed = self.store.remove_ban(peer_id, target)
            if removed:
                self.store.audit(peer_id, user_id, "member_unbanned", target)
            return "✅ Блокировка снята. Участник может вернуться в беседу." if removed else "Активная блокировка для этого ID не найдена."

        if command == "bans":
            rows = self.store.active_bans(peer_id, limit=15)
            if not rows:
                return "🔓 В этой беседе нет активных блокировок."
            lines = []
            for row in rows:
                until = (
                    time.strftime("%d.%m.%Y %H:%M", time.localtime(row["expires_at"]))
                    if row["expires_at"] else "бессрочно"
                )
                lines.append(f"• ID {row['user_id']} — до {until}; {row['reason'][:80]}")
            return "⛔ АКТИВНЫЕ БЛОКИРОВКИ\n" + "\n".join(lines)

        if command == "kick":
            if not args:
                return "Использование: /kick ID [причина]"
            try:
                target = int(args[0].lstrip("@"))
            except ValueError:
                return "VK ID участника должен быть числом."
            if target <= 0 or target == user_id:
                return "Укажите корректный ID другого участника."
            action_success, result = await bot.remove_chat_member(peer_id, target)
            if action_success:
                reason = " ".join(args[1:]).strip()
                self.store.audit(peer_id, user_id, "member_removed", target, reason)
                return f"🚪 {result}\nУчастник: ID {target}" + (f"\nПричина: {reason[:180]}" if reason else "")
            return "⛔ " + result

        if command == "warn":
            if len(args) < 2:
                return "Использование: /warn ID причина"
            try:
                target = int(args[0].lstrip("@"))
            except ValueError:
                return "ID участника должен быть числом."
            if target <= 0 or target == user_id:
                return "Укажите корректный ID другого участника."
            reason = " ".join(args[1:]).strip()
            warning_id = self.store.add_warning(peer_id, target, user_id, reason)
            self.store.audit(peer_id, user_id, "warning_issued", target, reason)
            return f"⚠️ Участнику ID {target} выдано предупреждение №{warning_id}. Причина: {reason[:200]}"

        if command == "warnings":
            if not args:
                return "Использование: /warnings ID"
            try:
                target = int(args[0].lstrip("@"))
            except ValueError:
                return "ID участника должен быть числом."
            rows = self.store.warnings(peer_id, target)
            if not rows:
                return f"У ID {target} нет предупреждений."
            return f"Предупреждения ID {target}:\n" + "\n".join(
                f"#{row['id']} — {row['reason']}" for row in rows
            )

        if command == "clearwarn":
            if not args:
                return "Использование: /clearwarn ID"
            try:
                target = int(args[0].lstrip("@"))
            except ValueError:
                return "ID участника должен быть числом."
            removed = self.store.clear_warnings(peer_id, target)
            self.store.audit(peer_id, user_id, "warnings_cleared", target, str(removed))
            return f"Удалено предупреждений: {removed}."

        if command == "tickets":
            rows = self.store.open_tickets_all()
            if not rows:
                return "📭 Открытых тикетов нет."
            return "📨 ОТКРЫТЫЕ ТИКЕТЫ ZENTRIX:\n" + "\n".join(
                f"{'💎 [VIP] ' if row.get('is_priority') else ''}• #{row['id']} — ID {row['user_id']}: {row['message'][:80]}"
                for row in rows
            )

        if command == "ticketclose":
            if not args or not args[0].isdigit():
                return "Использование: /ticketclose ID"
            ticket_id = int(args[0])
            ticket = self.store.ticket_by_id(ticket_id)
            if ticket and self.store.close_ticket_by_id(ticket_id, user_id):
                self.store.audit(peer_id, user_id, "ticket_closed", ticket_id)
                return (
                    f"🔒 ТИКЕТ #{ticket_id} ЗАКРЫТ АДМИНИСТРАТОРОМ ZENTRIX.\n"
                    f"Автор обращения: ID {ticket['user_id']}.\n"
                    "Если вопрос остался, создайте новое обращение через /report.\n"
                    f"Оцените ответ от 1 до 5: /ticketrate {ticket_id} 5"
                )
            return "Открытый тикет с таким ID не найден."

        return None
