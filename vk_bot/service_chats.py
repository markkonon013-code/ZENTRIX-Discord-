from __future__ import annotations

import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import psycopg

from vk_bot.database import connect_database, resolve_database_settings


# Both names are supported for backwards compatibility. IDs are deployment
# configuration, never database-backed roles. When both are set, their values
# are combined so a migration does not accidentally remove an existing owner.
def owner_ids() -> frozenset[int]:
    """Return immutable owner IDs; malformed configuration fails closed."""
    configured: list[str] = []
    for variable in ("OWNER_IDS", "ZENTRIX_OWNER_IDS"):
        raw = os.getenv(variable, "")
        configured.extend(value.strip() for value in raw.replace(";", ",").split(",") if value.strip())

    if not configured:
        return frozenset()

    # Reject the entire configuration rather than silently accepting a partial
    # list: a typo must not create an unexpected or incomplete owner set.
    if any(not value.isascii() or not value.isdecimal() or int(value) <= 0 for value in configured):
        return frozenset()
    return frozenset(int(value) for value in configured)


def is_ceo(user_id: int) -> bool:
    return user_id in owner_ids()


# Every staff role has an explicit minimum-access rank. User-only statuses are excluded.
ROLE_RANKS = {
    # Level 1 — trainees and junior staff.
    "moderator_trainee": 1, "junior_support": 1, "junior_moderator": 1,
    "junior_activation_agent": 1, "chat_control_trainee": 1, "ambassador": 1,
    # Level 2 — specialists and operational staff.
    "support_agent": 2, "moderator": 2, "chat_moderator": 2, "activation_agent": 2,
    "anti_spam_moderator": 2, "appeals_moderator": 2, "ticket_manager": 2,
    "complaints_manager": 2, "user_relations": 2, "knowledge_manager": 2,
    "backend_developer": 2, "api_engineer": 2, "qa_engineer": 2,
    "community_manager": 2, "chat_manager": 2, "event_manager": 2,
    "content_manager": 2, "news_editor": 2, "partner_manager": 2, "vip_manager": 2,
    "conversation_inspector": 2, "connection_support": 2, "analyst": 2,
    "auditor": 2,
    # Level 3 — senior staff and department/project leads.
    "senior_support": 3, "senior_moderator": 3, "chief_moderator": 3,
    "support_lead": 3, "chat_control_lead": 3, "chat_control_deputy": 3,
    "senior_activation_agent": 3, "deputy_admin": 3, "operations_manager": 3,
    "project_manager": 3, "release_manager": 3,
    # Level 4 — project and technical leadership.
    "system_director": 4, "system_admin": 4, "technical_director": 4,
    "security_director": 4, "developer": 4, "lead_developer": 4,
    "database_admin": 4, "devops_engineer": 4, "infrastructure_admin": 4,
}


class _ServiceChatConnection:
    def __init__(self, connection: Any, backend: str) -> None:
        self.connection = connection
        self.backend = backend
    def execute(self, statement: str, parameters: tuple[Any, ...] = ()) -> Any:
        if self.backend == 'postgresql':
            if statement.strip().upper() == 'BEGIN IMMEDIATE':
                statement = 'BEGIN'
            else:
                statement = statement.replace('?', '%s')
        return self.connection.execute(statement, parameters)

