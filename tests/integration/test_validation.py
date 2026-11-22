"""Tests d’intégration PostgreSQL de l’étape VALIDATE avec JobQueue (Gate 6)."""

from dataclasses import replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from telegram_data import extraction, ingestion, jobs, migrations as db, validation
from telegram_data.settings import Settings


class ValidationPipelineIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.admin_dsn = os.environ.get("DATABASE_URL")
        if not self.admin_dsn:
            self.fail("DATABASE_URL nécessaire ; utiliser le service Compose integration-tests.")
        self.database = "telegram_data_validate_" + uuid4().hex
        with psycopg.connect(self.admin_dsn, autocommit=True, connect_timeout=5) as connection:
            connection.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(self.database)))
        self.addCleanup(self.drop_database)
        self.settings = replace(
            Settings.from_env({}),
            database_url=make_conninfo(self.admin_dsn, dbname=self.database),
        )
        db.run_migrations(self.settings, apply=True)
        self.queue = jobs.JobQueue(self.settings)
        self.spec = jobs.ProcessingRunSpec.from_settings(self.settings)

    def drop_database(self):
        with psycopg.connect(self.admin_dsn, autocommit=True, connect_timeout=5) as connection:
            connection.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(self.database)))

    def query(self, statement: str, parameters=None):
        with psycopg.connect(self.settings.database_url, autocommit=True) as connection:
            cursor = connection.execute(statement, parameters)
            return cursor.fetchall() if cursor.description else []

    def test_validate_worker_routes_auto_validated_review_required_and_rejected_candidates(self):
        with tempfile.TemporaryDirectory() as directory:
            export_path = Path(directory) / "gate6_export.json"
            text = (
                "Un accident de la route à Yaoundé ce matin a fait 2 morts. "
                "Par ailleurs, un incendie à Carrefour Nord a fait plusieurs blessés."
            )
            payload = {
                "name": "Canal Gate 6",
                "type": "public_channel",
                "id": 906000111,
                "messages": [
                    {
                        "id": 1,
                        "type": "message",
                        "date": "2026-01-10T11:00:00",
                        "date_unixtime": "1768039200",
                        "text": text,
                    }
                ],
            }
            export_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            ingestion.HistoricalAdapter(self.settings, source_name="gate6_src").ingest_file(export_path)

        t0 = datetime(2026, 1, 10, 12, 0, 0, tzinfo=timezone.utc)
        self.queue.enqueue_extract_jobs(self.spec, source_name="gate6_src", now=t0)
        claimed_ext = self.queue.claim_next_job(worker_id="w-ext", stages=("EXTRACT",), now=t0)

        # Candidat 1 : date et ville résolues -> AUTO_VALIDATED
        cand1 = {
            "event_type": "ACCIDENT",
            "event_subtype": "ROAD",
            "event_date_raw": "ce matin",
            "event_time_raw": None,
            "location": {**{k: None for k in extraction.LOCATION_FIELDS}, "city_raw": "Yaoundé"},
            "impact": {**{k: None for k in extraction.IMPACT_FIELDS}, "death_count": 2},
            "context_tags": ["ROAD_TRAFFIC"],
            "weapon_raw": None,
            "factual_summary": "Accident à Yaoundé avec deux morts.",
            "evidence": [
                {"field": "event_type", "quote": "accident de la route"},
                {"field": "event_date_raw", "quote": "ce matin"},
                {"field": "location.city_raw", "quote": "Yaoundé"},
                {"field": "impact.death_count", "quote": "2 morts"},
            ],
        }
        # Candidat 2 : localité hors référentiel + pluralité non chiffrée -> REVIEW_REQUIRED
        cand2 = {
            "event_type": "ACCIDENT",
            "event_subtype": "FIRE",
            "event_date_raw": None,
            "event_time_raw": None,
            "location": {**{k: None for k in extraction.LOCATION_FIELDS}, "locality_raw": "Carrefour Nord"},
            "impact": {**{k: None for k in extraction.IMPACT_FIELDS}, "injured_count": 3},
            "context_tags": [],
            "weapon_raw": None,
            "factual_summary": "Incendie à Carrefour Nord avec plusieurs blessés.",
            "evidence": [
                {"field": "event_type", "quote": "incendie"},
                {"field": "location.locality_raw", "quote": "Carrefour Nord"},
                {"field": "impact.injured_count", "quote": "plusieurs blessés"},
            ],
        }
        # Candidat 3 : citation inventée -> REJECTED à l'étape VALIDATE
        cand3 = {
            "event_type": "CRIME",
            "event_subtype": "ROBBERY",
            "event_date_raw": None,
            "event_time_raw": None,
            "location": {k: None for k in extraction.LOCATION_FIELDS},
            "impact": {k: None for k in extraction.IMPACT_FIELDS},
            "context_tags": [],
            "weapon_raw": None,
            "factual_summary": "Fait invalide.",
            "evidence": [{"field": "event_type", "quote": "citation absente du texte"}],
        }

        self.queue.complete_extract_job(
            job_id=claimed_ext.job_id,
            worker_id="w-ext",
            lease_token=claimed_ext.lease_token,
            run_spec=self.spec,
            candidates=[cand1, cand2, cand3],
            raw_output={"events": [cand1, cand2, cand3]},
            now=t0,
        )

        # Exécuter VALIDATE sur les 3 candidats
        r_val1 = validation.process_next_validate_job(self.settings, self.queue, self.spec, worker_id="w-val", now=t0)
        r_val2 = validation.process_next_validate_job(self.settings, self.queue, self.spec, worker_id="w-val", now=t0)
        r_val3 = validation.process_next_validate_job(self.settings, self.queue, self.spec, worker_id="w-val", now=t0)
        self.assertIsNone(validation.process_next_validate_job(self.settings, self.queue, self.spec, worker_id="w-val", now=t0))

        self.assertEqual(r_val1["quality_status"], "AUTO_VALIDATED")
        self.assertIsNotNone(r_val1["embed_job_id"])
        self.assertIsNone(r_val1["review_case_id"])

        self.assertEqual(r_val2["quality_status"], "REVIEW_REQUIRED")
        self.assertIsNotNone(r_val2["embed_job_id"])
        self.assertIsNotNone(r_val2["review_case_id"])

        self.assertEqual(r_val3["quality_status"], "REJECTED")
        self.assertIsNone(r_val3["embed_job_id"])
        self.assertIsNone(r_val3["review_case_id"])

        status = self.queue.queue_status(now=t0)
        self.assertEqual(status["jobs_by_stage"]["VALIDATE"], {"SUCCEEDED": 3})
        self.assertEqual(status["jobs_by_stage"]["EMBED"], {"PENDING": 2})
        self.assertEqual(
            status["candidates_by_quality"],
            {"AUTO_VALIDATED": 1, "REJECTED": 1, "REVIEW_REQUIRED": 1},
        )
        self.assertEqual(status["review_cases_by_status"], {"OPEN": 1})


if __name__ == "__main__":
    unittest.main()
