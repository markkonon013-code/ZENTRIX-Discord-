from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

from vk_bot.database import connect_database, resolve_database_settings


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def initialize_postgresql_schema() -> None:
    """Create every application table before importing rows into PostgreSQL."""
    # Importing must not create deployment-owner rows before the source data is
    # copied. Normal application startup will bootstrap configured owners later.
    saved = {key: os.environ.get(key) for key in ("OWNER_IDS", "ZENTRIX_OWNER_IDS")}
    os.environ["OWNER_IDS"] = ""
    os.environ["ZENTRIX_OWNER_IDS"] = ""
    try:
        from vk_bot.antiraid import AntiRaidGuard
        from vk_bot.ceo_admin import CEOAdminStore
        from vk_bot.economy import EconomyManager
        from vk_bot.features import CommunityStore
        from vk_bot.promo_codes import PromoManager
        from vk_bot.recruitment import RecruitmentManager
        from vk_bot.service_chats import ServiceChatRegistry
        from vk_bot.subscriptions import SubscriptionManager
        from vk_bot.system_roles import SystemRoleManager

        # No explicit paths are passed to CommunityStore/EconomyManager so
        # DATABASE_URL selects PostgreSQL. Other stores keep their path argument
        # for compatibility but also select PostgreSQL when DATABASE_URL exists.
        CommunityStore()
        SystemRoleManager(Path("unused-import-schema.sqlite3"))
        SubscriptionManager(Path("unused-import-schema.sqlite3"))
        EconomyManager()
        AntiRaidGuard(Path("unused-import-schema.sqlite3"))
        CEOAdminStore(Path("unused-import-schema.sqlite3"))
        PromoManager(Path("unused-import-schema.sqlite3"))
        RecruitmentManager(Path("unused-import-schema.sqlite3"))
        ServiceChatRegistry(Path("unused-import-schema.sqlite3"))
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _source_fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _same_value(source: Any, target: Any) -> bool:
    if source == target:
        return True
    # SQLite REAL values and PostgreSQL DOUBLE PRECISION values may differ by
    # harmless binary floating-point representation.
    if isinstance(source, (int, float)) and isinstance(target, (int, float)):
        return float(source) == float(target)
    return False


