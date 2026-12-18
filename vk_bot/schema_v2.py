from __future__ import annotations

from typing import Any


SCHEMA_VERSION = 2


def migrate_schema_v2(db: Any) -> None:
    """Add the GRAND-style core tables on either supported database backend."""
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at REAL NOT NULL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS users (
            vk_id INTEGER PRIMARY KEY,
            global_role TEXT NOT NULL DEFAULT 'user',
            sub_level INTEGER NOT NULL DEFAULT 0 CHECK(sub_level BETWEEN 0 AND 3),
            sub_expires_at REAL,
            is_blacklisted INTEGER NOT NULL DEFAULT 0 CHECK(is_blacklisted IN (0,1)),
            msg_count INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL DEFAULT (unixepoch()),
            updated_at REAL NOT NULL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS chats (
            peer_id INTEGER PRIMARY KEY,
            owner_id INTEGER,
            is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)),
            unity_id INTEGER,
            prefix TEXT NOT NULL DEFAULT '/',
            chat_warns INTEGER NOT NULL DEFAULT 0 CHECK(chat_warns BETWEEN 0 AND 3),
            settings_json TEXT NOT NULL DEFAULT '{}',
            created_at REAL NOT NULL DEFAULT (unixepoch()),
            updated_at REAL NOT NULL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS chat_members (
            peer_id INTEGER NOT NULL,
            vk_id INTEGER NOT NULL,
            role_priority INTEGER NOT NULL DEFAULT 0 CHECK(role_priority BETWEEN 0 AND 100),
            nickname TEXT,
            warns INTEGER NOT NULL DEFAULT 0,
            mute_until REAL,
            has_immunity INTEGER NOT NULL DEFAULT 0 CHECK(has_immunity IN (0,1)),
            last_msg_at REAL,
            PRIMARY KEY (peer_id, vk_id)
        );
        CREATE INDEX IF NOT EXISTS idx_chat_members_priority
            ON chat_members(peer_id, role_priority DESC);

        CREATE TABLE IF NOT EXISTS unities (
            unity_id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            created_at REAL NOT NULL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS game_accounts (
            vk_id INTEGER PRIMARY KEY,
            balance BIGINT NOT NULL DEFAULT 1500000 CHECK(balance >= 0),
            created_at REAL NOT NULL DEFAULT (unixepoch()),
            updated_at REAL NOT NULL DEFAULT (unixepoch())
        );

        CREATE TABLE IF NOT EXISTS game_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            vk_id BIGINT NOT NULL,
            amount BIGINT NOT NULL,
            reason TEXT NOT NULL,
            reference_id BIGINT,
            created_at REAL NOT NULL DEFAULT (unixepoch())
        );
        CREATE INDEX IF NOT EXISTS idx_game_transactions_user
            ON game_transactions(vk_id, created_at DESC);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_game_transactions_idempotency
            ON game_transactions(vk_id, reason, reference_id)
            WHERE reference_id IS NOT NULL;

        CREATE TABLE IF NOT EXISTS giveaways (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id BIGINT NOT NULL,
            post_id BIGINT NOT NULL,
            prize_amount BIGINT NOT NULL CHECK(prize_amount > 0),
            ends_at REAL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by BIGINT NOT NULL,
            winner_id BIGINT,
            created_at REAL NOT NULL DEFAULT (unixepoch()),
            closed_at REAL,
            UNIQUE(owner_id, post_id)
        );

        CREATE TABLE IF NOT EXISTS giveaway_entries (
            giveaway_id BIGINT NOT NULL,
            vk_id BIGINT NOT NULL,
            comment_id BIGINT NOT NULL UNIQUE,
            created_at REAL NOT NULL,
            PRIMARY KEY (giveaway_id, vk_id)
        );

        CREATE TABLE IF NOT EXISTS giveaway_comment_replies (
            comment_id BIGINT PRIMARY KEY,
            post_id BIGINT NOT NULL,
            created_at REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS staff_stats (
            vk_id INTEGER PRIMARY KEY,
            warns INTEGER NOT NULL DEFAULT 0,
            tickets_closed INTEGER NOT NULL DEFAULT 0,
            chats_checked INTEGER NOT NULL DEFAULT 0,
            rating_sum INTEGER NOT NULL DEFAULT 0,
            rating_count INTEGER NOT NULL DEFAULT 0,
            hired_at REAL
        );
        """
    )

    # Preserve legacy activity and settings by copying them into the new normalized model.
    db.execute(
        """
        INSERT OR IGNORE INTO users(vk_id, msg_count)
        SELECT user_id, SUM(message_count)
        FROM user_stats
        GROUP BY user_id
        """
    )
    db.execute(
        """
        INSERT OR IGNORE INTO chats(peer_id, is_active)
        SELECT peer_id, 1 FROM chat_settings
        """
    )
    db.execute(
        """
        INSERT OR IGNORE INTO chat_members(peer_id, vk_id, last_msg_at)
        SELECT peer_id, user_id, MAX(last_seen)
        FROM user_stats
        GROUP BY peer_id, user_id
        """
    )
    db.execute(
        """
        UPDATE chat_members
        SET warns = (
            SELECT COUNT(*) FROM warnings
            WHERE warnings.peer_id = chat_members.peer_id
              AND warnings.user_id = chat_members.vk_id
        )
        """
    )
    # Staff statistics are populated by the recruitment workflow after hiring.
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations(version) VALUES (?)",
        (SCHEMA_VERSION,),
    )
