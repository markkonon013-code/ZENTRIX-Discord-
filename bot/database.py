import os
import re
import sqlite3
from pathlib import Path

class Database:
    def __init__(self):
        self.url = os.getenv("DATABASE_URL", "").strip()
        self.is_postgres = bool(self.url)
        if self.is_postgres:
            import psycopg
            from psycopg.rows import dict_row
            self.raw = psycopg.connect(self.url, row_factory=dict_row, connect_timeout=10)
        else:
            path = Path(os.getenv("DATABASE_PATH", "./data/zentrix.sqlite3"))
            path.parent.mkdir(parents=True, exist_ok=True)
            self.raw = sqlite3.connect(path)
            self.raw.row_factory = sqlite3.Row

    def _sql(self, sql):
        for table in ("applications", "test_attempts", "audit_events"):
            sql = re.sub(r"\\b" + table + r"\\b", "zentrix_" + table, sql)
        if self.is_postgres:
            sql = sql.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")
            sql = re.sub(r"\\bINTEGER\\b", "BIGINT", sql)
            sql = sql.replace("?", "%s")
        return sql

    def execute(self, sql, params=()):
        return self.raw.execute(self._sql(sql), params)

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