def import_sqlite_database(source_path: str | Path, dry_run: bool = False) -> dict[str, Any]:
    """Copy SQLite rows into an initialized PostgreSQL schema in one transaction.

    Existing primary-key rows are accepted only when every imported column is
    identical. Any ambiguous conflict aborts the complete transaction.
    """
    source_file = Path(source_path).expanduser().resolve()
    if not source_file.is_file():
        raise FileNotFoundError(f"SQLite source database not found: {source_file}")
    settings = resolve_database_settings()
    if settings.backend != "postgresql":
        raise RuntimeError("DATABASE_URL must point to PostgreSQL for this import.")
    fingerprint = _source_fingerprint(source_file)

    initialize_postgresql_schema()
    source = sqlite3.connect(f"file:{source_file.as_posix()}?mode=ro", uri=True)
    source.row_factory = sqlite3.Row
    destination = connect_database(settings)
    summary: dict[str, Any] = {
        "source": source_file.name,
        "sha256": fingerprint,
        "dry_run": dry_run,
        "tables": {},
        "already_imported": False,
    }
    try:
        destination.execute(
            """
            CREATE TABLE IF NOT EXISTS zentrix_sqlite_imports (
                source_sha256 TEXT PRIMARY KEY,
                source_name TEXT NOT NULL,
                imported_at DOUBLE PRECISION NOT NULL,
                row_counts_json TEXT NOT NULL
            )
            """
        )
        previous = destination.execute(
            "SELECT row_counts_json FROM zentrix_sqlite_imports WHERE source_sha256=%s",
            (fingerprint,),
        ).fetchone()
        if previous:
            destination.commit()
            summary["already_imported"] = True
            summary["tables"] = json.loads(previous["row_counts_json"])
            return summary

        names = [
            row["name"]
            for row in source.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' AND name <> 'zentrix_sqlite_imports' ORDER BY name"
            ).fetchall()
        ]
        for table in names:
            columns = [
                row["name"]
                for row in source.execute(f"PRAGMA table_info({_quote(table)})").fetchall()
            ]
            primary_key = [
                row["name"]
                for row in sorted(
                    (item for item in source.execute(f"PRAGMA table_info({_quote(table)})").fetchall() if item["pk"]),
                    key=lambda item: item["pk"],
                )
            ]
            target_columns = destination.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema=current_schema() AND table_name=%s",
                (table,),
            ).fetchall()
            available = {row["column_name"] for row in target_columns}
            missing = set(columns) - available
            if missing:
                raise RuntimeError(
                    f"Target table {table!r} is missing source columns: {sorted(missing)}"
                )

            quoted_table = _quote(table)
            quoted_columns = ", ".join(_quote(column) for column in columns)
            placeholders = ", ".join(["%s"] * len(columns))
            insert_sql = (
                f"INSERT INTO {quoted_table} ({quoted_columns}) "
                f"VALUES ({placeholders}) ON CONFLICT DO NOTHING RETURNING 1"
            )
            source_rows = source.execute(f"SELECT * FROM {quoted_table}")
            inserted = 0
            identical = 0
            total = 0
            while True:
                batch = source_rows.fetchmany(500)
                if not batch:
                    break
                for row in batch:
                    values = tuple(row[column] for column in columns)
                    result = destination.execute(insert_sql, values).fetchone()
                    total += 1
                    if result is not None:
                        inserted += 1
                        continue
                    if not primary_key:
                        raise RuntimeError(
                            f"Table {table!r} has no primary key and a row conflict; "
                            "cannot safely verify whether it was already imported."
                        )
                    where = " AND ".join(f"{_quote(column)} IS NOT DISTINCT FROM %s" for column in primary_key)
                    existing = destination.execute(
                        f"SELECT {quoted_columns} FROM {quoted_table} WHERE {where}",
                        tuple(row[column] for column in primary_key),
                    ).fetchone()
                    if existing is None or any(
                        not _same_value(row[column], existing[column]) for column in columns
                    ):
                        raise RuntimeError(
                            f"Conflicting destination data found in {table!r}; import aborted."
                        )
                    identical += 1

            destination_count = destination.execute(
                f"SELECT COUNT(*) AS total FROM {quoted_table}"
            ).fetchone()["total"]
            if int(destination_count) < total:
                raise RuntimeError(f"Row-count validation failed for table {table!r}.")
            summary["tables"][table] = {
                "source_rows": total,
                "inserted": inserted,
                "already_identical": identical,
                "destination_rows": int(destination_count),
            }

        destination.execute(
            "INSERT INTO zentrix_sqlite_imports(source_sha256,source_name,imported_at,row_counts_json) "
            "VALUES(%s,%s,%s,%s)",
            (fingerprint, source_file.name, time.time(), json.dumps(summary["tables"], ensure_ascii=False)),
        )

        # Explicitly advance PostgreSQL identity sequences after importing
        # preserved SQLite IDs, so newly created records cannot collide.
        identity_columns = destination.execute(
            "SELECT table_name,column_name FROM information_schema.columns "
            "WHERE table_schema=current_schema() AND is_identity='YES'"
        ).fetchall()
        for item in identity_columns:
            table = str(item["table_name"])
            column = str(item["column_name"])
            destination.execute(
                f"SELECT setval(pg_get_serial_sequence(%s,%s), "
                f"COALESCE(MAX({_quote(column)}),1), MAX({_quote(column)}) IS NOT NULL) "
                f"FROM {_quote(table)}",
                (table, column),
            )

        if dry_run:
            destination.rollback()
        else:
            destination.commit()
        return summary
    except Exception:
        destination.rollback()
        raise
    finally:
        source.close()
        destination.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Safely import a ZENTRIX SQLite database into PostgreSQL."
    )
    parser.add_argument(
        "--source",
        default=os.getenv("SQLITE_IMPORT_PATH"),
        help="Path to the existing SQLite database (or SQLITE_IMPORT_PATH).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and simulate the import, then roll back all destination changes.",
    )
    args = parser.parse_args()
    if not args.source:
        parser.error("Provide --source or set SQLITE_IMPORT_PATH.")
    try:
        result = import_sqlite_database(args.source, dry_run=args.dry_run)
    except Exception as exc:
        print(f"Import failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
