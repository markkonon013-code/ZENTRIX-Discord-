from __future__ import annotations

import os
import sqlite3
import psycopg
import time
from pathlib import Path
from typing import Any

from vk_bot.database import connect_database, resolve_database_settings
from vk_bot.service_chats import is_ceo


def is_private_ceo_confirmation_context(sender_id: int, peer_id: int, origin_peer_id: int) -> bool:
    """A destructive CEO confirmation must come from the same owner's private dialog."""
    return sender_id > 0 and peer_id == sender_id == origin_peer_id


class _CEOAdminConnection:
    """Connection adapter for the CEO administration store."""

    def __init__(self, connection: Any, backend: str) -> None:
        self.connection = connection
        self.backend = backend

    def __enter__(self) -> "_CEOAdminConnection":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> bool:
        try:
            if exc_type is None:
                self.connection.commit()
            else:
                self.connection.rollback()
        finally:
            self.connection.close()
        return False

    def execute(self, statement: str, parameters: tuple[Any, ...] = ()) -> Any:
        if self.backend == "postgresql":
            statement = statement.replace("?", "%s").replace("INTEGER", "BIGINT")
        return self.connection.execute(statement, parameters)

    def executescript(self, script: str) -> None:
        for statement in script.split(";"):
            if statement.strip():
                self.execute(statement)


