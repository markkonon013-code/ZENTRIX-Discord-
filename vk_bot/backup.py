from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class BackupManager:
    """Create explicit, separately restorable local SQLite backups."""

    def __init__(self, store: Any, backup_dir: str | Path = "backups") -> None:
        self.store = store
        self.settings = store.database_settings
        self.backup_dir = Path(backup_dir)

    def create_snapshot(self) -> dict[str, Any]:
        if self.settings.backend != "sqlite" or self.settings.sqlite_path is None:
            raise RuntimeError(
                "Автоматическое резервное копирование SQLite доступно только для локальной базы. "
                "Для PostgreSQL используйте штатные backup-инструменты провайдера."
            )
        source = self.settings.sqlite_path
        if not source.exists():
            raise RuntimeError("Рабочая база SQLite не найдена.")
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        destination = self.backup_dir / f"zentrix-{stamp}-{time.time_ns()}.sqlite3"
        source_db = None
        target_db = None
        try:
            source_db = sqlite3.connect(source)
            target_db = sqlite3.connect(destination)
            source_db.backup(target_db)
        except (OSError, sqlite3.DatabaseError) as exc:
            raise RuntimeError("Не удалось создать резервную копию SQLite.") from exc
        finally:
            if target_db is not None:
                target_db.close()
            if source_db is not None:
                source_db.close()
        return {
            "path": str(destination),
            "size_bytes": destination.stat().st_size,
            "created_at": time.time(),
        }

    def verify_snapshot(self, path: str | Path) -> dict[str, Any]:
        candidate = Path(path)
        if not candidate.exists() or not candidate.is_file():
            raise ValueError("Файл резервной копии не найден.")
        connection = sqlite3.connect(candidate)
        try:
            try:
                integrity = connection.execute("PRAGMA integrity_check").fetchone()
                tables = connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            except sqlite3.DatabaseError as exc:
                raise RuntimeError("Резервная копия повреждена или не является базой SQLite.") from exc
        finally:
            connection.close()
        ok = bool(integrity and str(integrity[0]).casefold() == "ok")
        if not ok:
            raise RuntimeError("Проверка целостности резервной копии не пройдена.")
        table_names = {str(row[0]) for row in tables}
        required_tables = {"chat_settings", "users", "game_accounts"}
        if not required_tables.issubset(table_names):
            raise RuntimeError("В резервной копии отсутствует обязательная схема ZENTRIX.")
        return {"path": str(candidate), "integrity": "ok", "tables": len(table_names)}

    def list_snapshots(self, limit: int = 20) -> list[dict[str, Any]]:
        if not self.backup_dir.exists():
            return []
        rows = [
            {"path": str(path), "size_bytes": path.stat().st_size, "created_at": path.stat().st_mtime}
            for path in sorted(self.backup_dir.glob("zentrix-*.sqlite3"), key=lambda item: item.stat().st_mtime, reverse=True)
        ]
        return rows[: max(1, min(limit, 100))]
