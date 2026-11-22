"""Configuration et diagnostic du package applicatif, sans services externes."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


SRC = Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(SRC))
try:
    from telegram_data.cli import main
    from telegram_data.settings import ConfigurationError, Settings
finally:
    sys.path.pop(0)


class SettingsTests(unittest.TestCase):
    def test_defaults_use_pilot_models_and_single_llm_call(self):
        settings = Settings.from_env({}, root=Path("/tmp/project"))
        self.assertIsNone(settings.database_url)
        self.assertIsNone(settings.operator_id)
        self.assertEqual(settings.batch_size, 20)
        self.assertEqual(settings.llm_concurrency, 1)
        self.assertEqual(settings.extraction_model, "qwen2.5:7b")
        self.assertEqual(settings.embedding_model, "qwen3-embedding:4b")
        self.assertEqual(settings.input_dir, Path("/tmp/project/data/input"))

    def test_overrides_include_relative_and_absolute_directories(self):
        settings = Settings.from_env({"OLLAMA_BASE_URL": "http://localhost:11434/", "TELEGRAM_DATA_BATCH_SIZE": "7",
            "TELEGRAM_DATA_INPUT_DIR": "sources", "TELEGRAM_DATA_OUTPUT_DIR": "/tmp/exports",
            "TELEGRAM_DATA_OPERATOR_ID": " operator-test "}, root=Path("/tmp/project"))
        self.assertEqual(settings.ollama_base_url, "http://localhost:11434")
        self.assertEqual(settings.batch_size, 7)
        self.assertEqual(settings.input_dir, Path("/tmp/project/sources"))
        self.assertEqual(settings.output_dir, Path("/tmp/exports"))
        self.assertEqual(settings.operator_id, "operator-test")

    def test_explicit_empty_mapping_does_not_inherit_process_environment(self):
        with patch.dict("os.environ", {"TELEGRAM_DATA_BATCH_SIZE": "incorrect"}):
            self.assertEqual(Settings.from_env({}).batch_size, 20)

    def test_batch_and_concurrency_reject_invalid_values(self):
        for name in ("TELEGRAM_DATA_BATCH_SIZE", "TELEGRAM_DATA_LLM_CONCURRENCY"):
            for value in ("0", "-1", "one", ""):
                with self.subTest(name=name, value=value), self.assertRaises(ConfigurationError):
                    Settings.from_env({name: value})

    def test_model_names_cannot_be_empty_or_contain_whitespace(self):
        for name in ("TELEGRAM_DATA_EXTRACTION_MODEL", "TELEGRAM_DATA_EMBEDDING_MODEL"):
            for value in ("", "two words"):
                with self.assertRaises(ConfigurationError):
                    Settings.from_env({name: value})

    def test_ollama_url_rejects_credentials_query_and_invalid_ports(self):
        for url in ("ftp://host", "http://", "http://user:secret@host", "http://host/?token=secret",
                    "http://host:70000", "http://bad host", "http://host/#secret"):
            with self.subTest(url=url), self.assertRaises(ConfigurationError):
                Settings.from_env({"OLLAMA_BASE_URL": url})

    def test_database_errors_and_representations_do_not_expose_secrets(self):
        settings = Settings.from_env({"DATABASE_URL": "postgresql://user:secret-canary@localhost/app"})
        self.assertNotIn("secret-canary", repr(settings))
        for value in ("postgresql://user:secret-canary@host:bad/app", "postgresql://host", "https://host/app"):
            with self.assertRaises(ConfigurationError) as caught:
                Settings.from_env({"DATABASE_URL": value})
            self.assertNotIn("secret-canary", str(caught.exception))

    def test_loading_configuration_does_not_create_data_directories(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Settings.from_env({}, root=root)
            self.assertEqual(list(root.iterdir()), [])
            with self.assertRaises(ConfigurationError):
                Settings.from_env({"TELEGRAM_DATA_INPUT_DIR": " "}, root=root)


class DoctorTests(unittest.TestCase):
    def test_local_diagnostic_has_no_network_or_source_file_reads(self):
        stdout = StringIO()
        with patch.dict("os.environ", {}, clear=True), redirect_stdout(stdout), \
                patch("socket.create_connection") as network, patch.object(Path, "read_text") as read_text, \
                patch.object(Path, "read_bytes") as read_bytes:
            self.assertEqual(main(["doctor", "--json"]), 0)
            network.assert_not_called()
            read_text.assert_not_called()
            read_bytes.assert_not_called()
        report = json.loads(stdout.getvalue())
        self.assertTrue(report["configuration_valid"])
        self.assertFalse(report["services_checked"])
        self.assertEqual(report["database_status"], "NOT_CHECKED")

    def test_invalid_configuration_returns_error_without_echoing_the_value(self):
        stdout, stderr = StringIO(), StringIO()
        with patch.dict("os.environ", {"DATABASE_URL": "postgresql://user:secret-canary@host:bad/app"}, clear=True), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(main(["doctor", "--json"]), 2)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("DATABASE_URL", stderr.getvalue())
        self.assertNotIn("secret-canary", stderr.getvalue())

    def test_valid_connection_and_operator_are_only_reported_as_configured(self):
        stdout = StringIO()
        with patch.dict("os.environ", {"DATABASE_URL": "postgresql://user:secret-canary@localhost/app",
                                       "TELEGRAM_DATA_OPERATOR_ID": "operator-canary"}, clear=True), redirect_stdout(stdout):
            self.assertEqual(main(["doctor", "--json"]), 0)
        report = json.loads(stdout.getvalue())
        self.assertTrue(report["database_configured"])
        self.assertTrue(report["operator_configured"])
        self.assertNotIn("secret-canary", stdout.getvalue())
        self.assertNotIn("operator-canary", stdout.getvalue())

    def test_help_version_and_unknown_commands_do_not_load_configuration(self):
        with patch("telegram_data.cli.Settings.from_env", side_effect=AssertionError("unexpected")), \
                redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            for args, code in ((["--help"], 0), (["--version"], 0), (["unknown"], 2)):
                with self.assertRaises(SystemExit) as caught:
                    main(args)
                self.assertEqual(caught.exception.code, code)


if __name__ == "__main__":
    unittest.main()
