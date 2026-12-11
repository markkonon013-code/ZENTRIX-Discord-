import os
import unittest

from vk_bot.database import connect_database, resolve_database_settings


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "PostgreSQL CI service is not configured")
class PostgreSQLConnectionSmokeTests(unittest.TestCase):
    def test_postgresql_connection_executes_query(self):
        settings = resolve_database_settings({"DATABASE_URL": os.environ["TEST_DATABASE_URL"]})
        self.assertEqual(settings.backend, "postgresql")
        with connect_database(settings) as connection:
            row = connection.execute("SELECT 1 AS ready").fetchone()
            self.assertEqual(row["ready"], 1)


if __name__ == "__main__":
    unittest.main()
