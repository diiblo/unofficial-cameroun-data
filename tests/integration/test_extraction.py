"""Tests d’intégration PostgreSQL de l’étape EXTRACT avec JobQueue et OllamaExtractionProvider (Gate 5)."""

from dataclasses import replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from telegram_data import extraction, ingestion, jobs, migrations as db
from telegram_data.settings import Settings


ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures"


class ExtractionPipelineIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.admin_dsn = os.environ.get("DATABASE_URL")
        if not self.admin_dsn:
            self.fail("DATABASE_URL nécessaire ; utiliser le service Compose integration-tests.")
        self.database = "telegram_data_extract_" + uuid4().hex
        with psycopg.connect(self.admin_dsn, autocommit=True, connect_timeout=5) as connection:
            connection.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(self.database)))
        self.addCleanup(self.drop_database)
        self.settings = replace(
            Settings.from_env({}),
            database_url=make_conninfo(self.admin_dsn, dbname=self.database),
        )
        db.run_migrations(self.settings, apply=True)
        ingestion.HistoricalAdapter(self.settings, source_name="gate5_test").ingest_file(
            FIXTURES / "edition" / "v1_initial.json"
        )
        self.queue = jobs.JobQueue(self.settings)
        self.spec = jobs.ProcessingRunSpec.from_settings(self.settings)
        self.provider = extraction.OllamaExtractionProvider(self.settings)

    def drop_database(self):
        with psycopg.connect(self.admin_dsn, autocommit=True, connect_timeout=5) as connection:
            connection.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(self.database)))

    def query(self, statement: str, parameters=None):
        with psycopg.connect(self.settings.database_url, autocommit=True) as connection:
            cursor = connection.execute(statement, parameters)
            return cursor.fetchall() if cursor.description else []

    def test_extract_worker_processes_service_valid_and_failing_messages(self):
        t0 = datetime(2026, 11, 22, 20, 0, 0, tzinfo=timezone.utc)
        self.queue.enqueue_extract_jobs(self.spec, source_name="gate5_test", max_attempts=2, now=t0)

        # 1. Message 1 (service create_channel) -> court-circuité sans appel Ollama, SUCCEEDED, 0 candidat
        with patch.object(self.provider, "_call_ollama_generate") as mock_call:
            res1 = extraction.process_next_extract_job(
                self.settings, self.queue, self.spec, self.provider, worker_id="w-ext", now=t0
            )
            mock_call.assert_not_called()
        self.assertEqual(res1["status"], "SUCCEEDED")
        self.assertEqual(res1["candidate_ids"], [])
        self.assertEqual(res1["validate_job_ids"], [])

        # 2. Message 2 ("Accident entre deux véhicules à Carrefour Nord. Deux personnes blessées.")
        valid_candidate = {
            "event_type": "ACCIDENT",
            "event_subtype": "ROAD",
            "event_date_raw": None,
            "event_time_raw": None,
            "location": {
                "country_raw": None,
                "region_raw": None,
                "city_raw": None,
                "district_raw": None,
                "neighborhood_raw": None,
                "locality_raw": "Carrefour Nord",
            },
            "impact": {
                "death_count": None,
                "injured_count": 2,
                "missing_count": None,
                "displaced_count": None,
                "arrested_count": None,
                "kidnapped_count": None,
                "rescued_count": None,
            },
            "context_tags": ["ROAD_TRAFFIC"],
            "weapon_raw": None,
            "factual_summary": "Selon le message, un accident entre deux véhicules à Carrefour Nord a fait deux blessés.",
            "evidence": [
                {"field": "event_type", "quote": "Accident entre deux véhicules"},
                {"field": "event_subtype", "quote": "Accident entre deux véhicules"},
                {"field": "location.locality_raw", "quote": "Carrefour Nord"},
                {"field": "impact.injured_count", "quote": "Deux personnes blessées"},
                {"field": "context_tags", "quote": "entre deux véhicules"},
            ],
        }
        envelope_m2 = {
            "model": self.settings.extraction_model,
            "done": True,
            "response": json.dumps({"message_id": "2", "is_relevant": True, "events": [valid_candidate]}),
        }
        with patch.object(self.provider, "_call_ollama_generate", return_value=envelope_m2):
            res2 = extraction.process_next_extract_job(
                self.settings, self.queue, self.spec, self.provider, worker_id="w-ext", now=t0
            )
        self.assertEqual(res2["status"], "SUCCEEDED")
        self.assertEqual(len(res2["candidate_ids"]), 1)
        self.assertEqual(len(res2["validate_job_ids"]), 1)

        stored_cand = self.query(
            "SELECT extraction_json FROM staging.event_candidates WHERE candidate_id = %s",
            (res2["candidate_ids"][0],),
        )[0][0]
        self.assertEqual(stored_cand["location"]["locality_raw"], "Carrefour Nord")
        self.assertEqual(stored_cand["impact"]["injured_count"], 2)
        self.assertIsNone(stored_cand["impact"]["death_count"])
        self.assertTrue(all("start_offset" in e and "end_offset" in e for e in stored_cand["evidence"]))

        # 3. Message 3 : le modèle invente une citation absente -> rejeté par la validation applicative, job en RETRY_WAIT
        bad_candidate = dict(valid_candidate)
        bad_candidate["evidence"] = [{"field": "event_type", "quote": "Citation absente du message 3"}]
        envelope_m3_bad = {
            "model": self.settings.extraction_model,
            "done": True,
            "response": json.dumps({"message_id": "3", "is_relevant": True, "events": [bad_candidate]}),
        }
        with patch.object(self.provider, "_call_ollama_generate", return_value=envelope_m3_bad):
            res3 = extraction.process_next_extract_job(
                self.settings, self.queue, self.spec, self.provider, worker_id="w-ext", now=t0
            )
        self.assertEqual(res3["status"], "RETRY_WAIT")
        errors = self.query("SELECT error_code FROM audit.pipeline_errors ORDER BY error_id")
        self.assertEqual(errors, [("FABRICATED_EVIDENCE_QUOTE",)])


if __name__ == "__main__":
    unittest.main()