class ServiceChatRegistry:
    '''Registry of restricted project conversations and staff dismissal history.'''
    def __init__(self, database_path: str | Path) -> None:
        self.path = Path(database_path)
        if os.getenv('DATABASE_URL', '').strip():
            self.database_settings = resolve_database_settings()
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.database_settings = resolve_database_settings({'DATABASE_PATH': str(self.path)})
        self._initialize()

    @contextmanager
    def _connect(self) -> Iterator[_ServiceChatConnection]:
        connection = connect_database(self.database_settings)
        try:
            yield _ServiceChatConnection(connection, self.database_settings.backend)
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connect() as db:
            if self.database_settings.backend == 'postgresql':
                db.execute('''CREATE TABLE IF NOT EXISTS service_chats (peer_id BIGINT PRIMARY KEY CHECK(peer_id >= 2000000000), title TEXT NOT NULL, min_role_level SMALLINT NOT NULL CHECK(min_role_level BETWEEN 1 AND 4), added_by BIGINT NOT NULL, created_at DOUBLE PRECISION NOT NULL)''')
                db.execute('''CREATE TABLE IF NOT EXISTS staff_stats (vk_id BIGINT PRIMARY KEY, warns BIGINT NOT NULL DEFAULT 0, tickets_closed BIGINT NOT NULL DEFAULT 0, chats_checked BIGINT NOT NULL DEFAULT 0, rating_sum BIGINT NOT NULL DEFAULT 0, rating_count BIGINT NOT NULL DEFAULT 0, hired_at DOUBLE PRECISION, status TEXT NOT NULL DEFAULT 'active', dismissed_at DOUBLE PRECISION, dismissed_by BIGINT, dismissal_reason TEXT NOT NULL DEFAULT '')''')
                db.execute('''CREATE TABLE IF NOT EXISTS admin_logs (id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, actor_id BIGINT NOT NULL, action TEXT NOT NULL, target_id BIGINT, details TEXT NOT NULL DEFAULT '', created_at DOUBLE PRECISION NOT NULL)''')
                db.execute('''CREATE TABLE IF NOT EXISTS staff_history (id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, vk_id BIGINT NOT NULL, global_role TEXT NOT NULL, staff_stats_json TEXT NOT NULL DEFAULT '{}', reason TEXT NOT NULL, dismissed_by BIGINT NOT NULL, dismissed_at DOUBLE PRECISION NOT NULL)''')
                rows = db.execute("SELECT column_name FROM information_schema.columns WHERE table_schema=current_schema() AND table_name='staff_stats'").fetchall()
                columns = {row['column_name'] for row in rows}
            else:
                db.execute('''CREATE TABLE IF NOT EXISTS service_chats (peer_id INTEGER PRIMARY KEY CHECK(peer_id >= 2000000000), title TEXT NOT NULL, min_role_level INTEGER NOT NULL CHECK(min_role_level BETWEEN 1 AND 4), added_by INTEGER NOT NULL, created_at REAL NOT NULL)''')
                db.execute('''CREATE TABLE IF NOT EXISTS staff_stats (vk_id INTEGER PRIMARY KEY, warns INTEGER NOT NULL DEFAULT 0, tickets_closed INTEGER NOT NULL DEFAULT 0, chats_checked INTEGER NOT NULL DEFAULT 0, rating_sum INTEGER NOT NULL DEFAULT 0, rating_count INTEGER NOT NULL DEFAULT 0, hired_at REAL, status TEXT NOT NULL DEFAULT 'active', dismissed_at REAL, dismissed_by INTEGER, dismissal_reason TEXT NOT NULL DEFAULT '')''')
                db.execute('''CREATE TABLE IF NOT EXISTS admin_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, actor_id INTEGER NOT NULL, action TEXT NOT NULL, target_id INTEGER, details TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL)''')
                db.execute('''CREATE TABLE IF NOT EXISTS staff_history (id INTEGER PRIMARY KEY AUTOINCREMENT, vk_id INTEGER NOT NULL, global_role TEXT NOT NULL, staff_stats_json TEXT NOT NULL DEFAULT '{}', reason TEXT NOT NULL, dismissed_by INTEGER NOT NULL, dismissed_at REAL NOT NULL)''')
                columns = {row['name'] for row in db.execute('PRAGMA table_info(staff_stats)').fetchall()}
            for name, declaration in (
                ('status', "TEXT NOT NULL DEFAULT 'active'"),
                ('dismissed_at', 'DOUBLE PRECISION' if self.database_settings.backend == 'postgresql' else 'REAL'),
                ('dismissed_by', 'BIGINT' if self.database_settings.backend == 'postgresql' else 'INTEGER'),
                ('dismissal_reason', "TEXT NOT NULL DEFAULT ''"),
            ):
                if name not in columns:
                    db.execute(f'ALTER TABLE staff_stats ADD COLUMN {name} {declaration}')
            db.execute('CREATE INDEX IF NOT EXISTS idx_admin_logs_created ON admin_logs(created_at DESC)')
    def register(self, peer_id: int, title: str, min_role_level: int, actor_id: int) -> None:
        if peer_id < 2_000_000_000 or not 1 <= min_role_level <= 4:
            raise ValueError("Invalid service chat settings.")
        label = title.strip()
        if not label or len(label) > 100:
            raise ValueError("Service chat title must contain 1-100 characters.")
        with self._connect() as db:
            db.execute(
                "INSERT INTO service_chats(peer_id,title,min_role_level,added_by,created_at) "
                "VALUES(?,?,?,?,?) ON CONFLICT(peer_id) DO UPDATE SET "
                "title=excluded.title,min_role_level=excluded.min_role_level,"
                "added_by=excluded.added_by,created_at=excluded.created_at",
                (peer_id, label, min_role_level, actor_id, time.time()),
            )

    def set_min_role_level(self, peer_id: int, min_role_level: int, actor_id: int) -> bool:
        if not 1 <= min_role_level <= 4:
            raise ValueError("Minimum role level must be between 1 and 4.")
        with self._connect() as db:
            cursor = db.execute(
                "UPDATE service_chats SET min_role_level=?, added_by=? WHERE peer_id=?",
                (min_role_level, actor_id, peer_id),
            )
        return cursor.rowcount > 0

    def remove(self, peer_id: int) -> bool:
        with self._connect() as db:
            cursor = db.execute("DELETE FROM service_chats WHERE peer_id=?", (peer_id,))
        return cursor.rowcount > 0

    def get(self, peer_id: int) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM service_chats WHERE peer_id=?", (peer_id,)).fetchone()
        return dict(row) if row else None

    def list_all(self) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM service_chats ORDER BY min_role_level, title").fetchall()
        return [dict(row) for row in rows]

    def staff_access(self, vk_id: int) -> dict[str, Any]:
        with self._connect() as db:
            user = db.execute(
                "SELECT global_role FROM users WHERE vk_id=?", (vk_id,)
            ).fetchone()
            global_role = str(user["global_role"] or "user") if user else "user"
            role_keys = {global_role} if global_role != "user" else set()
            try:
                rows = db.execute(
                    "SELECT role_key FROM system_role_assignments WHERE user_id=?",
                    (vk_id,),
                ).fetchall()
                role_keys.update(str(row["role_key"]) for row in rows)
            except (sqlite3.OperationalError, psycopg.errors.UndefinedTable):
                pass
        ranks = [ROLE_RANKS[key] for key in role_keys if key in ROLE_RANKS]
        rank = max(ranks, default=0)
        return {"active": rank > 0, "rank": rank, "global_role": global_role}

    def demote_staff(self, vk_id: int, actor_id: int, reason: str) -> int:
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            user = db.execute(
                "SELECT global_role FROM users WHERE vk_id=?", (vk_id,)
            ).fetchone()
            global_role = str(user["global_role"] or "user") if user else "user"
            stats = db.execute(
                "SELECT * FROM staff_stats WHERE vk_id=?", (vk_id,)
            ).fetchone()
            import json
            db.execute(
                "INSERT INTO staff_history(vk_id,global_role,staff_stats_json,reason,dismissed_by,dismissed_at) "
                "VALUES(?,?,?,?,?,?)",
                (vk_id, global_role, json.dumps(dict(stats) if stats else {}, ensure_ascii=False),
                 reason, actor_id, now),
            )
            db.execute(
                "INSERT INTO users(vk_id,global_role) VALUES(?,'user') "
                "ON CONFLICT(vk_id) DO UPDATE SET global_role='user',updated_at=excluded.updated_at",
                (vk_id,),
            )
            removed = 0
            try:
                removed = db.execute(
                    "DELETE FROM system_role_assignments WHERE user_id=?", (vk_id,)
                ).rowcount
            except sqlite3.OperationalError:
                pass
            if stats:
                db.execute(
                    "UPDATE staff_stats SET status='dismissed',dismissed_at=?,dismissed_by=?,"
                    "dismissal_reason=? WHERE vk_id=?",
                    (now, actor_id, reason[:500], vk_id),
                )
            return int(removed)

    def admin_log(self, actor_id: int, action: str, target_id: int | None, details: str = "") -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO admin_logs(actor_id,action,target_id,details,created_at) VALUES(?,?,?,?,?)",
                (actor_id, action, target_id, details[:1000], time.time()),
            )
