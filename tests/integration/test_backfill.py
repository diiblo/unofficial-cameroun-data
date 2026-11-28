"""Tests d’intégration PostgreSQL de la réconciliation des volumes, des quasi-doublons et de la reconstruction des bilans (Gate 10)."""

from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from telegram_data.backfill import (
    BACKFILL_REPORT_VERSION,
    BACKFILL_RUN_VERSION,
    BackfillAuditRepository,
    REQUIRED_GATES_BEFORE_FULL_BACKFILL,
    run_backfill_pipeline,
)
from telegram_data.embeddings import OllamaEmbeddingProvider
from telegram_data.extraction import OllamaExtractionProvider
from telegram_data.ingestion import HistoricalAdapter
from tests.integration.test_review import ReviewFixture


class BackfillIntegrationTests(ReviewFixture):
    def setUp(self):
        super().setUp()
        self.audit = BackfillAuditRepository(self.settings)

    def test_volume_reconciliation_near_duplicates_and_impact_reconstruction_report(self):
        # 1. Créer deux événements canoniques distincts mais très proches (même vecteur [1,0,0,0], même date, même ville)
        #    et mettre à jour le bilan du premier (2 morts et 7 blessés -> 3 morts)
        c1 = self.candidate(2, city="Douala", neighborhood="Bonabéri", injured=7)
        ev1_id = self.decide(c1, "CREATE_EVENT")["event_id"]

        c1_upd = self.candidate(3, city="Douala", neighborhood="Bonabéri")
        self.decide(c1_upd, "ACCEPT_UPDATE", event_id=ev1_id, expected_event_revision=1)

        c2 = self.candidate(1, city="Douala", neighborhood="Akwa")
        ev2_id = self.decide(c2, "CREATE_EVENT")["event_id"]

        # 2. Laisser un troisième candidat en revue OPEN
        c_open = self.candidate(5, city="Douala")
        self.assertEqual(c_open["status"], "OPEN")

        # 3. Construire le rapport qualité consolidé du Gate 10
        with unittest.mock.patch(
            "telegram_data.backfill.worker_check",
            return_value={"status": "READY", "mode": "PREFLIGHT_ONLY", "processing_enabled": False},
        ):
            report = self.audit.build_quality_report(similarity_threshold=0.85)

        self.assertEqual(report["report_version"], BACKFILL_REPORT_VERSION)
        self.assertEqual(report["status"], "OK")
        # Le backfill intégral reste bloqué tant que l’attestation des Gates 1/5/7/8 n’est pas fournie
        self.assertFalse(report["backfill_prerequisites"]["full_backfill_authorized"])

        # Réconciliation des volumes
        vol_rec = report["volume_reconciliation"]
        self.assertEqual(vol_rec["status"], "RECONCILED")
        self.assertEqual(vol_rec["failed_invariants"], [])
        self.assertEqual(vol_rec["volumes"]["total_source_versions"], 4)
        self.assertEqual(vol_rec["volumes"]["total_candidates"], 4)
        self.assertEqual(vol_rec["volumes"]["human_validated_candidates"], 3)
        self.assertEqual(vol_rec["volumes"]["review_required_candidates"], 1)
        self.assertEqual(vol_rec["volumes"]["total_mentions"], 3)
        self.assertEqual(vol_rec["volumes"]["active_canonical_events"], 2)

        # Reconstruction des bilans courants (ev1: 3 morts / 7 blessés, ev2: 1 mort)
        imp_rec = report["impact_reconstruction"]
        self.assertEqual(imp_rec["status"], "VERIFIED")
        self.assertEqual(imp_rec["checked_active_events"], 2)
        self.assertEqual(imp_rec["discrepancy_count"], 0)

        # Détection des quasi-doublons résiduels : ev1 et ev2 partagent le vecteur [1,0,0,0] dans le même embedding_spec_id
        near_dups = report["near_duplicates"]
        self.assertEqual(near_dups["count"], 1)
        pair = near_dups["pairs"][0]
        self.assertEqual((pair["left_event_id"], pair["right_event_id"]), (ev1_id, ev2_id))
        self.assertAlmostEqual(pair["cosine_similarity"], 1.0, places=5)

        # Inventaire des dossiers de revue
        self.assertGreaterEqual(len(report["review_inventory"]), 2)

    def test_run_backfill_pipeline_chains_stages_end_to_end_and_resumes_after_partial_run(self):
        settings = replace(self.settings, operator_id="reviewer-gate10")
        export_payload = {
            "id": 995500,
            "name": "Backfill Pipeline Channel",
            "type": "public_channel",
            "messages": [
                {
                    "id": 10,
                    "type": "service",
                    "date": "2026-03-10T09:00:00",
                    "date_unixtime": "1773133200",
                    "action": "create_channel",
                    "title": "Backfill Pipeline Channel",
                    "text": "",
                },
                {
                    "id": 11,
                    "type": "message",
                    "date": "2026-03-10T10:00:00",
                    "date_unixtime": "1773136800",
                    "text": "Le 10 mars 2026 à Douala, un accident de bus a fait 2 morts.",
                },
            ],
        }
        llm_candidate = {
            "event_type": "ACCIDENT",
            "event_subtype": "ROAD",
            "event_date_raw": "10 mars 2026",
            "event_time_raw": None,
            "location": {
                "country_raw": None,
                "region_raw": None,
                "city_raw": "Douala",
                "district_raw": None,
                "neighborhood_raw": None,
                "locality_raw": None,
            },
            "impact": {
                "death_count": 2,
                "injured_count": None,
                "missing_count": None,
                "displaced_count": None,
                "arrested_count": None,
                "kidnapped_count": None,
                "rescued_count": None,
            },
            "context_tags": [],
            "weapon_raw": None,
            "factual_summary": "Accident de bus à Douala le 10 mars 2026 faisant 2 morts.",
            "evidence": [
                {"field": "event_type", "quote": "accident de bus"},
                {"field": "event_subtype", "quote": "accident de bus"},
                {"field": "event_date_raw", "quote": "10 mars 2026"},
                {"field": "location.city_raw", "quote": "Douala"},
                {"field": "impact.death_count", "quote": "2 morts"},
            ],
        }
        llm_envelope = {
            "model": settings.extraction_model,
            "done": True,
            "response": json.dumps({"message_id": "11", "is_relevant": True, "events": [llm_candidate]}),
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            export_path = Path(tmpdir) / "export.json"
            export_path.write_text(json.dumps(export_payload, ensure_ascii=False), encoding="utf-8")
            HistoricalAdapter(settings, source_name="backfill_e2e").ingest_file(export_path)

            # 1. Sans attestation des Gates 1, 5, 7, 8 -> bloqué sans créer ni exécuter aucun job
            with patch("telegram_data.backfill.worker_check", return_value={"status": "READY"}):
                blocked = run_backfill_pipeline(settings, source_name="backfill_e2e")
            self.assertEqual(blocked["status"], "BLOCKED_BY_PREREQUISITES")
            self.assertFalse(blocked["full_backfill_authorized"])
            self.assertEqual(self.query("SELECT count(*) FROM pipeline.processing_jobs"), [(0,)])

            # 2. Avec attestation valide et max_jobs=2 -> exécute les 2 jobs EXTRACT puis s’arrête proprement
            att_path = Path(tmpdir) / "attestation.json"
            att_path.write_text(json.dumps({
                "schema_version": "gate-attestation-v1",
                "gates": {
                    g: {"status": "VALIDATED", "approved_by": "diiblo", "evidence_sha256": "a" * 64}
                    for g in REQUIRED_GATES_BEFORE_FULL_BACKFILL
                },
            }), encoding="utf-8")

            with patch("telegram_data.backfill.worker_check", return_value={"status": "READY"}), \
                    patch.object(OllamaExtractionProvider, "_call_ollama_generate", return_value=llm_envelope), \
                    patch.object(
                        OllamaEmbeddingProvider,
                        "embed_texts",
                        return_value=([[1.0, 0.0, 0.0, 0.0]], "sha256:" + "a" * 64, 15),
                    ):
                partial = run_backfill_pipeline(
                    settings,
                    gate_attestation_path=att_path,
                    source_name="backfill_e2e",
                    max_jobs=2,
                )
                self.assertEqual(partial["run_version"], BACKFILL_RUN_VERSION)
                self.assertEqual(partial["status"], "PARTIAL_MAX_JOBS_REACHED")
                self.assertEqual(partial["processed_jobs"], 2)
                self.assertEqual(partial["stage_counts"]["EXTRACT"]["SUCCEEDED"], 2)
                self.assertEqual(partial["enqueue_summary"]["enqueued_jobs"], 2)

                # 3. Reprise sans max_jobs : enqueued_jobs=0 (idempotence), draine VALIDATE -> EMBED -> MATCH
                completed = run_backfill_pipeline(
                    settings,
                    gate_attestation_path=att_path,
                    source_name="backfill_e2e",
                )
                self.assertEqual(completed["status"], "COMPLETED")
                self.assertEqual(completed["processed_jobs"], 3)
                self.assertEqual(completed["enqueue_summary"]["enqueued_jobs"], 0)
                self.assertEqual(completed["enqueue_summary"]["existing_jobs"], 2)
                self.assertEqual(completed["stage_counts"]["VALIDATE"]["SUCCEEDED"], 1)
                self.assertEqual(completed["stage_counts"]["EMBED"]["SUCCEEDED"], 1)
                self.assertEqual(completed["stage_counts"]["MATCH"]["SUCCEEDED"], 1)

            # Le candidat est arrivé jusqu’à MATCH -> dossier de revue OPEN et job APPLY à l’état BLOCKED
            self.assertEqual(
                self.query("SELECT stage_origin, status FROM staging.review_cases"),
                [("MATCH", "OPEN")],
            )
            self.assertEqual(
                self.query("SELECT status FROM pipeline.processing_jobs WHERE stage = 'APPLY'"),
                [("BLOCKED",)],
            )


if __name__ == "__main__":
    unittest.main()
