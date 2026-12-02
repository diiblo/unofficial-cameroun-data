"""Tests unitaires hors ligne du précontrôle et des rapports d’audit du traitement complet (Gate 10)."""

from __future__ import annotations

from contextlib import redirect_stdout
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
    from telegram_data.backfill import (
        BACKFILL_REPORT_VERSION,
        BACKFILL_RUN_VERSION,
        BackfillError,
        REQUIRED_GATES_BEFORE_FULL_BACKFILL,
        check_backfill_prerequisites,
        run_backfill_pipeline,
    )
    from telegram_data.cli import main
    from telegram_data.settings import Settings
finally:
    sys.path.pop(0)


class BackfillUnitTests(unittest.TestCase):
    def test_backfill_is_blocked_without_operator_and_validated_gate_attestation(self):
        settings_no_op = Settings(database_url="postgresql://test@db/app", operator_id=None)
        with patch("telegram_data.backfill.worker_check", return_value={"status": "READY"}):
            rep = check_backfill_prerequisites(settings_no_op)
            self.assertFalse(rep["full_backfill_authorized"])
            self.assertEqual(rep["status"], "BLOCKED_BY_PREREQUISITES")
            self.assertIn("OPERATOR_ID_MISSING", rep["blocking_reasons"])
            for g in REQUIRED_GATES_BEFORE_FULL_BACKFILL:
                self.assertIn(f"{g.upper()}_NOT_VALIDATED", rep["blocking_reasons"])

        settings_with_op = Settings(database_url="postgresql://test@db/app", operator_id="reviewer-1")
        with tempfile.TemporaryDirectory() as tmpdir, \
                patch("telegram_data.backfill.worker_check", return_value={"status": "READY"}):
            att_path = Path(tmpdir) / "attestation.json"
            # Attestation partielle (gate8 manquant) -> toujours bloqué
            att_path.write_text(json.dumps({
                "schema_version": "gate-attestation-v1",
                "gates": {
                    "gate1": {"status": "VALIDATED", "approved_by": "diiblo", "evidence_sha256": "1" * 64},
                    "gate5": {"status": "VALIDATED", "approved_by": "diiblo", "evidence_sha256": "5" * 64},
                    "gate7": {"status": "VALIDATED", "approved_by": "diiblo", "evidence_sha256": "7" * 64},
                },
            }), encoding="utf-8")
            partial = check_backfill_prerequisites(settings_with_op, gate_attestation_path=att_path)
            self.assertFalse(partial["full_backfill_authorized"])
            self.assertEqual(partial["attestation_status"], "INCOMPLETE")
            self.assertEqual(partial["blocking_reasons"], ["GATE8_NOT_VALIDATED"])

            # Attestation complète des 4 Gates requis -> autorisé
            att_path.write_text(json.dumps({
                "schema_version": "gate-attestation-v1",
                "gates": {
                    g: {"status": "VALIDATED", "approved_by": "diiblo", "evidence_sha256": "a" * 64}
                    for g in REQUIRED_GATES_BEFORE_FULL_BACKFILL
                },
            }), encoding="utf-8")
            full = check_backfill_prerequisites(settings_with_op, gate_attestation_path=att_path)
            self.assertTrue(full["full_backfill_authorized"])
            self.assertEqual(full["status"], "AUTHORIZED")
            self.assertEqual(full["blocking_reasons"], [])

            # JSON invalide -> BackfillError contrôlée
            att_path.write_text('{"schema_version": "wrong"}', encoding="utf-8")
            with self.assertRaises(BackfillError):
                check_backfill_prerequisites(settings_with_op, gate_attestation_path=att_path)

    def test_cli_backfill_preflight_and_report(self):
        stdout = StringIO()
        with patch.dict("os.environ", {"DATABASE_URL": "postgresql://test@db/app"}, clear=True), \
                patch("telegram_data.backfill.check_backfill_prerequisites", return_value={
                    "status": "BLOCKED_BY_PREREQUISITES",
                    "full_backfill_authorized": False,
                }), redirect_stdout(stdout):
            # Code 1 lorsque le backfill complet est bloqué par des Gates en attente
            self.assertEqual(main(["backfill", "preflight", "--json"]), 1)
        self.assertFalse(json.loads(stdout.getvalue())["full_backfill_authorized"])

        stdout = StringIO()
        fake_report = {"status": "OK", "report_version": BACKFILL_REPORT_VERSION}
        with patch.dict("os.environ", {"DATABASE_URL": "postgresql://test@db/app"}, clear=True), \
                patch("telegram_data.backfill.BackfillAuditRepository.build_quality_report", return_value=fake_report), \
                redirect_stdout(stdout):
            self.assertEqual(main(["backfill", "report", "--json"]), 0)
        self.assertEqual(json.loads(stdout.getvalue())["report_version"], BACKFILL_REPORT_VERSION)

    def test_run_backfill_pipeline_blocks_without_prerequisites_and_chains_stages_when_authorized(self):
        settings = Settings(database_url="postgresql://test@db/app", operator_id="reviewer-1")

        # 1. Bloqué par prérequis : n’appelle jamais JobQueue ni les étapes
        with patch("telegram_data.backfill.check_backfill_prerequisites", return_value={
            "status": "BLOCKED_BY_PREREQUISITES",
            "full_backfill_authorized": False,
            "blocking_reasons": ["GATE1_NOT_VALIDATED"],
        }), patch("telegram_data.backfill.JobQueue") as mock_queue_cls:
            blocked = run_backfill_pipeline(settings)
            self.assertEqual(blocked["run_version"], BACKFILL_RUN_VERSION)
            self.assertEqual(blocked["status"], "BLOCKED_BY_PREREQUISITES")
            self.assertFalse(blocked["full_backfill_authorized"])
            self.assertEqual(blocked["processed_jobs"], 0)
            mock_queue_cls.assert_not_called()

        # Validation des arguments de run_backfill_pipeline
        for kwargs in ({"worker_id": "   "}, {"max_jobs": 0}, {"max_jobs": True}, {"source_name": "  "}):
            with self.assertRaises(BackfillError):
                run_backfill_pipeline(settings, **kwargs)

        # 2. Autorisé : enchaîne EXTRACT -> VALIDATE -> EMBED -> MATCH jusqu’à épuisement de la file
        call_order: list[str] = []

        def fake_extract(*args, **kwargs):
            if "EXTRACT" not in call_order:
                call_order.append("EXTRACT")
                return {"job_id": 1, "status": "SUCCEEDED"}
            return None

        def fake_validate(*args, **kwargs):
            if "EXTRACT" in call_order and "VALIDATE" not in call_order:
                call_order.append("VALIDATE")
                return {"job_id": 2, "status": "SUCCEEDED"}
            return None

        def fake_embed(*args, **kwargs):
            if "VALIDATE" in call_order and "EMBED" not in call_order:
                call_order.append("EMBED")
                return {"job_id": 3, "status": "SUCCEEDED"}
            return None

        def fake_match(*args, **kwargs):
            if "EMBED" in call_order and "MATCH" not in call_order:
                call_order.append("MATCH")
                return {"job_id": 4, "status": "SUCCEEDED"}
            return None

        with patch("telegram_data.backfill.check_backfill_prerequisites", return_value={
            "status": "AUTHORIZED",
            "full_backfill_authorized": True,
            "blocking_reasons": [],
        }), patch("telegram_data.backfill.JobQueue") as mock_queue_cls, \
                patch("telegram_data.backfill.EmbeddingRepository"), \
                patch("telegram_data.backfill.process_next_extract_job", side_effect=fake_extract), \
                patch("telegram_data.backfill.process_next_validate_job", side_effect=fake_validate), \
                patch("telegram_data.backfill.process_next_embed_job", side_effect=fake_embed), \
                patch("telegram_data.backfill.process_next_match_job", side_effect=fake_match):
            mock_queue = mock_queue_cls.return_value
            mock_queue.enqueue_extract_jobs.return_value = {
                "total_sources": 1,
                "enqueued_jobs": 1,
                "existing_jobs": 0,
            }
            mock_queue.queue_status.return_value = {"status": "OK", "stale_lease_count": 0}

            completed = run_backfill_pipeline(settings, source_name="telegram_export", worker_id="w-backfill")
            self.assertEqual(completed["status"], "COMPLETED")
            self.assertTrue(completed["full_backfill_authorized"])
            self.assertEqual(completed["processed_jobs"], 4)
            self.assertEqual(call_order, ["EXTRACT", "VALIDATE", "EMBED", "MATCH"])
            for stage in ("EXTRACT", "VALIDATE", "EMBED", "MATCH"):
                self.assertEqual(completed["stage_counts"][stage]["SUCCEEDED"], 1)

        # 3. Bornage par max_jobs -> PARTIAL_MAX_JOBS_REACHED
        call_order.clear()
        with patch("telegram_data.backfill.check_backfill_prerequisites", return_value={
            "status": "AUTHORIZED",
            "full_backfill_authorized": True,
            "blocking_reasons": [],
        }), patch("telegram_data.backfill.JobQueue") as mock_queue_cls, \
                patch("telegram_data.backfill.EmbeddingRepository"), \
                patch("telegram_data.backfill.process_next_extract_job", side_effect=fake_extract), \
                patch("telegram_data.backfill.process_next_validate_job", side_effect=fake_validate), \
                patch("telegram_data.backfill.process_next_embed_job", side_effect=fake_embed), \
                patch("telegram_data.backfill.process_next_match_job", side_effect=fake_match):
            mock_queue = mock_queue_cls.return_value
            mock_queue.enqueue_extract_jobs.return_value = {"total_sources": 1, "enqueued_jobs": 1, "existing_jobs": 0}
            mock_queue.queue_status.return_value = {"status": "OK", "stale_lease_count": 0}

            partial = run_backfill_pipeline(settings, max_jobs=2)
            self.assertEqual(partial["status"], "PARTIAL_MAX_JOBS_REACHED")
            self.assertEqual(partial["processed_jobs"], 2)
            self.assertEqual(call_order, ["EXTRACT", "VALIDATE"])

        # 4. Filtrage --stages sans EXTRACT : n'enfile pas EXTRACT et exécute uniquement VALIDATE -> EMBED -> MATCH
        call_order.clear()
        call_order.append("EXTRACT")  # simule un candidat déjà extrait en amont
        with patch("telegram_data.backfill.check_backfill_prerequisites", return_value={
            "status": "AUTHORIZED",
            "full_backfill_authorized": True,
            "blocking_reasons": [],
        }), patch("telegram_data.backfill.JobQueue") as mock_queue_cls, \
                patch("telegram_data.backfill.EmbeddingRepository"), \
                patch("telegram_data.backfill.process_next_extract_job", side_effect=fake_extract), \
                patch("telegram_data.backfill.process_next_validate_job", side_effect=fake_validate), \
                patch("telegram_data.backfill.process_next_embed_job", side_effect=fake_embed), \
                patch("telegram_data.backfill.process_next_match_job", side_effect=fake_match):
            mock_queue = mock_queue_cls.return_value
            mock_queue.queue_status.return_value = {"status": "OK", "stale_lease_count": 0}

            downstream = run_backfill_pipeline(settings, stages=("VALIDATE", "EMBED", "MATCH"))
            self.assertEqual(downstream["status"], "COMPLETED")
            self.assertEqual(downstream["stages"], ["VALIDATE", "EMBED", "MATCH"])
            self.assertIsNone(downstream["enqueue_summary"])
            mock_queue.enqueue_extract_jobs.assert_not_called()
            self.assertEqual(call_order, ["EXTRACT", "VALIDATE", "EMBED", "MATCH"])

        with self.assertRaises(BackfillError):
            run_backfill_pipeline(settings, stages=("UNKNOWN",))

    def test_cli_backfill_run_codes_and_arg_validation(self):
        stdout = StringIO()
        with patch.dict("os.environ", {"DATABASE_URL": "postgresql://test@db/app"}, clear=True), \
                patch("telegram_data.backfill.run_backfill_pipeline", return_value={
                    "status": "BLOCKED_BY_PREREQUISITES",
                    "full_backfill_authorized": False,
                }), redirect_stdout(stdout):
            self.assertEqual(main(["backfill", "run", "--json"]), 1)
        self.assertEqual(json.loads(stdout.getvalue())["status"], "BLOCKED_BY_PREREQUISITES")

        stdout = StringIO()
        with patch.dict("os.environ", {"DATABASE_URL": "postgresql://test@db/app"}, clear=True), \
                patch("telegram_data.backfill.run_backfill_pipeline", return_value={
                    "status": "COMPLETED",
                    "full_backfill_authorized": True,
                    "processed_jobs": 4,
                }), redirect_stdout(stdout):
            self.assertEqual(main(["backfill", "run", "--max-jobs", "10", "--json"]), 0)
        self.assertEqual(json.loads(stdout.getvalue())["status"], "COMPLETED")


if __name__ == "__main__":
    unittest.main()
