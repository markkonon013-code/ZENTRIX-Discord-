import tempfile
import unittest
from pathlib import Path

from vk_bot.database import (
    connect_database,
    database_backend_name,
    resolve_database_settings,
)


class DatabaseConfigurationTests(unittest.TestCase):
    def test_defaults_to_sqlite_for_local_development(self):
        settings = resolve_database_settings({})
        self.assertEqual(settings.backend, "sqlite")
        self.assertEqual(settings.sqlite_path, Path("data/zentrix.sqlite3"))

    def test_postgres_url_is_normalized(self):
        settings = resolve_database_settings({
            "DATABASE_URL": "postgres://user:secret@db.example.test:5432/zentrix"
        })
        self.assertEqual(settings.backend, "postgresql")
        self.assertTrue(settings.url.startswith("postgresql://"))
        self.assertNotIn("secret", repr(settings))

    def test_invalid_database_url_fails_instead_of_falling_back(self):
        with self.assertRaises(ValueError):
            resolve_database_settings({
                "DATABASE_URL": "mysql://db.example.test/zentrix",
                "DATABASE_PATH": "fallback.sqlite3",
            })

    def test_postgres_url_requires_host_and_database(self):
        with self.assertRaises(ValueError):
            resolve_database_settings({"DATABASE_URL": "postgresql://localhost"})

    def test_sqlite_connection_uses_row_mapping(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = resolve_database_settings({
                "DATABASE_PATH": str(Path(directory) / "test.sqlite3")
            })
            with connect_database(settings) as db:
                row = db.execute("SELECT 42 AS answer").fetchone()
                self.assertEqual(row["answer"], 42)

    def test_backend_name_is_safe(self):
        self.assertEqual(
            database_backend_name({"DATABASE_URL": "postgresql://u:p@host/db"}),
            "postgresql",
        )


if __name__ == "__main__":
    unittest.main()
