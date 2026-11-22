"""Précontrôle worker et healthcheck Jupyter sans traitement ni fuite de jeton."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import URLError

SRC = Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(SRC))
try:
    from telegram_data.cli import main
    from telegram_data import notebook_health, worker
    from telegram_data.migrations import MigrationError
    from telegram_data.settings import Settings
finally:
    sys.path.pop(0)


class WorkerCheckTests(unittest.TestCase):
    def test_ready_requires_healthy_services_and_current_migrations_without_applying(self):
        settings = Settings.from_env({})
        with patch.object(worker, "check_services", return_value={"database": {"status": "OK"}, "ollama": {"status": "OK"}}), \
                patch.object(worker, "run_migrations", return_value={"status": "UP_TO_DATE"}) as migrations:
            report = worker.worker_check(settings, 3)
            self.assertEqual(report["status"], "READY")
            self.assertFalse(report["processing_enabled"])
            self.assertEqual(report["mode"], "PREFLIGHT_ONLY")
            migrations.assert_called_once_with(settings, apply=False, timeout=3)

    def test_unavailable_services_pending_or_inconsistent_migrations_block_readiness(self):
        for db_status, model_status, migration_status in (("UNREACHABLE", "OK", "UP_TO_DATE"),
                ("OK", "MODELS_MISSING", "UP_TO_DATE"), ("OK", "OK", "PENDING")):
            with patch.object(worker, "check_services", return_value={"database": {"status": db_status}, "ollama": {"status": model_status}}), \
                    patch.object(worker, "run_migrations", return_value={"status": migration_status}):
                self.assertEqual(worker.worker_check(Settings.from_env({}), 3)["status"], "NOT_READY")
        with patch.object(worker, "check_services", return_value={"database": {"status": "OK"}}), \
                patch.object(worker, "run_migrations", side_effect=MigrationError("Historique incompatible.")):
            report = worker.worker_check(Settings.from_env({}), 3)
            self.assertEqual(report["status"], "NOT_READY")
            self.assertEqual(report["migrations"]["status"], "FAILED")

    def test_cli_exit_codes_and_report_never_enable_processing(self):
        for status, expected in (("READY", 0), ("NOT_READY", 1)):
            stdout = StringIO()
            with patch.dict("os.environ", {}, clear=True), redirect_stdout(stdout), \
                    patch.object(worker, "worker_check", return_value={"status": status, "processing_enabled": False}):
                self.assertEqual(main(["worker-check", "--json"]), expected)
            self.assertFalse(json.loads(stdout.getvalue())["processing_enabled"])
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as caught:
            main(["worker-check", "--timeout", "31"])
        self.assertEqual(caught.exception.code, 2)


class NotebookHealthTests(unittest.TestCase):
    def test_missing_invalid_or_empty_runtime_metadata_cannot_disable_authentication(self):
        with patch.dict("os.environ", {}, clear=True), patch.object(notebook_health, "build_opener") as opener:
            self.assertEqual(notebook_health.main(), 1)
            opener.assert_not_called()
        with tempfile.TemporaryDirectory() as directory, patch.dict("os.environ", {"JUPYTER_RUNTIME_DIR": directory}), \
                patch.object(notebook_health, "build_opener") as opener:
            path = Path(directory) / "jpserver-1.json"
            for metadata in ("invalid", "[]", "null", '{}', '{"token":""}'):
                path.write_text(metadata, encoding="utf-8")
                self.assertEqual(notebook_health.main(), 1)
            opener.assert_not_called()

    def test_authenticated_healthcheck_keeps_the_token_out_of_output(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict("os.environ", {"JUPYTER_RUNTIME_DIR": directory}), \
                patch.object(notebook_health, "build_opener") as factory, \
                redirect_stdout(StringIO()) as stdout, redirect_stderr(StringIO()) as stderr:
            (Path(directory) / "jpserver-1.json").write_text(json.dumps({"token": "secret-canary"}), encoding="utf-8")
            factory.return_value.open.return_value.__enter__.return_value.status = 200
            self.assertEqual(notebook_health.main(), 0)
            request = factory.return_value.open.call_args.args[0]
            self.assertEqual(request.get_header("Authorization"), "token secret-canary")
            self.assertEqual(request.full_url, "http://127.0.0.1:8888/api/status")
            self.assertEqual(stdout.getvalue() + stderr.getvalue(), "")

    def test_unreachable_or_failing_server_is_unhealthy_without_echoing_errors(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict("os.environ", {"JUPYTER_RUNTIME_DIR": directory}), \
                patch.object(notebook_health, "build_opener") as factory, \
                redirect_stdout(StringIO()) as stdout, redirect_stderr(StringIO()) as stderr:
            (Path(directory) / "jpserver-1.json").write_text(json.dumps({"token": "secret-canary"}), encoding="utf-8")
            factory.return_value.open.side_effect = URLError("secret-canary")
            self.assertEqual(notebook_health.main(), 1)
            factory.return_value.open.side_effect = None
            factory.return_value.open.return_value.__enter__.return_value.status = 503
            self.assertEqual(notebook_health.main(), 1)
            self.assertEqual(stdout.getvalue() + stderr.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
