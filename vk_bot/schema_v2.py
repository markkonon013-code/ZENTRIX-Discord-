from __future__ import annotations

import sqlite3


SCHEMA_VERSION = 1


def migrate_schema_v2(db: sqlite3.Connection) -> None:
    """Add the GRAND-style core tables without removing or rewriting legacy data."""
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
    db.execute(
        """
        INSERT OR IGNORE INTO staff_stats(vk_id)
        SELECT user_id FROM system_role_assignments
        WHERE role_key IN (
            'support_agent', 'support_lead', 'senior_support',
            'activation_agent', 'chat_control_lead', 'conversation_inspector'
        )
        """
    )
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations(version) VALUES (?)",
        (SCHEMA_VERSION,),
    )
