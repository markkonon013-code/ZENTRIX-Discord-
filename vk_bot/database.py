from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


@dataclass(frozen=True)
class DatabaseSettings:
    """Resolved database configuration; credentials are never included in repr."""

    backend: str
    url: str | None = None
    sqlite_path: Path | None = None

    def __repr__(self) -> str:
        target = str(self.sqlite_path) if self.backend == "sqlite" else "<configured>"
        return f"DatabaseSettings(backend={self.backend!r}, target={target!r})"


def resolve_database_settings(
    environ: dict[str, str] | None = None,
) -> DatabaseSettings:
    """Select PostgreSQL when DATABASE_URL is set; never silently fall back."""
    env = os.environ if environ is None else environ
    database_url = env.get("DATABASE_URL", "").strip()
    if database_url:
        parsed = urlsplit(database_url)
        if parsed.scheme not in {"postgres", "postgresql"}:
            raise ValueError("DATABASE_URL must use postgres:// or postgresql://.")
        if not parsed.hostname or not parsed.path.strip("/"):
            raise ValueError("DATABASE_URL must include a host and database name.")
        normalized = urlunsplit(
            ("postgresql", parsed.netloc, parsed.path, parsed.query, parsed.fragment)
        )
        return DatabaseSettings(backend="postgresql", url=normalized)

    path = env.get("DATABASE_PATH", "data/zentrix.sqlite3").strip()
    if not path:
        raise ValueError("DATABASE_PATH cannot be empty.")
    return DatabaseSettings(backend="sqlite", sqlite_path=Path(path))


def connect_database(settings: DatabaseSettings) -> Any:
    """Open a connection for the selected backend.

    PostgreSQL connection errors intentionally propagate. A configured
    PostgreSQL database must never fall back to a local SQLite file.
    """
    if settings.backend == "sqlite":
        if settings.sqlite_path is None:
            raise ValueError("SQLite path is missing.")
        settings.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(settings.sqlite_path, timeout=15)
        connection.row_factory = sqlite3.Row
        return connection

    if settings.backend == "postgresql":
        if not settings.url:
            raise ValueError("PostgreSQL URL is missing.")
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError(
                "PostgreSQL support requires psycopg. Install project requirements."
            ) from exc
        return psycopg.connect(settings.url, row_factory=dict_row)

    raise ValueError(f"Unsupported database backend: {settings.backend!r}")


def database_backend_name(environ: dict[str, str] | None = None) -> str:
    """Return a safe backend label suitable for health/status output."""
    return resolve_database_settings(environ).backend
