import os
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from vk_bot.database import connect_database, resolve_database_settings
from scripts.import_sqlite_to_postgres import import_sqlite_database


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'PostgreSQL CI service is not configured')
class SQLitePostgreSQLImportTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {'DATABASE_URL': os.environ['TEST_DATABASE_URL'], 'OWNER_IDS': '', 'ZENTRIX_OWNER_IDS': ''})
        self.environment.start()
        self.temp = tempfile.TemporaryDirectory()
        self.source = Path(self.temp.name) / f'source-{uuid.uuid4().hex}.sqlite3'
        with sqlite3.connect(self.source) as db:
            db.execute('CREATE TABLE import_fixture (id INTEGER PRIMARY KEY, value TEXT NOT NULL)')
            db.execute('INSERT INTO import_fixture(id,value) VALUES(1,\'verified row\')')
        self.destination = connect_database(resolve_database_settings())
        self.destination.execute('CREATE TABLE IF NOT EXISTS import_fixture (id BIGINT PRIMARY KEY, value TEXT NOT NULL)')
        self.destination.execute('DELETE FROM import_fixture')
        self.destination.commit()

    def tearDown(self):
        self.destination.execute('DELETE FROM zentrix_sqlite_imports WHERE source_name=%s', (self.source.name,))
        self.destination.execute('DROP TABLE IF EXISTS import_fixture')
        self.destination.commit()
        self.destination.close()
        self.temp.cleanup()
        self.environment.stop()

    def test_import_is_dry_run_safe_and_repeatable(self):
        preview = import_sqlite_database(self.source, dry_run=True)
        self.assertEqual(preview['tables']['import_fixture']['source_rows'], 1)
        row = self.destination.execute('SELECT COUNT(*) AS total FROM import_fixture').fetchone()
        self.assertEqual(row['total'], 0)

        imported = import_sqlite_database(self.source)
        self.assertEqual(imported['tables']['import_fixture']['inserted'], 1)
        repeated = import_sqlite_database(self.source)
        self.assertTrue(repeated['already_imported'])
        row = self.destination.execute('SELECT value FROM import_fixture WHERE id=1').fetchone()
        self.assertEqual(row['value'], 'verified row')


if __name__ == '__main__':
    unittest.main()