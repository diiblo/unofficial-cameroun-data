"""Tests d’intégration PostgreSQL de sauvegarde logique, restauration sur base vierge et détection d’altération (Gate 11)."""

from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from telegram_data.analytics import AnalyticsRepository
from telegram_data.corrections import CorrectionRepository
from telegram_data.operations import BackupRepository, OperationsError
from telegram_data.review import ReviewRepository
from tests.integration.test_review import ReviewFixture


class OperationsIntegrationTests(ReviewFixture):
    def setUp(self):
        super().setUp()
        self.ops = BackupRepository(self.settings)
        self.corrections = CorrectionRepository(self.settings)

    def test_logical_backup_and_restore_into_fresh_database_preserve_all_histories_and_sequences(self):
        # 1. Construire un état riche dans la base source :
        #    - Événement 1 créé à 2 morts et 7 blessés, puis mis à jour à 3 morts
        #    - Événement 2 créé puis fusionné dans l’événement 1 via MERGE_EVENTS
        #    - Dossier en revue OPEN conservé
        c1 = self.candidate(2, city="Douala", neighborhood="Bonabéri", injured=7)
        ev1_id = self.decide(c1, "CREATE_EVENT")["event_id"]

        c2 = self.candidate(3, city="Douala", neighborhood="Bonabéri")
        self.decide(c2, "ACCEPT_UPDATE", event_id=ev1_id, expected_event_revision=1)

        c3 = self.candidate(3, city="Douala", neighborhood="Bonabéri")
        ev2_id = self.decide(c3, "CREATE_EVENT")["event_id"]

        mentions_all = [r[0] for r in self.query("SELECT mention_id FROM core.event_mentions ORDER BY mention_id")]
        merge_plan = {
            "operation": "MERGE_EVENTS",
            "events": [
                {"event_id": ev1_id, "expected_revision": 2},
                {"event_id": ev2_id, "expected_revision": 1},
            ],
            "outputs": [{
                "event_id": ev1_id,
                "mention_ids": mentions_all,
                "identity_mention_id": mentions_all[0],
                "impacts": {
                    "death_count": {"source_mention_id": mentions_all[1]},
                    "injured_count": {"source_mention_id": mentions_all[0]},
                    "missing_count": None,
                    "displaced_count": None,
                    "arrested_count": None,
                    "kidnapped_count": None,
                    "rescued_count": None,
                },
            }],
        }
        self.corrections.correct(merge_plan, operator_id="synthetic-reviewer", reason="Fusion avant sauvegarde.", apply=True)

        c_open = self.candidate(5, city="Douala")
        self.assertEqual(c_open["status"], "OPEN")

        with tempfile.TemporaryDirectory() as tmpdir:
            backup_path = Path(tmpdir) / "backup_v1.json"
            backup_report = self.ops.create_backup(backup_path)
            self.assertEqual(backup_report["status"], "OK")
            self.assertTrue(backup_path.exists())

            # 2. Créer une seconde base PostgreSQL totalement vierge pour tester la restauration propre
            restored_db = "telegram_data_restored_" + uuid4().hex
            with psycopg.connect(self.admin, autocommit=True) as connection:
                connection.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(restored_db)))
            self.addCleanup(lambda: self._drop_db(restored_db))

            restored_settings = replace(
                self.settings,
                database_url=make_conninfo(self.admin, dbname=restored_db),
            )
            restored_ops = BackupRepository(restored_settings)

            # 3. Vérifier qu’une sauvegarde altérée est rejetée avant toute écriture
            tampered_path = Path(tmpdir) / "tampered.json"
            bundle = json.loads(backup_path.read_text(encoding="utf-8"))
            bundle["tables"]["core.event_impacts"]["rows"][0]["death_count"] = 999
            tampered_path.write_text(json.dumps(bundle), encoding="utf-8")
            with self.assertRaises(OperationsError):
                restored_ops.restore_backup(tampered_path)

            # 4. Restaurer la sauvegarde authentique dans la base vierge
            restore_report = restored_ops.restore_backup(backup_path)
            self.assertEqual(restore_report["status"], "RESTORED_AND_VERIFIED")
            self.assertEqual(restore_report["tables_sha256"], backup_report["tables_sha256"])
            self.assertEqual(restore_report["sql_aggregates"], backup_report["sql_aggregates"])
            self.assertEqual(restore_report["volumes"], backup_report["volumes"])

            # 5. Vérifier que la restauration sur une base non vide est refusée
            with self.assertRaises(OperationsError):
                restored_ops.restore_backup(backup_path)

            # 6. Vérifier que les historiques, vecteurs et séquences d’identité fonctionnent dans la base restaurée :
            #    on peut décider le dossier OPEN (c_open) dans la base restaurée sans collision de séquence !
            restored_review = ReviewRepository(restored_settings)
            ev1_details = restored_review.show_event(ev1_id)
            self.assertEqual(len(ev1_details["revisions"]), 3)
            self.assertEqual(len(ev1_details["corrections"]), 1)

            decided = restored_review.decide(
                c_open["review_case_id"],
                action="CREATE_EVENT",
                operator_id="restored-reviewer",
                reason="Décision après restauration sur base propre.",
                expected_version=c_open["case_version"],
            )
            self.assertEqual(decided["status"], "APPLIED")
            self.assertGreater(decided["event_id"], ev2_id)

            restored_snap = AnalyticsRepository(restored_settings).fetch_snapshot()
            self.assertEqual(restored_snap["sql_aggregates"]["active_events_count"], 2)
            self.assertEqual(restored_snap["sql_aggregates"]["impact_totals"]["death_count"], 8)

    def _drop_db(self, dbname: str) -> None:
        with psycopg.connect(self.admin, autocommit=True) as connection:
            connection.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(dbname)))


if __name__ == "__main__":
    unittest.main()
