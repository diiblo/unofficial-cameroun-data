"""Erreurs de protocole et intégrité des essais techniques, sans appels réseau."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.error import URLError

SRC = Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(SRC))
try:
    from telegram_data.cli import main
    from telegram_data import model_smoke as smoke
    from telegram_data.settings import Settings
finally:
    sys.path.pop(0)


class ModelSmokeTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings.from_env({"DATABASE_URL": "postgresql://test:secret-canary@db/app"})

    def test_http_errors_and_invalid_responses_are_sanitized(self):
        with patch.object(smoke, "build_opener") as factory:
            factory.return_value.open.side_effect = URLError("secret-canary")
            with self.assertRaises(smoke.SmokeError) as caught:
                smoke.request_json(self.settings, "/api/embed", 3)
            self.assertNotIn("secret-canary", str(caught.exception))
            factory.return_value.open.side_effect = None
            response = factory.return_value.open.return_value.__enter__.return_value
            for body in (b'[]', b'broken', b'x' * 4_194_305):
                response.read.return_value = body
                with self.subTest(body_size=len(body)), self.assertRaises(smoke.SmokeError):
                    smoke.request_json(self.settings, "/api/embed", 3)

    def test_metadata_excludes_unrelated_models_and_local_paths(self):
        models = [{"name": name, "digest": "a" * 64,
                   "details": {"family": "qwen", "parent_model": "secret-canary"}}
                  for name in (self.settings.extraction_model, self.settings.embedding_model)]
        models.append({"name": "unrelated", "digest": "secret-canary"})
        with patch.object(smoke, "request_json", return_value={"models": models}):
            result = smoke.model_metadata(self.settings, 3)
        self.assertEqual(len(result), 2)
        self.assertNotIn("secret-canary", json.dumps(result))
        for bad in ({}, {"models": []}, {"models": [{"name": self.settings.extraction_model, "digest": "bad"}]}):
            with patch.object(smoke, "request_json", return_value=bad), self.assertRaises(smoke.SmokeError):
                smoke.model_metadata(self.settings, 3)

    def test_extraction_requires_exact_counts_and_complete_structured_responses(self):
        valid = lambda count: {"done": True, "model": self.settings.extraction_model,
                               "response": json.dumps({"event_count": count})}
        with patch.object(smoke, "request_json", side_effect=[valid(i) for i in (0, 1, 2)]) as request:
            self.assertEqual(smoke.extraction_smoke(self.settings, 3)["status"], "OK")
            self.assertTrue(all(call.args[3]["keep_alive"] == 0 for call in request.call_args_list))
        for response in (valid(True), valid(1), {**valid(0), "done": False},
                         {**valid(0), "model": "other"}, {**valid(0), "response": "{}"},
                         {**valid(0), "response": '{"event_count":0,"extra":1}'}, {"response": "bad"}):
            with patch.object(smoke, "request_json", return_value=response), self.assertRaises(smoke.SmokeError):
                smoke.extraction_smoke(self.settings, 3)

    def test_vectors_reject_invalid_components_dimensions_and_empty_results(self):
        for vectors in ([], [[0, 0]], [[True, 1]], [[float("nan"), 1]], [[float("inf"), 1]], [["1", 2]], [[]]):
            with self.subTest(vectors=vectors), self.assertRaises(smoke.SmokeError):
                smoke.validate_vectors({"model": "m", "embeddings": vectors}, 1, "m")
        with self.assertRaises(smoke.SmokeError):
            smoke.validate_vectors({"model": "m", "embeddings": [[1], [1, 0]]}, 2, "m")
        with self.assertRaises(smoke.SmokeError):
            smoke.validate_vectors({"model": "other", "embeddings": [[1]]}, 1, "m")
        # La dimension du modèle est mesurée, jamais fixée à celle du candidat précédent.
        vector = [1.0] + [0.0] * 2559
        self.assertEqual(smoke.validate_vectors({"model": "m", "embeddings": [vector]}, 1, "m"), [vector])

    def test_roundtrip_uses_a_temporary_table_and_parameterized_vector(self):
        with patch("psycopg.connect") as connect:
            connection = connect.return_value.__enter__.return_value
            connection.execute.return_value.fetchone.return_value = (2, 0.0)
            self.assertEqual(smoke.vector_roundtrip(self.settings, 3, [1.0, 0.0])["dimension"], 2)
            calls = connection.execute.call_args_list
            self.assertIn("ON COMMIT DROP", calls[1].args[0])
            self.assertIn("%s::vector", calls[2].args[0])
            connection.execute.return_value.fetchone.return_value = (1, 0.0)
            with self.assertRaises(smoke.SmokeError):
                smoke.vector_roundtrip(self.settings, 3, [1.0, 0.0])
        import psycopg
        with patch("psycopg.connect", side_effect=psycopg.OperationalError("secret-canary")):
            with self.assertRaises(smoke.SmokeError) as caught:
                smoke.vector_roundtrip(self.settings, 3, [1.0])
            self.assertNotIn("secret-canary", str(caught.exception))
        with self.assertRaises(smoke.SmokeError):
            smoke.vector_roundtrip(Settings.from_env({}), 3, [1.0])

    def test_full_run_checks_digest_stability_and_does_not_return_vectors(self):
        model = self.settings.embedding_model
        def response(settings, path, timeout, payload=None):
            if path == "/api/version":
                return {"version": "test"}
            self.assertEqual(path, "/api/embed")
            self.assertFalse(payload["truncate"])
            self.assertEqual(payload["keep_alive"], 0)
            return {"model": model, "embeddings": [[1.0, 0], [1.0, 0], [0, 1.0]]}
        with patch.object(smoke, "request_json", side_effect=response), \
                patch.object(smoke, "model_metadata", return_value={model: {"digest": "a" * 64}}) as metadata, \
                patch.object(smoke, "extraction_smoke", return_value={"status": "OK"}), \
                patch.object(smoke, "vector_roundtrip", return_value={"status": "OK"}):
            report = smoke.run_model_smoke(self.settings, 3)
            self.assertEqual(report["embedding"]["dimension"], 2)
            self.assertFalse(report["quality_gate_validated"])
            self.assertNotIn("embeddings", report["embedding"])
            metadata.side_effect = [{"digest": "a"}, {"digest": "b"}]
            with self.assertRaises(smoke.SmokeError):
                smoke.run_model_smoke(self.settings, 3)

    def test_cli_reports_smoke_failure_and_success_without_raw_exceptions(self):
        stdout = StringIO()
        with patch.dict("os.environ", {}, clear=True), redirect_stdout(stdout), \
                patch.object(smoke, "run_model_smoke", side_effect=smoke.SmokeError("Erreur technique.")):
            self.assertEqual(main(["models-smoke", "--json"]), 1)
        self.assertEqual(json.loads(stdout.getvalue())["status"], "FAILED")
        with patch.dict("os.environ", {}, clear=True), redirect_stdout(StringIO()), \
                patch.object(smoke, "run_model_smoke", return_value={"status": "OK"}):
            self.assertEqual(main(["models-smoke", "--json"]), 0)
        with redirect_stderr(StringIO()):
            for timeout in ("0", "-1", "301", "nan", "inf"):
                with self.assertRaises(SystemExit) as caught:
                    main(["models-smoke", "--timeout", timeout])
                self.assertEqual(caught.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
