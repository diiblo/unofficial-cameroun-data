"""Tests d’intégration PostgreSQL de l’ingestion RAW, des éditions et de la reprise sur bases jetables."""

from dataclasses import replace
from datetime import timedelta
import json
import os
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from telegram_data import ingestion, migrations as db
from telegram_data.settings import Settings


ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures"


class RawIngestionIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.admin_dsn = os.environ.get("DATABASE_URL")
        if not self.admin_dsn:
            self.fail("DATABASE_URL nécessaire ; utiliser le service Compose integration-tests.")
        self.database = "telegram_data_raw_" + uuid4().hex
        with psycopg.connect(self.admin_dsn, autocommit=True, connect_timeout=5) as connection:
            connection.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(self.database)))
        self.addCleanup(self.drop_database)
        self.settings = replace(
            Settings.from_env({}),
            database_url=make_conninfo(self.admin_dsn, dbname=self.database),
            batch_size=5,
        )
        db.run_migrations(self.settings, apply=True)

    def drop_database(self):
        with psycopg.connect(self.admin_dsn, autocommit=True, connect_timeout=5) as connection:
            connection.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(self.database)))

    def query(self, statement: str, parameters=None):
        with psycopg.connect(self.settings.database_url, autocommit=True) as connection:
            cursor = connection.execute(statement, parameters)
            return cursor.fetchall() if cursor.description else []

    def test_source_shapes_and_export_cases_ingest_and_preserve_all_fields(self):
        adapter = ingestion.HistoricalAdapter(self.settings, source_name="shapes_test", batch_size=7)
        report = adapter.ingest_file(FIXTURES / "source_shapes" / "export.json")
        self.assertEqual(report["status"], "COMPLETED")
        self.assertEqual(report["channel_id"], "900000001")
        self.assertEqual(report["total_records"], 23)
        self.assertEqual(report["inserted_versions"], 23)
        self.assertEqual(report["reused_versions"], 0)
        self.assertEqual(report["anomaly_count"], 0)
        self.assertEqual(report["batches_committed"], 4)

        rows = self.query(
            "SELECT message_id, source_version, message_type, service_action, text_format, has_media, "
            "published_at, published_date_raw, raw_payload->>'id' "
            "FROM raw.source_messages WHERE source_name = 'shapes_test' ORDER BY message_id"
        )
        self.assertEqual(len(rows), 23)
        self.assertTrue(all(row[1] == 1 for row in rows))
        self.assertTrue(all(int(row[8]) == row[0] for row in rows))
        self.assertTrue(all(row[6].utcoffset() == timedelta(0) for row in rows))

        # Vérifier que messages[].message_id (dans pin_message id=1011) n'a pas remplacé messages[].id
        pin_row = self.query(
            "SELECT message_id, service_action, (raw_payload->>'message_id')::bigint "
            "FROM raw.source_messages WHERE source_name = 'shapes_test' AND message_id = 1011"
        )[0]
        self.assertEqual(pin_row[0], 1011)
        self.assertEqual(pin_row[1], "pin_message")
        self.assertNotEqual(pin_row[2], 1011)

    def test_idempotent_reimport_editions_metadata_updates_and_immutability_trigger(self):
        editions = FIXTURES / "edition"
        adapter = ingestion.HistoricalAdapter(self.settings, source_name="edition_test", batch_size=2)

        # 1. Import initial (3 messages)
        r1 = adapter.ingest_file(editions / "v1_initial.json")
        self.assertEqual(r1["status"], "COMPLETED")
        self.assertEqual((r1["inserted_versions"], r1["reused_versions"]), (3, 0))

        # 2. Réimport identique -> 0 nouvelle version, 3 réutilisées
        r2 = adapter.ingest_file(editions / "v2_identical.json")
        self.assertEqual(r2["status"], "COMPLETED")
        self.assertEqual((r2["inserted_versions"], r2["reused_versions"]), (0, 3))
        self.assertEqual(self.query("SELECT count(*) FROM raw.source_messages")[0][0], 3)

        # 3. Modification des réactions seules (v2_metadata_change_only) -> 0 nouvelle version, latest_payload mis à jour
        r3 = adapter.ingest_file(editions / "v2_metadata_change_only.json")
        self.assertEqual((r3["inserted_versions"], r3["reused_versions"]), (0, 3))
        m3_row = self.query(
            "SELECT source_version, jsonb_array_length(raw_payload->'reactions'), "
            "jsonb_array_length(latest_payload->'reactions'), first_ingestion_id, last_seen_ingestion_id "
            "FROM raw.source_messages WHERE message_id = 3"
        )[0]
        self.assertEqual(m3_row[0], 1)
        self.assertEqual(m3_row[1], 1)  # raw_payload initial immuable (1 réaction)
        self.assertEqual(m3_row[2], 2)  # latest_payload actualisé (2 réactions)
        self.assertEqual(m3_row[3], r1["ingestion_id"])
        self.assertEqual(m3_row[4], r3["ingestion_id"])

        # 4. Édition du texte (v2_edited_text) -> message 2 reçoit source_version = 2 sans écraser la version 1
        r4 = adapter.ingest_file(editions / "v2_edited_text.json")
        self.assertEqual((r4["inserted_versions"], r4["reused_versions"]), (1, 2))
        m2_versions = self.query(
            "SELECT source_version, raw_text, edited_at IS NOT NULL "
            "FROM raw.source_messages WHERE message_id = 2 ORDER BY source_version"
        )
        self.assertEqual(len(m2_versions), 2)
        self.assertEqual(m2_versions[0][0], 1)
        self.assertIn("Deux personnes blessées", m2_versions[0][1])
        self.assertFalse(m2_versions[0][2])
        self.assertEqual(m2_versions[1][0], 2)
        self.assertIn("un mort et un blessé grave", m2_versions[1][1])
        self.assertTrue(m2_versions[1][2])

        # 5. Ajout incrémental (v2_incremental_new_message) -> message 4 inséré, message 2 revient à la révision v1 existante
        r5 = adapter.ingest_file(editions / "v2_incremental_new_message.json")
        self.assertEqual((r5["inserted_versions"], r5["reused_versions"]), (1, 3))
        self.assertEqual(self.query("SELECT count(*) FROM raw.source_messages")[0][0], 5)

        # 6. Édition de la cible href d'un lien à texte affiché constant (v1_link -> v2_edited_link)
        link_adapter = ingestion.HistoricalAdapter(self.settings, source_name="link_test", batch_size=2)
        rl1 = link_adapter.ingest_file(editions / "v1_link.json")
        rl2 = link_adapter.ingest_file(editions / "v2_edited_link.json")
        self.assertEqual((rl1["inserted_versions"], rl2["inserted_versions"], rl2["reused_versions"]), (3, 1, 2))
        link_versions = self.query(
            "SELECT source_version, clean_text, source_revision_hash "
            "FROM raw.source_messages WHERE source_name = 'link_test' AND message_id = 2 ORDER BY source_version"
        )
        self.assertEqual(len(link_versions), 2)
        self.assertEqual(link_versions[0][1], link_versions[1][1])
        self.assertNotEqual(link_versions[0][2], link_versions[1][2])

        # 7. Le trigger SQL interdit la suppression ou l'altération du payload/texte original
        with self.assertRaises(psycopg.Error) as delete_err:
            self.query("DELETE FROM raw.source_messages WHERE message_id = 1")
        self.assertEqual(delete_err.exception.sqlstate, "55000")
        with self.assertRaises(psycopg.Error) as update_err:
            self.query("UPDATE raw.source_messages SET raw_text = 'altéré' WHERE message_id = 1")
        self.assertEqual(update_err.exception.sqlstate, "55000")

    def test_interruption_and_anomaly_logging_preserve_progress_without_silent_loss(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            export_path = root / "mixed_export.json"
            payload = {
                "name": "Canal Reprise",
                "type": "public_channel",
                "id": 777000111,
                "messages": [
                    {"id": 1, "type": "message", "date": "2026-01-10T08:00:00", "date_unixtime": "1768032000", "text": "Premier fait"},
                    {"id": 2, "type": "message", "date": "2026-01-10T08:05:00", "date_unixtime": "1768032300", "text": "Deuxième fait"},
                    {"id": 3, "type": "message", "date": "2026-01-10T08:10:00", "date_unixtime": "1768032600", "text": [999]},
                    {"id": 4, "type": "message", "date": "2026-01-10T08:15:00", "date_unixtime": "1768032900", "text": "Quatrième fait"},
                ],
            }
            export_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

            # Exécution interrompue après le 1er lot de 2 messages
            interrupted = ingestion.HistoricalAdapter(
                self.settings, source_name="resume_test", batch_size=2, max_batches=1
            )
            with self.assertRaises(ingestion.IngestionError):
                interrupted.ingest_file(export_path)

            failed_log = self.query(
                "SELECT status, total_records, inserted_versions, reused_versions, anomaly_count, last_message_id "
                "FROM raw.ingestion_log WHERE source_name = 'resume_test' ORDER BY ingestion_id"
            )
            self.assertEqual(failed_log, [("FAILED", 2, 2, 0, 0, 2)])
            self.assertEqual(self.query("SELECT count(*) FROM raw.source_messages WHERE source_name = 'resume_test'")[0][0], 2)

            # Reprise complète : les 2 premiers sont réutilisés, le 3e est journalisé en anomalie, le 4e est inséré
            resumed = ingestion.HistoricalAdapter(self.settings, source_name="resume_test", batch_size=2)
            report = resumed.ingest_file(export_path)
            self.assertEqual(report["status"], "COMPLETED_WITH_ANOMALIES")
            self.assertEqual(report["total_records"], 4)
            self.assertEqual(report["reused_versions"], 2)
            self.assertEqual(report["inserted_versions"], 1)
            self.assertEqual(report["anomaly_count"], 1)

            stored_ids = [r[0] for r in self.query(
                "SELECT message_id FROM raw.source_messages WHERE source_name = 'resume_test' ORDER BY message_id"
            )]
            self.assertEqual(stored_ids, [1, 2, 4])

            anomalies = self.query(
                "SELECT record_index, message_id, anomaly_code FROM raw.ingestion_anomalies WHERE ingestion_id = %s",
                (report["ingestion_id"],),
            )
            self.assertEqual(anomalies, [(2, 3, "UNSUPPORTED_TEXT_FORMAT")])

            # Métadonnées racine placées après messages[] et JSON tronqué après le 1er lot
            after_path = root / "metadata_after.json"
            after_payload = (
                '{"messages": ['
                '{"id": 10, "type": "message", "date": "2026-01-10T08:00:00", "date_unixtime": "1768032000", "text": "A"},'
                '{"id": 11, "type": "message", "date": "2026-01-10T08:05:00", "date_unixtime": "1768032300", "text": "B"}'
                '], "id": 777000222, "name": "Après", "type": "public_channel"}'
            )
            after_path.write_text(after_payload, encoding="utf-8")
            after_report = ingestion.HistoricalAdapter(self.settings, source_name="after_meta", batch_size=1).ingest_file(after_path)
            self.assertEqual(after_report["status"], "COMPLETED")
            self.assertEqual(after_report["channel_id"], "777000222")
            self.assertEqual(after_report["inserted_versions"], 2)


if __name__ == "__main__":
    unittest.main()
