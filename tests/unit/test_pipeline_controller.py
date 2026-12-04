from __future__ import annotations

import json
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import tempfile
import unittest
from urllib.request import Request, urlopen

from telegram_data.admin_server import AdminStore, make_admin_handler
from telegram_data.pipeline_controller import PipelineController
from telegram_data.settings import Settings


class PipelineControllerUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.settings = Settings(
            database_url="postgresql://user:pass@db:5432/app",
            operator_id="diiblo",
            ollama_base_url="http://127.0.0.1:11434",
        )
        self.controller = PipelineController(
            self.settings,
            export_dir=Path(self.tmpdir.name) / "web",
            log_file=Path(self.tmpdir.name) / "pipeline.jsonl",
        )
        # Éviter tout appel réseau/DB réel dans les tests unitaires
        self.controller._query_corpus_and_db_health = lambda: (  # type: ignore[method-assign]
            {
                "total_messages": 100,
                "processed_messages": 25,
                "percent": 25.0,
                "published_events": 10,
                "geolocated_events": 8,
                "sans_gps_events": 2,
                "failed_jobs": 1,
            },
            True,
            2.5,
        )

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_config_and_structured_logs_filtering_and_export(self) -> None:
        res = self.controller.handle_action({"action": "config", "batch_size": 100, "auto_publish": False})
        self.assertEqual(res["pipeline"]["batch_size"], 100)
        self.assertFalse(res["pipeline"]["auto_publish"])

        self.controller._log("OK", "MATCH", "msg=#2893 decision=CREATE_EVENT", message_id=2893)
        self.controller._log("ERROR", "OLLAMA", "msg=#2890 code=OLLAMA_TIMEOUT", message_id=2890, job_id=77, retryable=True)

        all_logs = self.controller.get_logs()
        self.assertEqual(all_logs["logs"][-1]["stage"], "OLLAMA")
        self.assertEqual(all_logs["logs"][-2]["stage"], "MATCH")

        err_only = self.controller.get_logs(level="ERROR", stage="OLLAMA", query="2890")
        self.assertEqual(len(err_only["logs"]), 1)
        self.assertTrue(err_only["logs"][0]["retryable"])
        self.assertEqual(err_only["counts"]["error"], 1)

        exported = self.controller.export_logs_jsonl().decode("utf-8").strip().splitlines()
        self.assertGreaterEqual(len(exported), 3)
        self.assertEqual(json.loads(exported[-1])["stage"], "OLLAMA")

        self.controller.clear_logs()
        self.assertEqual(self.controller.get_logs()["counts"]["all"], 1)  # logs_cleared entry

    def test_invalid_actions_and_batch_size_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.controller.handle_action({"action": "config", "batch_size": 999})
        with self.assertRaises(ValueError):
            self.controller.handle_action({"action": "pause"})
        with self.assertRaises(ValueError):
            self.controller.handle_action({"action": "continue"})
        with self.assertRaises(ValueError):
            self.controller.handle_action({"action": "stop"})

    def test_backfill_lease_margin_exceeds_llm_timeout(self) -> None:
        from telegram_data import backfill as bf
        import inspect

        source = inspect.getsource(bf.run_backfill_pipeline)
        self.assertIn("lease_seconds=llm_lease_seconds", source)
        self.assertIn("float(llm_timeout) + 120.0", source)

    def test_http_pipeline_endpoints(self) -> None:
        store = AdminStore(self.settings)
        handler = make_admin_handler(store, Path(self.tmpdir.name), pipeline=self.controller)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = server.server_address[1]
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen(f"http://127.0.0.1:{port}/api/pipeline/status", timeout=3) as resp:
                status = json.loads(resp.read().decode())
                self.assertEqual(status["state"], "IDLE")
                self.assertEqual(status["corpus"]["published_events"], 10)

            req = Request(
                f"http://127.0.0.1:{port}/api/pipeline/action",
                data=json.dumps({"action": "config", "batch_size": 25}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(req, timeout=3) as resp:
                updated = json.loads(resp.read().decode())
                self.assertEqual(updated["pipeline"]["batch_size"], 25)

            with urlopen(f"http://127.0.0.1:{port}/api/pipeline/logs?level=ALL", timeout=3) as resp:
                logs_payload = json.loads(resp.read().decode())
                self.assertGreaterEqual(logs_payload["counts"]["all"], 1)

            with urlopen(f"http://127.0.0.1:{port}/api/pipeline/logs/export", timeout=3) as resp:
                self.assertIn("application/x-ndjson", resp.headers["Content-Type"])
                self.assertTrue(resp.read().decode().strip())
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
