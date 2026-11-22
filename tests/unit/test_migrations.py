"""Validation du catalogue, des empreintes et de la CLI sans serveur SQL."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
from pathlib import Path
import json
import sys
import unittest
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(SRC))
try:
    from telegram_data.cli import main
    from telegram_data import migrations as db
    from telegram_data.settings import Settings
finally:
    sys.path.pop(0)


class MigrationTests(unittest.TestCase):
    def test_packaged_catalog_is_contiguous_and_contains_sql_resources(self):
        migrations = db.load_migrations()
        self.assertEqual(migrations[0].name, "0001_socle.sql")
        self.assertIn(b"CREATE SCHEMA IF NOT EXISTS raw", migrations[0].content)
        self.assertEqual(migrations[0].checksum, sha256(migrations[0].content).hexdigest())

    def test_invalid_names_empty_sql_and_encoding_are_rejected(self):
        for name, content in (("001_socle.sql", b"SELECT 1"), ("0000_socle.sql", b"SELECT 1"),
                              ("0001_Socle.sql", b"SELECT 1"), ("../0001_socle.sql", b"SELECT 1"),
                              ("0001_socle.sql", b" \n"), ("0001_socle.sql", b"\xff")):
            with self.subTest(name=name), self.assertRaises(db.MigrationError):
                db.Migration(name, content)

    def test_catalog_rejects_gaps_duplicates_and_reordering(self):
        first = db.Migration("0001_first.sql", b"SELECT 1")
        second = db.Migration("0002_second.sql", b"SELECT 2")
        for catalog in ((), (second,), (first, first), (second, first)):
            with self.assertRaises(db.MigrationError):
                db.validate_catalog(catalog)
        db.validate_catalog((first, second))

    def test_history_must_be_an_unchanged_prefix(self):
        first, second = (db.Migration("0001_first.sql", b"SELECT 1"), db.Migration("0002_second.sql", b"SELECT 2"))
        catalog = (first, second)
        row = (1, first.name, first.checksum)
        db.validate_history(catalog, [])
        db.validate_history(catalog, [row])
        db.validate_history(catalog, [row, (2, second.name, second.checksum)])
        for history in ([(2, second.name, second.checksum)], [(1, "0001_renamed.sql", first.checksum)],
                        [(1, first.name, "0" * 64)], [row, row, row]):
            with self.assertRaises(db.MigrationError):
                db.validate_history(catalog, history)

    def test_checksum_uses_original_bytes_including_line_endings(self):
        unix = db.Migration("0001_first.sql", b"SELECT 1;\n")
        windows = db.Migration("0001_first.sql", b"SELECT 1;\r\n")
        self.assertNotEqual(unix.checksum, windows.checksum)

    def test_missing_database_and_bad_catalog_never_connect(self):
        with patch("psycopg.connect") as connect:
            with self.assertRaises(db.MigrationError):
                db.run_migrations(Settings.from_env({}))
            with self.assertRaises(db.MigrationError):
                db.run_migrations(Settings(database_url="postgresql://test@db/app"), migrations=())
            connect.assert_not_called()

    def test_cli_status_apply_errors_and_invalid_configuration(self):
        for action in ("status", "apply"):
            stdout = StringIO()
            with patch.dict("os.environ", {"DATABASE_URL": "postgresql://test:secret-canary@db/app"}, clear=True), \
                    patch.object(db, "run_migrations", return_value={"status": "UP_TO_DATE"}) as run, \
                    redirect_stdout(stdout):
                self.assertEqual(main(["migrate", action, "--json"]), 0)
                self.assertEqual(run.call_args.kwargs["apply"], action == "apply")
            self.assertNotIn("secret-canary", stdout.getvalue())
        stdout = StringIO()
        with patch.dict("os.environ", {"DATABASE_URL": "postgresql://test@db/app"}, clear=True), \
                patch.object(db, "run_migrations", side_effect=db.MigrationError("Historique incompatible.")), \
                redirect_stdout(stdout):
            self.assertEqual(main(["migrate", "apply", "--json"]), 1)
        self.assertEqual(json.loads(stdout.getvalue())["status"], "FAILED")
        with patch.dict("os.environ", {}, clear=True), redirect_stderr(StringIO()):
            self.assertEqual(main(["migrate", "status"]), 2)
        with redirect_stderr(StringIO()):
            for timeout in ("0", "31", "nan"):
                with self.assertRaises(SystemExit) as caught:
                    main(["migrate", "apply", "--timeout", timeout])
                self.assertEqual(caught.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
