"""Tests unitaires hors ligne de l’audit de sécurité/portabilité et de la CLI ops (Gate 11)."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(SRC))
try:
    from telegram_data.cli import main
    from telegram_data.operations import (
        BACKUP_CONTRACT_VERSION,
        BACKUP_TABLES_ORDER,
        SECURITY_AUDIT_VERSION,
        run_security_and_portability_audit,
    )
    from telegram_data.settings import Settings
finally:
    sys.path.pop(0)


class OperationsUnitTests(unittest.TestCase):
    def test_security_and_portability_audit_validates_container_and_ollama_scope(self):
        settings_ok = Settings.from_env({})
        audit = run_security_and_portability_audit(settings_ok)
        self.assertEqual(audit["audit_version"], SECURITY_AUDIT_VERSION)
        self.assertEqual(audit["status"], "OK")
        self.assertEqual(audit["migrations_count"], 7)
        self.assertEqual(len(BACKUP_TABLES_ORDER), 25)
        self.assertTrue(audit["checks"]["ollama_url_not_public_internet"])

        settings_public_ollama = Settings(ollama_base_url="http://198.51.100.10:11434")
        bad_audit = run_security_and_portability_audit(settings_public_ollama)
        self.assertEqual(bad_audit["status"], "SECURITY_CHECK_FAILED")
        self.assertFalse(bad_audit["checks"]["ollama_url_not_public_internet"])

    def test_cli_ops_commands_and_argument_validation(self):
        stdout = StringIO()
        with patch.dict("os.environ", {}, clear=True), redirect_stdout(stdout):
            self.assertEqual(main(["ops", "security-check", "--json"]), 0)
        parsed = json.loads(stdout.getvalue())
        self.assertEqual(parsed["status"], "OK")

        stdout = StringIO()
        fake_backup = {"status": "OK", "contract_version": BACKUP_CONTRACT_VERSION}
        with patch.dict("os.environ", {"DATABASE_URL": "postgresql://test@db/app"}, clear=True), \
                patch("telegram_data.operations.BackupRepository.create_backup", return_value=fake_backup), \
                redirect_stdout(stdout):
            self.assertEqual(main(["ops", "backup", "--file", "/tmp/b.json", "--json"]), 0)
        self.assertEqual(json.loads(stdout.getvalue())["contract_version"], BACKUP_CONTRACT_VERSION)

        with redirect_stderr(StringIO()):
            with self.assertRaises(SystemExit) as caught:
                main(["ops", "backup"])
            self.assertEqual(caught.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