class CEOAdminStore:
    """Persistent CEO-only project controls: curators, global blacklist and maintenance."""

    def __init__(self, database_path: str | Path) -> None:
        self.path = Path(database_path)
        if os.getenv("DATABASE_URL", "").strip():
            self.database_settings = resolve_database_settings()
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.database_settings = resolve_database_settings({"DATABASE_PATH": str(self.path)})
        with self._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS department_curators (
                    user_id INTEGER NOT NULL, department TEXT NOT NULL,
                    assigned_by INTEGER NOT NULL, assigned_at REAL NOT NULL,
                    PRIMARY KEY(user_id, department)
                );
                CREATE TABLE IF NOT EXISTS global_blacklist (
                    target_type TEXT NOT NULL CHECK(target_type IN ('user','chat')),
                    target_id INTEGER NOT NULL, reason TEXT NOT NULL DEFAULT '',
                    added_by INTEGER NOT NULL, created_at REAL NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1, PRIMARY KEY(target_type, target_id)
                );
                CREATE TABLE IF NOT EXISTS project_settings (
                    setting_key TEXT PRIMARY KEY, setting_value TEXT NOT NULL,
                    updated_by INTEGER NOT NULL, updated_at REAL NOT NULL
                );
                """
            )

    def _connect(self) -> _CEOAdminConnection:
        return _CEOAdminConnection(connect_database(self.database_settings), self.database_settings.backend)
    @staticmethod
    def normalize_department(department: str) -> str:
        label = department.strip()
        aliases = {
            "support": "support", "поддержка": "support", "техподдержка": "support",
            "chats": "chats", "чат": "chats", "чаты": "chats", "контроль бесед": "chats",
        }
        return aliases.get(label.casefold(), label)

    def set_curator(self, user_id: int, department: str, actor_id: int) -> bool:
        label = self.normalize_department(department)
        if user_id <= 0 or not label or len(label) > 80:
            raise ValueError("Укажите корректный ID и отдел (1–80 символов).")
        with self._connect() as db:
            cursor = db.execute(
                """INSERT INTO department_curators(user_id,department,assigned_by,assigned_at)
                VALUES(?,?,?,?) ON CONFLICT(user_id,department) DO UPDATE SET
                assigned_by=excluded.assigned_by, assigned_at=excluded.assigned_at""",
                (user_id, label, actor_id, time.time()),
            )
        return cursor.rowcount > 0

    def remove_curator(self, user_id: int, department: str | None = None) -> int:
        with self._connect() as db:
            if department:
                cursor = db.execute(
                    "DELETE FROM department_curators WHERE user_id=? AND department=?",
                    (user_id, self.normalize_department(department)),
                )
            else:
                cursor = db.execute("DELETE FROM department_curators WHERE user_id=?", (user_id,))
        return int(cursor.rowcount)

    def is_curator(self, user_id: int, department: str) -> bool:
        with self._connect() as db:
            row = db.execute(
                "SELECT 1 FROM department_curators WHERE user_id=? AND department=?",
                (user_id, department),
            ).fetchone()
        return row is not None

    def list_curators(self) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT user_id,department,assigned_by,assigned_at FROM department_curators ORDER BY department,user_id"
            ).fetchall()
        return [dict(row) for row in rows]

    def set_blacklist(self, target_type: str, target_id: int, actor_id: int, reason: str = "") -> bool:
        if target_type not in {"user", "chat"} or target_id <= 0:
            raise ValueError("Некорректная цель глобального ЧС.")
        if target_type == "user" and target_id >= 2_000_000_000:
            raise ValueError("Для пользователя укажите VK ID, а не peer_id беседы.")
        if target_type == "chat" and target_id < 2_000_000_001:
            raise ValueError("Для беседы укажите корректный peer_id (от 2000000001).")
        if target_type == "user" and is_ceo(target_id):
            raise ValueError("CEO защищён от глобального чёрного списка.")
        if len(reason) > 500:
            raise ValueError("Причина не должна превышать 500 символов.")
        with self._connect() as db:
            cursor = db.execute(
                """INSERT INTO global_blacklist(target_type,target_id,reason,added_by,created_at,active)
                VALUES(?,?,?,?,?,1) ON CONFLICT(target_type,target_id) DO UPDATE SET
                reason=excluded.reason,added_by=excluded.added_by,created_at=excluded.created_at,active=1""",
                (target_type, target_id, reason.strip(), actor_id, time.time()),
            )
        return cursor.rowcount > 0

    def remove_blacklist(self, target_type: str, target_id: int) -> bool:
        with self._connect() as db:
            cursor = db.execute(
                "UPDATE global_blacklist SET active=0 WHERE target_type=? AND target_id=? AND active=1",
                (target_type, target_id),
            )
        return cursor.rowcount > 0

    def is_user_blocked(self, user_id: int) -> bool:
        """Check message-level blacklist while preserving immutable CEO immunity."""
        return user_id > 0 and not is_ceo(user_id) and self.is_blacklisted("user", user_id) is not None

    def is_blacklisted(self, target_type: str, target_id: int) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT target_type,target_id,reason,added_by,created_at FROM global_blacklist "
                "WHERE target_type=? AND target_id=? AND active=1",
                (target_type, target_id),
            ).fetchone()
        return dict(row) if row else None

    def set_maintenance(self, enabled: bool, actor_id: int) -> None:
        with self._connect() as db:
            db.execute(
                """INSERT INTO project_settings(setting_key,setting_value,updated_by,updated_at)
                VALUES('maintenance',?,?,?) ON CONFLICT(setting_key) DO UPDATE SET
                setting_value=excluded.setting_value,updated_by=excluded.updated_by,updated_at=excluded.updated_at""",
                ("on" if enabled else "off", actor_id, time.time()),
            )

    def maintenance_enabled(self) -> bool:
        with self._connect() as db:
            row = db.execute(
                "SELECT setting_value FROM project_settings WHERE setting_key='maintenance'"
            ).fetchone()
        return bool(row and row["setting_value"] == "on")

    def global_stats(self) -> dict[str, Any]:
        now = time.time()
        result: dict[str, Any] = {
            "active_chats": 0, "users": 0, "vip": 0, "prime": 0,
            "ultimate": 0, "tickets_24h": 0, "open_tickets": 0,
        }
        with self._connect() as db:
            for key, query in (
                ("active_chats", "SELECT COUNT(*) AS total FROM chats WHERE is_active=1"),
                ("users", "SELECT COUNT(*) AS total FROM users"),
                ("tickets_24h", "SELECT COUNT(*) AS total FROM tickets WHERE created_at>=?"),
                ("open_tickets", "SELECT COUNT(*) AS total FROM tickets WHERE status='open'"),
            ):
                try:
                    row = db.execute(query, (now - 86400,)) if key == "tickets_24h" else db.execute(query)
                    result[key] = int(row.fetchone()["total"])
                except (sqlite3.OperationalError, psycopg.errors.UndefinedTable):
                    result[key] = 0
            try:
                rows = db.execute(
                    "SELECT tier,COUNT(*) AS total FROM subscriptions "
                    "WHERE status='active' AND (expires_at IS NULL OR expires_at>?) GROUP BY tier",
                    (now,),
                ).fetchall()
                tier_keys = {1: "vip", 2: "prime", 3: "ultimate"}
                for row in rows:
                    key = tier_keys.get(int(row["tier"]))
                    if key:
                        result[key] = int(row["total"])
            except (sqlite3.OperationalError, psycopg.errors.UndefinedTable):
                pass
        return result

    def staff_report(self, days: int = 7) -> list[dict[str, Any]]:
        cutoff = time.time() - max(1, min(days, 30)) * 86400
        with self._connect() as db:
            assignments = db.execute(
                "SELECT user_id,role_key FROM system_role_assignments ORDER BY user_id,role_key"
            ).fetchall()
            actions = db.execute(
                "SELECT actor_id,COUNT(*) AS action_count,MAX(created_at) AS last_action "
                "FROM admin_logs WHERE created_at>=? GROUP BY actor_id",
                (cutoff,),
            ).fetchall()
            try:
                activity = db.execute(
                    """
                    SELECT vk_id,
                        SUM(CASE WHEN action='warning_issued' THEN 1 ELSE 0 END) AS warns,
                        SUM(CASE WHEN action='ticket_closed' THEN 1 ELSE 0 END) AS tickets_closed,
                        COUNT(DISTINCT peer_id) AS chats_checked,
                        SUM(CASE WHEN action='ticket_rated' THEN value ELSE 0 END) AS rating_sum,
                        SUM(CASE WHEN action='ticket_rated' THEN 1 ELSE 0 END) AS rating_count,
                        COUNT(*) AS activity_count,
                        MAX(created_at) AS last_activity
                    FROM staff_activity
                    WHERE created_at>=?
                    GROUP BY vk_id
                    """,
                    (cutoff,),
                ).fetchall()
            except (sqlite3.OperationalError, psycopg.errors.UndefinedTable):
                activity = []
            try:
                curators = db.execute(
                    "SELECT user_id,department FROM department_curators ORDER BY user_id,department"
                ).fetchall()
            except (sqlite3.OperationalError, psycopg.errors.UndefinedTable):
                curators = []
        from vk_bot.system_roles import ROLE_DEFINITIONS
        staff: dict[int, dict[str, Any]] = {}

        def ensure_staff(user_id: int) -> dict[str, Any]:
            return staff.setdefault(user_id, {
                "user_id": user_id, "roles": [], "actions_7d": 0, "last_action": None,
                "warns": 0, "tickets_closed": 0, "chats_checked": 0,
                "rating_sum": 0, "rating_count": 0,
            })

        for row in assignments:
            role_key = str(row["role_key"])
            if role_key in {"vip_user", "premium_user", "verified_user", "beta_tester", "trusted_user", "observer"}:
                continue
            user_id = int(row["user_id"])
            item = ensure_staff(user_id)
            definition = ROLE_DEFINITIONS.get(role_key)
            item["roles"].append(definition["name"] if definition else role_key)
        for row in curators:
            user_id = int(row["user_id"])
            item = ensure_staff(user_id)
            department_names = {"support": "техподдержка", "chats": "контроль бесед"}
            label = "Куратор: " + department_names.get(str(row["department"]), str(row["department"]))
            if label not in item["roles"]:
                item["roles"].append(label)
        for row in actions:
            item = ensure_staff(int(row["actor_id"]))
            item["actions_7d"] += int(row["action_count"])
            item["last_action"] = row["last_action"]
        for row in activity:
            item = ensure_staff(int(row["vk_id"]))
            item["actions_7d"] += int(row["activity_count"])
            item["warns"] = int(row["warns"] or 0)
            item["tickets_closed"] = int(row["tickets_closed"] or 0)
            item["chats_checked"] = int(row["chats_checked"] or 0)
            item["rating_sum"] = int(row["rating_sum"] or 0)
            item["rating_count"] = int(row["rating_count"] or 0)
            last_activity = row["last_activity"]
            if last_activity is not None and (
                item["last_action"] is None or float(last_activity) > float(item["last_action"])
            ):
                item["last_action"] = last_activity
        result = list(staff.values())
        for item in result:
            item["rating"] = round(item["rating_sum"] / item["rating_count"], 2) if item["rating_count"] else None
        return sorted(result, key=lambda item: (-item["actions_7d"], item["user_id"]))

    def recent_admin_logs(self, limit: int = 20) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 100))
        with self._connect() as db:
            rows = db.execute(
                "SELECT actor_id,action,target_id,details,created_at FROM admin_logs "
                "ORDER BY created_at DESC LIMIT ?", (safe_limit,)
            ).fetchall()
        return [dict(row) for row in rows]
