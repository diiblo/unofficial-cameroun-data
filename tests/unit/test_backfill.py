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
        BackfillError,
        REQUIRED_GATES_BEFORE_FULL_BACKFILL,
        check_backfill_prerequisites,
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


if __name__ == "__main__":
    unittest.main()
