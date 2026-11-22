"""Contrôles des services avec connexions simulées ; aucune dépendance au réseau."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
from unittest.mock import patch
from urllib.error import URLError
import unittest


SRC = Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(SRC))
try:
    from telegram_data.cli import main
    from telegram_data.diagnostics import check_database, check_ollama
    from telegram_data.settings import Settings
finally:
    sys.path.pop(0)


class ServiceDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings.from_env({"DATABASE_URL": "postgresql://test:secret-canary@db/app"})

    def test_unconfigured_database_is_not_contacted(self):
        with patch("psycopg.connect") as connect:
            self.assertEqual(check_database(Settings.from_env({}), 3), {"status": "NOT_CONFIGURED"})
            connect.assert_not_called()

    def test_database_reports_versions_with_bounded_queries(self):
        with patch("psycopg.connect") as connect:
            connection = connect.return_value.__enter__.return_value
            connection.info.server_version = 170012
            connection.execute.return_value.fetchall.return_value = [("postgis", "3.7.0"), ("vector", "0.8.7")]
            result = check_database(self.settings, 2.1)
            self.assertEqual(result["status"], "OK")
            self.assertEqual(result["extensions"]["vector"], "0.8.7")
            self.assertEqual(connect.call_args.kwargs["connect_timeout"], 3)
            self.assertTrue(connect.call_args.kwargs["autocommit"])
            self.assertIn("statement_timeout", connection.execute.call_args_list[0].args[0])

    def test_database_requires_both_extensions(self):
        with patch("psycopg.connect") as connect:
            connection = connect.return_value.__enter__.return_value
            connection.execute.return_value.fetchall.return_value = [("postgis", "3.7.0")]
            self.assertEqual(check_database(self.settings, 3)["status"], "MISSING_EXTENSIONS")

    def test_database_errors_do_not_echo_connection_secrets(self):
        import psycopg
        with patch("psycopg.connect", side_effect=psycopg.OperationalError("secret-canary")):
            result = check_database(self.settings, 3)
            self.assertEqual(result["status"], "UNREACHABLE")
            self.assertNotIn("secret-canary", json.dumps(result))

    def test_ollama_lists_only_configured_models_and_reports_missing_ones(self):
        with patch("telegram_data.diagnostics.build_opener") as factory:
            response = factory.return_value.open.return_value.__enter__.return_value
            response.read.return_value = json.dumps({"models": [{"name": self.settings.extraction_model},
                {"name": self.settings.embedding_model}, {"name": "other-private-model"}]}).encode()
            result = check_ollama(self.settings, 3)
            self.assertEqual(result["status"], "OK")
            self.assertNotIn("other-private-model", json.dumps(result))
            response.read.return_value = b'{"models": []}'
            self.assertEqual(check_ollama(self.settings, 3)["status"], "MODELS_MISSING")
            self.assertTrue(factory.return_value.open.call_args.args[0].endswith("/api/tags"))

    def test_ollama_handles_network_errors_invalid_json_and_oversized_responses(self):
        with patch("telegram_data.diagnostics.build_opener") as factory:
            factory.return_value.open.side_effect = URLError("secret-canary")
            result = check_ollama(self.settings, 3)
            self.assertEqual(result["status"], "UNREACHABLE")
            self.assertNotIn("secret-canary", json.dumps(result))
            factory.return_value.open.side_effect = None
            response = factory.return_value.open.return_value.__enter__.return_value
            for body in (b'bad-json', b'[]', b'{"models": [null]}', b'x' * 1_048_577):
                response.read.return_value = body
                self.assertEqual(check_ollama(self.settings, 3)["status"], "INVALID_RESPONSE")

    def test_cli_checked_services_return_failure_if_a_service_is_not_ready(self):
        for ollama_status, expected_exit in (("OK", 0), ("MODELS_MISSING", 1), ("UNREACHABLE", 1)):
            stdout = StringIO()
            with patch.dict("os.environ", {}, clear=True), redirect_stdout(stdout), \
                    patch("telegram_data.diagnostics.check_services", return_value={
                        "database": {"status": "OK"}, "ollama": {"status": ollama_status}}):
                self.assertEqual(main(["doctor", "--check-services", "--json"]), expected_exit)
            self.assertTrue(json.loads(stdout.getvalue())["services_checked"])

    def test_cli_rejects_invalid_timeouts(self):
        with redirect_stderr(StringIO()):
            for timeout in ("0", "-1", "31", "nan", "inf"):
                with self.assertRaises(SystemExit) as caught:
                    main(["doctor", "--check-services", "--timeout", timeout])
                self.assertEqual(caught.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
