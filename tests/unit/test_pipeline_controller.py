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

    def test_status_caches_health_probes_and_run_loop_batches_exports_and_retry_wait(self) -> None:
        from unittest.mock import MagicMock, patch
        import telegram_data.pipeline_controller as pc

        probe_calls = 0

        def counting_health():
            nonlocal probe_calls
            probe_calls += 1
            return (
                {
                    "total_messages": 10,
                    "processed_messages": 0,
                    "percent": 0.0,
                    "published_events": 0,
                    "geolocated_events": 0,
                    "sans_gps_events": 0,
                    "failed_jobs": 0,
                },
                True,
                1.0,
            )

        self.controller._query_corpus_and_db_health = counting_health  # type: ignore[method-assign]
        with patch.object(pc, "_probe_http", return_value=True) as mock_http:
            self.controller.get_status()
            self.controller.get_status()
        self.assertEqual(probe_calls, 1)
        self.assertEqual(mock_http.call_count, 2)

        # Vérifie : prérequis & enqueue 1 seule fois, RETRY_WAIT compté en failed, export batché en fin de lot
        extract_outcomes = [
            {"job_id": 1, "status": "RETRY_WAIT"},
            {"job_id": 2, "status": "SUCCEEDED", "candidate_ids": [101]},
            None,
        ]
        extract_leases: list[float] = []

        def fake_extract(*args, **kwargs):
            extract_leases.append(kwargs.get("lease_seconds"))
            return extract_outcomes.pop(0)

        fake_queue = MagicMock()
        fake_export = MagicMock()
        fake_export.export_all.return_value = {
            "reconciliation": {"active_events_count": 1, "geolocated_events_count": 1, "reconciliation_delta": 0}
        }
        self.controller.batch_size = 25
        self.controller.auto_publish = True
        self.controller.run_id = "testrun1"
        self.controller._started_mono = 0.0

        with patch.object(pc, "check_backfill_prerequisites", return_value={"full_backfill_authorized": True}) as m_pre, \
             patch.object(pc, "JobQueue", return_value=fake_queue), \
             patch.object(pc, "OllamaExtractionProvider"), \
             patch.object(pc, "OllamaEmbeddingProvider"), \
             patch.object(pc, "EmbeddingRepository"), \
             patch.object(pc, "process_next_extract_job", side_effect=fake_extract), \
             patch.object(pc, "process_next_validate_job", side_effect=[{"status": "SUCCEEDED"}, None]), \
             patch.object(pc, "process_next_embed_job", side_effect=[{"status": "SUCCEEDED"}, None]) as m_emb, \
             patch.object(pc, "process_next_match_job", side_effect=[{"status": "SUCCEEDED"}, None]), \
             patch.object(self.controller, "_auto_publish_open_match_cases", return_value=1), \
             patch.object(pc, "AnalyticsRepository", return_value=fake_export):
            import threading
            self.controller._run_loop("testrun1", threading.Event())

        m_pre.assert_called_once()
        fake_queue.enqueue_extract_jobs.assert_called_once()
        self.assertEqual(extract_leases, [300.0, 300.0, 300.0])
        self.assertEqual(m_emb.call_args.kwargs["lease_seconds"], 300.0)
        self.assertEqual(self.controller._failed, 1)
        self.assertEqual(self.controller._ignored, 0)
        self.assertEqual(self.controller._published, 1)
        fake_export.export_all.assert_called_once()

    def test_auto_publish_filter_and_stage_job_error_resilience(self) -> None:
        from unittest.mock import MagicMock, patch
        import threading
        import telegram_data.pipeline_controller as pc
        from telegram_data.jobs import JobError

        self.assertTrue(pc._is_auto_publishable_match("NEW_EVENT", {"neighbors": []}))
        self.assertFalse(pc._is_auto_publishable_match("SAME_EVENT", {"neighbors": []}))
        self.assertFalse(pc._is_auto_publishable_match("UPDATE_PROPOSED", {"neighbors": []}))
        self.assertTrue(
            pc._is_auto_publishable_match("REVIEW_REQUIRED", {"neighbors": [{"cosine_similarity": 0.72}]})
        )
        self.assertFalse(
            pc._is_auto_publishable_match("REVIEW_REQUIRED", {"neighbors": [{"cosine_similarity": 0.91}]})
        )
        self.assertFalse(
            pc._is_auto_publishable_match("REVIEW_REQUIRED", {"neighbors": [{"cosine_distance": 0.10}]})
        )

        # Un JobError sur EMBED est journalisé en ERROR sans faire planter le worker en state=ERROR
        self.controller.batch_size = 25
        self.controller.auto_publish = False
        self.controller.run_id = "runerr1"
        self.controller._started_mono = 0.0
        with patch.object(pc, "check_backfill_prerequisites", return_value={"full_backfill_authorized": True}), \
             patch.object(pc, "JobQueue", return_value=MagicMock()), \
             patch.object(pc, "OllamaExtractionProvider"), \
             patch.object(pc, "OllamaEmbeddingProvider"), \
             patch.object(pc, "EmbeddingRepository"), \
             patch.object(pc, "process_next_extract_job", side_effect=[{"job_id": 5, "status": "SUCCEEDED", "candidate_ids": [1]}, None]), \
             patch.object(pc, "process_next_validate_job", side_effect=[{"status": "SUCCEEDED"}, None]), \
             patch.object(pc, "process_next_embed_job", side_effect=JobError("lease expired")), \
             patch.object(pc, "process_next_match_job", return_value=None):
            self.controller._run_loop("runerr1", threading.Event())

        self.assertEqual(self.controller.state, "COMPLETED")
        embed_errs = self.controller.get_logs(level="ERROR", stage="EMBED")["logs"]
        self.assertEqual(len(embed_errs), 1)
        self.assertTrue(embed_errs[0]["retryable"])


if __name__ == "__main__":
    unittest.main()
