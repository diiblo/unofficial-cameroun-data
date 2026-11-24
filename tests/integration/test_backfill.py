"""Tests d’intégration PostgreSQL de la réconciliation des volumes, des quasi-doublons et de la reconstruction des bilans (Gate 10)."""

from __future__ import annotations

import unittest

from telegram_data.backfill import BACKFILL_REPORT_VERSION, BackfillAuditRepository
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


if __name__ == "__main__":
    unittest.main()
