from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from typing import Any

from vk_bot.database import connect_database, resolve_database_settings


class _AntiRaidConnection:
    """Small SQLite/PostgreSQL compatibility layer for AntiRaid storage."""

    def __init__(self, connection: Any, backend: str) -> None:
        self.connection = connection
        self.backend = backend

    def __enter__(self) -> "_AntiRaidConnection":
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
            statement = statement.replace("?", "%s")
            if statement.lstrip().upper().startswith("INSERT OR IGNORE INTO"):
                statement = statement.replace("INSERT OR IGNORE INTO", "INSERT INTO", 1)
                statement += " ON CONFLICT DO NOTHING"
        return self.connection.execute(statement, parameters)

    def executescript(self, script: str) -> None:
        for statement in script.split(";"):
            if statement.strip():
                self.execute(statement)


class AntiRaidGuard:
    """Persistent join-spike detector. It alerts moderators but never removes users."""

    def __init__(self, database_path: str | Path) -> None:
        self.path = Path(database_path)
        if os.getenv("DATABASE_URL", "").strip():
            self.database_settings = resolve_database_settings()
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.database_settings = resolve_database_settings({"DATABASE_PATH": str(self.path)})
        with self._connect() as db:
            id_type = "BIGINT" if self.database_settings.backend == "postgresql" else "INTEGER"
            real_type = "DOUBLE PRECISION" if self.database_settings.backend == "postgresql" else "REAL"
            db.executescript(
                f"""
                CREATE TABLE IF NOT EXISTS antiraid_settings (
                    peer_id {id_type} PRIMARY KEY,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    threshold INTEGER NOT NULL DEFAULT 6,
                    window_seconds INTEGER NOT NULL DEFAULT 30,
                    cooldown_until {real_type} NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS antiraid_joins (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    peer_id {id_type} NOT NULL,
                    user_id {id_type} NOT NULL,
                    joined_at {real_type} NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_antiraid_joins_window
                    ON antiraid_joins(peer_id, joined_at);
                """
            )

    def _connect(self) -> _AntiRaidConnection:
        return _AntiRaidConnection(
            connect_database(self.database_settings),
            self.database_settings.backend,
        )

    def settings(self, peer_id: int) -> dict[str, Any]:
        with self._connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO antiraid_settings(peer_id) VALUES (?)",
                (peer_id,),
            )
            row = db.execute(
                "SELECT * FROM antiraid_settings WHERE peer_id=?", (peer_id,)
            ).fetchone()
        return dict(row)

    def configure(
        self,
        peer_id: int,
        *,
        enabled: bool | None = None,
        threshold: int | None = None,
        window_seconds: int | None = None,
    ) -> dict[str, Any]:
        if threshold is not None and not 3 <= threshold <= 30:
            raise ValueError("Порог должен быть от 3 до 30 вступлений.")
        if window_seconds is not None and not 10 <= window_seconds <= 300:
            raise ValueError("Окно должно быть от 10 до 300 секунд.")
        current = self.settings(peer_id)
        with self._connect() as db:
            db.execute(
                "UPDATE antiraid_settings SET enabled=?,threshold=?,window_seconds=? "
                "WHERE peer_id=?",
                (
                    int(enabled) if enabled is not None else current["enabled"],
                    threshold if threshold is not None else current["threshold"],
                    window_seconds if window_seconds is not None else current["window_seconds"],
                    peer_id,
                ),
            )
        return self.settings(peer_id)

    def record_join(self, peer_id: int, user_id: int, now: float | None = None) -> dict[str, Any]:
        stamp = time.time() if now is None else now
        config = self.settings(peer_id)
        with self._connect() as db:
            db.execute(
                "INSERT INTO antiraid_joins(peer_id,user_id,joined_at) "
                "SELECT ?,?,? WHERE NOT EXISTS ("
                "SELECT 1 FROM antiraid_joins WHERE peer_id=? AND user_id=? AND joined_at>=?)",
                (peer_id, user_id, stamp, peer_id, user_id, stamp - 60),
            )
            # The largest supported detection window is 300 seconds, so older
            # rows cannot affect any chat's detector or status. Prune globally
            # to prevent inactive conversations from retaining stale rows forever.
            db.execute(
                "DELETE FROM antiraid_joins WHERE joined_at<?",
                (stamp - 300,),
            )
            row = db.execute(
                "SELECT COUNT(DISTINCT user_id) AS total FROM antiraid_joins "
                "WHERE peer_id=? AND joined_at>=?",
                (peer_id, stamp - config["window_seconds"]),
            ).fetchone()
            count = int(row["total"])
            triggered = bool(
                config["enabled"]
                and count >= config["threshold"]
                and stamp >= float(config["cooldown_until"])
            )
            if triggered:
                db.execute(
                    "UPDATE antiraid_settings SET cooldown_until=? WHERE peer_id=?",
                    (stamp + 120, peer_id),
                )
        return {
            "enabled": bool(config["enabled"]),
            "count": count,
            "threshold": int(config["threshold"]),
            "window_seconds": int(config["window_seconds"]),
            "triggered": triggered,
        }

    def status(self, peer_id: int, now: float | None = None) -> dict[str, Any]:
        stamp = time.time() if now is None else now
        config = self.settings(peer_id)
        with self._connect() as db:
            row = db.execute(
                "SELECT COUNT(DISTINCT user_id) AS total FROM antiraid_joins "
                "WHERE peer_id=? AND joined_at>=?",
                (peer_id, stamp - config["window_seconds"]),
            ).fetchone()
        return {
            "enabled": bool(config["enabled"]),
            "count": int(row["total"]),
            "threshold": int(config["threshold"]),
            "window_seconds": int(config["window_seconds"]),
            "cooldown_until": float(config["cooldown_until"]),
        }

    async def handle_command(self, bot: Any, peer_id: int, user_id: int, args: list[str]) -> str:
        if not args or args[0].casefold() in {"status", "статус"}:
            state = self.status(peer_id)
            return (
                "🛡 ANTIRAID · СОСТОЯНИЕ\n"
                f"Защита: {'включена' if state['enabled'] else 'выключена'}\n"
                f"Порог: {state['threshold']} вступлений за {state['window_seconds']} сек.\n"
                f"Вступлений в текущем окне: {state['count']}\n"
                "Автоматическое исключение участников отключено."
            )

        is_admin = await bot.is_chat_admin(peer_id, user_id)
        has_system_access = bot.features.system_roles.has_permission(
            user_id, "moderation.manage"
        )
        if not is_admin and not has_system_access:
            return "⛔ Управлять AntiRaid могут администраторы беседы и сотрудники ZENTRIX с правом moderation.manage."

        action = args[0].casefold()
        if action in {"on", "вкл", "off", "выкл"}:
            enabled = action in {"on", "вкл"}
            state = self.configure(peer_id, enabled=enabled)
            bot.features.store.audit(
                peer_id, user_id, "antiraid_on" if enabled else "antiraid_off"
            )
            return (
                f"✅ AntiRaid {'включён' if enabled else 'выключен'}. "
                f"Порог: {state['threshold']} вступлений за {state['window_seconds']} сек."
            )
        if action in {"limit", "порог"} and len(args) == 2:
            try:
                threshold = int(args[1])
            except ValueError:
                return "Порог должен быть числом от 3 до 30."
            try:
                state = self.configure(peer_id, threshold=threshold)
            except ValueError as exc:
                return str(exc)
            bot.features.store.audit(peer_id, user_id, "antiraid_threshold", None, str(threshold))
            return f"✅ Порог AntiRaid установлен: {state['threshold']} вступлений."
        if action in {"window", "окно"} and len(args) == 2:
            try:
                seconds = int(args[1])
            except ValueError:
                return "Окно должно быть числом от 10 до 300 секунд."
            try:
                state = self.configure(peer_id, window_seconds=seconds)
            except ValueError as exc:
                return str(exc)
            bot.features.store.audit(peer_id, user_id, "antiraid_window", None, str(seconds))
            return f"✅ Временное окно AntiRaid: {state['window_seconds']} сек."
        return (
            "Использование: /antiraid on|off|status\n"
            "/antiraid limit 6 — порог 3–30 вступлений\n"
            "/antiraid window 30 — окно 10–300 секунд"
        )
