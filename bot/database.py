import os
import sqlite3
from pathlib import Path


class Database:
    """Small DB adapter: local SQLite or isolated PostgreSQL schema."""

    def __init__(self):
        self.url = os.getenv("DATABASE_URL", "").strip()
        self.is_postgres = bool(self.url)
        if self.is_postgres:
            import psycopg
            from psycopg.rows import dict_row
            self.raw = psycopg.connect(
                self.url, row_factory=dict_row, connect_timeout=10,
                application_name="zentrix-discord",
            )
            self.raw.execute("CREATE SCHEMA IF NOT EXISTS zentrix")
            self.raw.execute("SET search_path TO zentrix")
        else:
            path = Path(os.getenv("DATABASE_PATH", "./data/zentrix.sqlite3"))
            path.parent.mkdir(parents=True, exist_ok=True)
            self.raw = sqlite3.connect(path)
            self.raw.row_factory = sqlite3.Row

    def execute(self, sql, params=()):
        if self.is_postgres:
            sql = sql.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")
            sql = sql.replace("INTEGER", "BIGINT").replace("?", "%s")
        return self.raw.execute(sql, params)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self.raw.commit()
            else:
                self.raw.rollback()
        finally:
            self.raw.close()


def connect():
    return Database()
