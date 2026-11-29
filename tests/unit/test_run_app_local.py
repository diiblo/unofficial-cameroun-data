"""Contrôle du chemin réseau local sans exposer le mot de passe PostgreSQL."""

import importlib.util
from pathlib import Path
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "run_app_local.py"
SPEC = importlib.util.spec_from_file_location("run_app_local", SCRIPT)
LOCAL_APP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(LOCAL_APP)


class LocalAppTests(unittest.TestCase):
    def test_database_url_keeps_credentials_and_options_while_replacing_only_db_host(self):
        original = "postgresql://telegram:p%40ss@db:5432/telegram_data?sslmode=disable"
        result = LOCAL_APP.database_url_for_container(original, "172.19.0.2")
        self.assertEqual(result, "postgresql://telegram:p%40ss@172.19.0.2:5432/telegram_data?sslmode=disable")

    def test_database_url_rejects_unrelated_host_and_invalid_address_without_echoing_secret(self):
        for original, address in (("postgresql://user:secret@elsewhere/data", "172.19.0.2"),
                                  ("postgresql://user:secret@db/data", "not-an-ip"),
                                  ("postgresql://user:secret@[broken/data", "172.19.0.2")):
            with self.subTest(original=original), self.assertRaises(LOCAL_APP.LocalAppError) as error:
                LOCAL_APP.database_url_for_container(original, address)
            self.assertNotIn("secret", str(error.exception))
