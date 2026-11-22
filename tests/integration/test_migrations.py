"""Migrations réelles dans des bases temporaires, jamais dans la base applicative."""

from dataclasses import replace
import os
import unittest
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from telegram_data import migrations as db
from telegram_data.settings import Settings


class MigrationIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.admin_dsn = os.environ.get("DATABASE_URL")
        if not self.admin_dsn:
            self.fail("DATABASE_URL nécessaire ; utiliser le service Compose integration-tests.")
        self.database = "telegram_data_migrations_" + uuid4().hex
        with psycopg.connect(self.admin_dsn, autocommit=True, connect_timeout=5) as connection:
            connection.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(self.database)))
        self.addCleanup(self.drop_database)
        self.settings = replace(Settings.from_env({}), database_url=make_conninfo(self.admin_dsn, dbname=self.database))
        self.catalog = db.load_migrations()

    def next_migration(self, content):
        return db.Migration(f"{len(self.catalog) + 1:04d}_next.sql", content)

    def drop_database(self):
        with psycopg.connect(self.admin_dsn, autocommit=True, connect_timeout=5) as connection:
            connection.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(self.database)))

    def query(self, statement, parameters=None):
        with psycopg.connect(self.settings.database_url, autocommit=True) as connection:
            cursor = connection.execute(statement, parameters)
            return cursor.fetchall() if cursor.description else []

    def test_status_is_read_only_and_apply_can_be_repeated_without_data_loss(self):
        self.assertEqual(db.run_migrations(self.settings)["status"], "PENDING")
        self.assertEqual(self.query("SELECT to_regnamespace('pipeline')"), [(None,)])
        result = db.run_migrations(self.settings, apply=True)
        self.assertEqual(result["status"], "APPLIED")
        self.assertEqual(result["applied"], [migration.name for migration in self.catalog])
        self.assertEqual(result["pending"], [])
        self.assertEqual(self.query("SELECT extname FROM pg_extension WHERE extname IN ('postgis','vector') ORDER BY extname"),
                         [("postgis",), ("vector",)])
        self.assertEqual(len(self.query("SELECT nspname FROM pg_namespace WHERE nspname IN "
                                       "('raw','pipeline','staging','core','audit','analytics')")), 6)
        history = self.query("SELECT * FROM pipeline.schema_migrations")
        self.query("CREATE TABLE raw.preserved (id integer PRIMARY KEY)")
        self.query("INSERT INTO raw.preserved VALUES (42)")
        self.assertEqual(db.run_migrations(self.settings, apply=True)["status"], "UP_TO_DATE")
        self.assertEqual(db.run_migrations(self.settings)["status"], "UP_TO_DATE")
        self.assertEqual(self.query("SELECT * FROM pipeline.schema_migrations"), history)
        self.assertEqual(self.query("SELECT id FROM raw.preserved"), [(42,)])

    def test_changed_checksum_or_renamed_migration_is_refused(self):
        db.run_migrations(self.settings, apply=True)
        original = self.catalog[0]
        for migration in (db.Migration(original.name, original.content + b"\n-- changed"),
                          db.Migration("0001_renamed.sql", original.content)):
            for apply in (False, True):
                with self.assertRaises(db.MigrationError):
                    db.run_migrations(self.settings, apply=apply, migrations=(migration,) + self.catalog[1:])
        self.assertEqual(self.query("SELECT checksum FROM pipeline.schema_migrations ORDER BY version"),
                         [(migration.checksum,) for migration in self.catalog])

    def test_unknown_history_and_gaps_are_refused(self):
        db.run_migrations(self.settings, apply=True)
        second = self.next_migration(b"SELECT 1;")
        self.query("INSERT INTO pipeline.schema_migrations (version,name,checksum,application_version) "
                   "VALUES (%s,%s,%s,%s)", (second.version, second.name, second.checksum, "test"))
        with self.assertRaises(db.MigrationError):
            db.run_migrations(self.settings, apply=True)
        # Altération volontaire uniquement dans cette base jetable.
        self.query("DELETE FROM pipeline.schema_migrations WHERE version=1")
        with self.assertRaises(db.MigrationError):
            db.run_migrations(self.settings, apply=True, migrations=self.catalog + (second,))

    def test_failing_initial_batch_rolls_back_ddl_history_and_extensions(self):
        failing = self.next_migration(b"CREATE TABLE raw.should_rollback (id integer); SELECT 'secret-canary'::integer;")
        with self.assertRaises(db.MigrationError) as caught:
            db.run_migrations(self.settings, apply=True, migrations=self.catalog + (failing,))
        self.assertNotIn("secret-canary", str(caught.exception))
        self.assertIn("22P02", str(caught.exception))
        self.assertEqual(self.query("SELECT to_regnamespace('raw'), to_regnamespace('pipeline')"), [(None, None)])
        self.assertEqual(self.query("SELECT extname FROM pg_extension WHERE extname IN ('postgis','vector')"), [])
        self.assertEqual(db.run_migrations(self.settings, apply=True)["status"], "APPLIED")

    def test_later_failure_preserves_applied_history_and_can_be_retried(self):
        db.run_migrations(self.settings, apply=True)
        history = self.query("SELECT * FROM pipeline.schema_migrations")
        failing = self.next_migration(b"CREATE TABLE raw.retry_probe (id integer); SELECT 1/0;")
        with self.assertRaises(db.MigrationError):
            db.run_migrations(self.settings, apply=True, migrations=self.catalog + (failing,))
        self.assertEqual(self.query("SELECT * FROM pipeline.schema_migrations"), history)
        self.assertEqual(self.query("SELECT to_regclass('raw.retry_probe')"), [(None,)])
        corrected = self.next_migration(b"CREATE TABLE raw.retry_probe (id integer);")
        result = db.run_migrations(self.settings, apply=True, migrations=self.catalog + (corrected,))
        self.assertEqual(result["applied"], [corrected.name])

    def test_transaction_lock_refuses_another_runner_and_is_released(self):
        with psycopg.connect(self.settings.database_url) as owner:
            owner.execute("SELECT pg_advisory_xact_lock(%s)", (db.MIGRATION_LOCK,))
            with self.assertRaises(db.MigrationError) as caught:
                db.run_migrations(self.settings, apply=True)
            self.assertIn("verrou", str(caught.exception))
            self.assertEqual(self.query("SELECT to_regnamespace('pipeline')"), [(None,)])
        self.assertEqual(db.run_migrations(self.settings, apply=True)["status"], "APPLIED")


if __name__ == "__main__":
    unittest.main()
