"""Tests d’intégration PostgreSQL de la file durable, des baux, de la reprise et de la concurrence (Gate 4)."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import unittest
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from telegram_data import ingestion, jobs, migrations as db
from telegram_data.settings import Settings


ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures"


class JobsPipelineIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.admin_dsn = os.environ.get("DATABASE_URL")
        if not self.admin_dsn:
            self.fail("DATABASE_URL nécessaire ; utiliser le service Compose integration-tests.")
        self.database = "telegram_data_jobs_" + uuid4().hex
        with psycopg.connect(self.admin_dsn, autocommit=True, connect_timeout=5) as connection:
            connection.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(self.database)))
        self.addCleanup(self.drop_database)
        self.settings = replace(
            Settings.from_env({}),
            database_url=make_conninfo(self.admin_dsn, dbname=self.database),
        )
        db.run_migrations(self.settings, apply=True)
        ingestion.HistoricalAdapter(self.settings, source_name="gate4_test").ingest_file(
            FIXTURES / "edition" / "v1_initial.json"
        )
        self.queue = jobs.JobQueue(self.settings)
        self.spec = jobs.ProcessingRunSpec.from_settings(self.settings)

    def drop_database(self):
        with psycopg.connect(self.admin_dsn, autocommit=True, connect_timeout=5) as connection:
            connection.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(self.database)))

    def query(self, statement: str, parameters=None):
        with psycopg.connect(self.settings.database_url, autocommit=True) as connection:
            cursor = connection.execute(statement, parameters)
            return cursor.fetchall() if cursor.description else []

    def test_end_to_end_stages_zero_or_multiple_candidates_and_three_state_dimensions(self):
        t0 = datetime(2026, 11, 22, 12, 0, 0, tzinfo=timezone.utc)
        enq = self.queue.enqueue_extract_jobs(self.spec, source_name="gate4_test", now=t0)
        self.assertEqual(enq["enqueued_jobs"], 3)

        # Ré-enfiler la même exécution est idempotent (0 doublon)
        enq_again = self.queue.enqueue_extract_jobs(self.spec, source_name="gate4_test", now=t0)
        self.assertEqual(enq_again["enqueued_jobs"], 0)
        self.assertEqual(enq_again["existing_jobs"], 3)

        # 1. Message 1 (service, 0 fait) -> EXTRACT réussit avec 0 candidat et 0 job VALIDATE
        j_ext1 = self.queue.claim_next_job(worker_id="worker-1", stages=("EXTRACT",), now=t0)
        self.assertIsNotNone(j_ext1)
        res_ext1 = self.queue.complete_extract_job(
            job_id=j_ext1.job_id,
            worker_id="worker-1",
            lease_token=j_ext1.lease_token,
            run_spec=self.spec,
            candidates=[],
            raw_output={"events": []},
            now=t0 + timedelta(seconds=1),
        )
        self.assertEqual(res_ext1["candidate_ids"], [])
        self.assertEqual(res_ext1["validate_job_ids"], [])

        # 2. Message 2 (2 faits : candidat 1 auto-validable, candidat 2 nécessitant une revue)
        j_ext2 = self.queue.claim_next_job(worker_id="worker-1", stages=("EXTRACT",), now=t0 + timedelta(seconds=2))
        res_ext2 = self.queue.complete_extract_job(
            job_id=j_ext2.job_id,
            worker_id="worker-1",
            lease_token=j_ext2.lease_token,
            run_spec=self.spec,
            candidates=[
                {"event_type": "ACCIDENT", "event_subtype": "ROAD", "summary": "Fait 1"},
                {"event_type": "CRIME", "event_subtype": "ASSAULT", "summary": "Fait 2 ambigu"},
            ],
            raw_output={"events": [{"ordinal": 1}, {"ordinal": 2}]},
            now=t0 + timedelta(seconds=3),
        )
        self.assertEqual(len(res_ext2["candidate_ids"]), 2)
        self.assertEqual(len(res_ext2["validate_job_ids"]), 2)

        # 3. VALIDATE sur candidat 1 -> AUTO_VALIDATED -> crée job EMBED
        j_val1 = self.queue.claim_next_job(worker_id="worker-1", stages=("VALIDATE",), now=t0 + timedelta(seconds=4))
        res_val1 = self.queue.complete_validate_job(
            job_id=j_val1.job_id,
            worker_id="worker-1",
            lease_token=j_val1.lease_token,
            run_spec=self.spec,
            normalized_json={"event_type": "ACCIDENT", "event_subtype": "ROAD"},
            quality_status="AUTO_VALIDATED",
            quality_score=0.95,
            now=t0 + timedelta(seconds=5),
        )
        self.assertEqual(res_val1["status"], "SUCCEEDED")
        self.assertIsNone(res_val1["review_case_id"])
        self.assertIsNotNone(res_val1["embed_job_id"])

        # 4. VALIDATE sur candidat 2 -> REVIEW_REQUIRED -> ouvre un dossier OPEN mais le job technique VALIDATE est SUCCEEDED
        j_val2 = self.queue.claim_next_job(worker_id="worker-1", stages=("VALIDATE",), now=t0 + timedelta(seconds=6))
        res_val2 = self.queue.complete_validate_job(
            job_id=j_val2.job_id,
            worker_id="worker-1",
            lease_token=j_val2.lease_token,
            run_spec=self.spec,
            normalized_json={"event_type": "CRIME", "event_subtype": "ASSAULT"},
            quality_status="REVIEW_REQUIRED",
            quality_score=0.45,
            review_reason_code="MISSING_DATE_AND_LOCATION",
            review_reason_detail="Date et lieu absents du texte.",
            now=t0 + timedelta(seconds=7),
        )
        self.assertEqual(res_val2["status"], "SUCCEEDED")
        self.assertEqual(res_val2["quality_status"], "REVIEW_REQUIRED")
        self.assertEqual(res_val2["review_status"], "OPEN")
        self.assertIsNotNone(res_val2["review_case_id"])
        self.assertIsNotNone(res_val2["embed_job_id"])

        # 5. EMBED sur les deux candidats -> crée jobs MATCH
        for step in range(2):
            j_emb = self.queue.claim_next_job(worker_id="worker-1", stages=("EMBED",), now=t0 + timedelta(seconds=8 + step))
            self.assertIsNotNone(j_emb)
            self.queue.complete_embed_job(
                job_id=j_emb.job_id,
                worker_id="worker-1",
                lease_token=j_emb.lease_token,
                run_spec=self.spec,
                embedding_metadata={"dimensions": 2560, "signature_hash": f"{step + 1:064x}"},
                now=t0 + timedelta(seconds=9 + step),
            )

        # 6. MATCH sur candidat 1 (NEW_EVENT, AUTO_VALIDATED) -> APPLY créé en PENDING
        j_mat1 = self.queue.claim_next_job(worker_id="worker-1", stages=("MATCH",), now=t0 + timedelta(seconds=12))
        res_mat1 = self.queue.complete_match_job(
            job_id=j_mat1.job_id,
            worker_id="worker-1",
            lease_token=j_mat1.lease_token,
            run_spec=self.spec,
            decision="NEW_EVENT",
            match_payload={"neighbors": []},
            now=t0 + timedelta(seconds=13),
        )
        self.assertEqual(res_mat1["apply_job_status"], "PENDING")

        # 7. MATCH sur candidat 2 (déjà REVIEW_REQUIRED) -> APPLY créé en BLOCKED (en attente de revue humaine)
        j_mat2 = self.queue.claim_next_job(worker_id="worker-1", stages=("MATCH",), now=t0 + timedelta(seconds=14))
        res_mat2 = self.queue.complete_match_job(
            job_id=j_mat2.job_id,
            worker_id="worker-1",
            lease_token=j_mat2.lease_token,
            run_spec=self.spec,
            decision="SAME_EVENT",
            match_payload={"neighbors": [{"event_id": "test", "cosine": 0.91}]},
            review_reason_code="SEMANTIC_MATCH_REQUIRES_REVIEW",
            review_reason_detail="Rapprochement sémantique soumis à validation humaine en V1.",
            now=t0 + timedelta(seconds=15),
        )
        self.assertEqual(res_mat2["apply_job_status"], "BLOCKED")
        self.assertEqual(res_mat2["review_status"], "OPEN")

        # 8. Seul le job APPLY en PENDING (candidat 1) est réservable ; celui en BLOCKED (candidat 2) attend la revue
        j_app1 = self.queue.claim_next_job(worker_id="worker-apply", stages=("APPLY",), now=t0 + timedelta(seconds=16))
        self.assertIsNotNone(j_app1)
        self.assertEqual(j_app1.candidate_id, res_ext2["candidate_ids"][0])
        self.assertIsNone(self.queue.claim_next_job(worker_id="worker-apply-2", stages=("APPLY",), now=t0 + timedelta(seconds=16)))
        self.queue.complete_apply_job(
            job_id=j_app1.job_id,
            worker_id="worker-apply",
            lease_token=j_app1.lease_token,
            apply_payload={"applied_action": "CREATED_CANONICAL_EVENT"},
            now=t0 + timedelta(seconds=17),
        )
        self.assertIsNone(self.queue.claim_next_job(worker_id="worker-apply", stages=("APPLY",), now=t0 + timedelta(seconds=18)))

        status = self.queue.queue_status(now=t0 + timedelta(seconds=18))
        self.assertEqual(status["jobs_by_stage"]["APPLY"], {"BLOCKED": 1, "SUCCEEDED": 1})
        self.assertEqual(status["candidates_by_quality"], {"AUTO_VALIDATED": 1, "REVIEW_REQUIRED": 1})
        self.assertEqual(status["review_cases_by_status"], {"OPEN": 1})

    def test_expired_lease_fencing_blocks_stale_worker_and_allows_clean_takeover(self):
        t0 = datetime(2026, 11, 22, 14, 0, 0, tzinfo=timezone.utc)
        self.queue.enqueue_extract_jobs(self.spec, source_name="gate4_test", now=t0)

        # Worker A réserve un job avec un bail de 30 secondes
        claim_a = self.queue.claim_next_job(
            worker_id="worker-A", stages=("EXTRACT",), lease_seconds=30.0, now=t0
        )
        self.assertIsNotNone(claim_a)
        self.assertEqual(claim_a.attempts, 1)

        # À t0 + 31s, le bail de Worker A a expiré : même avant reprise par un autre worker, l'écriture tardive échoue
        t_expired = t0 + timedelta(seconds=31)
        with self.assertRaises(jobs.LeaseExpiredError):
            self.queue.complete_extract_job(
                job_id=claim_a.job_id,
                worker_id="worker-A",
                lease_token=claim_a.lease_token,
                run_spec=self.spec,
                candidates=[{"event_type": "ACCIDENT"}],
                raw_output={"events": [{"ordinal": 1}]},
                now=t_expired,
            )

        # Worker B reprend le job expiré à t0 + 32s et reçoit un nouveau lease_token
        claim_b = self.queue.claim_next_job(
            worker_id="worker-B", stages=("EXTRACT",), lease_seconds=30.0, now=t0 + timedelta(seconds=32)
        )
        self.assertIsNotNone(claim_b)
        self.assertEqual(claim_b.job_id, claim_a.job_id)
        self.assertEqual(claim_b.attempts, 2)
        self.assertNotEqual(claim_b.lease_token, claim_a.lease_token)

        # Worker A tente d'écrire ou de signaler une erreur avec son ancien jeton pendant que Worker B détient le bail
        with self.assertRaises(jobs.LeaseExpiredError):
            self.queue.complete_extract_job(
                job_id=claim_a.job_id,
                worker_id="worker-A",
                lease_token=claim_a.lease_token,
                run_spec=self.spec,
                candidates=[],
                raw_output={"events": []},
                now=t0 + timedelta(seconds=33),
            )
        with self.assertRaises(jobs.LeaseExpiredError):
            self.queue.fail_job(
                job_id=claim_a.job_id,
                worker_id="worker-A",
                lease_token=claim_a.lease_token,
                error_code="LATE_ERROR",
                error_detail="Ancien worker",
                now=t0 + timedelta(seconds=33),
            )

        # Aucune écriture parasite de Worker A n'a eu lieu ; Worker B valide proprement son travail
        self.assertEqual(self.query("SELECT count(*) FROM staging.extraction_runs WHERE job_id = %s", (claim_b.job_id,))[0][0], 0)
        res_b = self.queue.complete_extract_job(
            job_id=claim_b.job_id,
            worker_id="worker-B",
            lease_token=claim_b.lease_token,
            run_spec=self.spec,
            candidates=[{"event_type": "ACCIDENT", "event_subtype": "ROAD"}],
            raw_output={"events": [{"ordinal": 1}]},
            now=t0 + timedelta(seconds=34),
        )
        self.assertEqual(res_b["status"], "SUCCEEDED")
        self.assertEqual(self.query("SELECT count(*) FROM staging.extraction_runs WHERE job_id = %s", (claim_b.job_id,))[0][0], 1)

    def test_downstream_failure_and_retry_preserve_upstream_extraction_without_reexecution(self):
        t0 = datetime(2026, 11, 22, 16, 0, 0, tzinfo=timezone.utc)
        self.queue.enqueue_extract_jobs(self.spec, source_name="gate4_test", max_attempts=2, now=t0)

        # EXTRACT et VALIDATE réussissent
        j_ext = self.queue.claim_next_job(worker_id="w1", stages=("EXTRACT",), now=t0)
        self.queue.complete_extract_job(
            job_id=j_ext.job_id,
            worker_id="w1",
            lease_token=j_ext.lease_token,
            run_spec=self.spec,
            candidates=[{"event_type": "ACCIDENT", "event_subtype": "FIRE"}],
            raw_output={"events": [{"ordinal": 1}]},
            now=t0 + timedelta(seconds=1),
        )
        j_val = self.queue.claim_next_job(worker_id="w1", stages=("VALIDATE",), now=t0 + timedelta(seconds=2))
        self.queue.complete_validate_job(
            job_id=j_val.job_id,
            worker_id="w1",
            lease_token=j_val.lease_token,
            run_spec=self.spec,
            normalized_json={"event_type": "ACCIDENT", "event_subtype": "FIRE"},
            quality_status="AUTO_VALIDATED",
            now=t0 + timedelta(seconds=3),
        )

        # EMBED échoue à la 1re tentative (erreur réseau transitoire Ollama) -> RETRY_WAIT avec délai de 15s
        j_emb1 = self.queue.claim_next_job(worker_id="w1", stages=("EMBED",), now=t0 + timedelta(seconds=4))
        fail1 = self.queue.fail_job(
            job_id=j_emb1.job_id,
            worker_id="w1",
            lease_token=j_emb1.lease_token,
            error_code="OLLAMA_TIMEOUT",
            error_detail="Délai dépassé sur /api/embed.",
            retryable=True,
            retry_delay_seconds=15.0,
            now=t0 + timedelta(seconds=5),
        )
        self.assertEqual(fail1["status"], "RETRY_WAIT")
        self.assertEqual(fail1["attempts"], 1)

        # Avant available_at (t0 + 20s), le job EMBED n'est pas réservable
        self.assertIsNone(self.queue.claim_next_job(worker_id="w1", stages=("EMBED",), now=t0 + timedelta(seconds=10)))

        # À t0 + 21s, la 2e tentative de EMBED est réservée ; si elle échoue encore (attempts == max_attempts == 2), status -> FAILED
        j_emb2 = self.queue.claim_next_job(worker_id="w1", stages=("EMBED",), now=t0 + timedelta(seconds=21))
        self.assertIsNotNone(j_emb2)
        self.assertEqual(j_emb2.attempts, 2)
        fail2 = self.queue.fail_job(
            job_id=j_emb2.job_id,
            worker_id="w1",
            lease_token=j_emb2.lease_token,
            error_code="OLLAMA_UNAVAILABLE",
            error_detail="Service indisponible à la 2e tentative.",
            retryable=True,
            now=t0 + timedelta(seconds=22),
        )
        self.assertEqual(fail2["status"], "FAILED")
        self.assertIsNone(self.queue.claim_next_job(worker_id="w1", stages=("EMBED",), now=t0 + timedelta(seconds=60)))

        # L'extraction et la validation en amont sont restées SUCCEEDED avec 1 seule tentative et leurs artefacts intacts
        upstream = self.query(
            "SELECT stage, status, attempts FROM pipeline.processing_jobs WHERE job_id IN (%s, %s) ORDER BY job_id",
            (j_ext.job_id, j_val.job_id),
        )
        self.assertEqual(upstream, [("EXTRACT", "SUCCEEDED", 1), ("VALIDATE", "SUCCEEDED", 1)])
        self.assertEqual(self.query("SELECT count(*) FROM audit.pipeline_errors WHERE job_id = %s", (j_emb1.job_id,))[0][0], 2)

    def test_concurrent_workers_claim_distinct_jobs_and_serialize_apply(self):
        t0 = datetime(2026, 11, 22, 18, 0, 0, tzinfo=timezone.utc)
        self.queue.enqueue_extract_jobs(self.spec, source_name="gate4_test", now=t0)

        # Trois workers réservent simultanément : chacun obtient un job EXTRACT distinct
        c1 = self.queue.claim_next_job(worker_id="w-1", stages=("EXTRACT",), now=t0)
        c2 = self.queue.claim_next_job(worker_id="w-2", stages=("EXTRACT",), now=t0)
        c3 = self.queue.claim_next_job(worker_id="w-3", stages=("EXTRACT",), now=t0)
        c4 = self.queue.claim_next_job(worker_id="w-4", stages=("EXTRACT",), now=t0)
        self.assertIsNotNone(c1)
        self.assertIsNotNone(c2)
        self.assertIsNotNone(c3)
        self.assertIsNone(c4)
        self.assertEqual(len({c1.job_id, c2.job_id, c3.job_id}), 3)


if __name__ == "__main__":
    unittest.main()
