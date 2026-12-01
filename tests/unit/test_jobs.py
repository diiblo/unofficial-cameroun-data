"""Contrôles unitaires de la file durable, des clés d’idempotence et de la CLI jobs (Gate 4)."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))
try:
    from telegram_data.cli import main
    from telegram_data import extraction, jobs, migrations as db
    from telegram_data.settings import Settings
finally:
    sys.path.pop(0)


class JobsUnitTests(unittest.TestCase):
    def test_migration_0003_is_packaged_and_defines_pipeline_and_staging_tables(self):
        catalog = db.load_migrations()
        self.assertGreaterEqual(len(catalog), 3)
        self.assertEqual(catalog[2].name, "0003_jobs_pipeline.sql")
        sql_text = catalog[2].content.decode("utf-8")
        for expected in (
            "CREATE TABLE audit.processing_runs",
            "CREATE TABLE pipeline.processing_jobs",
            "CREATE TABLE pipeline.stage_artifacts",
            "CREATE TABLE staging.extraction_runs",
            "CREATE TABLE staging.event_candidates",
            "CREATE TABLE staging.review_cases",
            "CREATE TABLE audit.pipeline_errors",
        ):
            self.assertIn(expected, sql_text)

    def test_processing_run_spec_fingerprint_is_deterministic_and_sensitive_to_versions(self):
        settings = Settings.from_env({})
        spec1 = jobs.ProcessingRunSpec.from_settings(settings)
        spec2 = jobs.ProcessingRunSpec.from_settings(settings)
        self.assertEqual(spec1.run_fingerprint, spec2.run_fingerprint)
        self.assertEqual(spec1.processing_run_id, spec2.processing_run_id)
        self.assertEqual(spec1.prompt_version, extraction.PROMPT_VERSION)

        spec_new_prompt = jobs.ProcessingRunSpec.from_settings(settings, prompt_version="extract-v4")
        self.assertNotEqual(spec1.run_fingerprint, spec_new_prompt.run_fingerprint)
        self.assertNotEqual(spec1.processing_run_id, spec_new_prompt.processing_run_id)

        with self.assertRaises(jobs.JobError):
            jobs.ProcessingRunSpec.from_settings(settings, prompt_version="   ")

    def test_stage_fingerprints_and_job_keys_validate_inputs(self):
        spec = jobs.ProcessingRunSpec.from_settings(Settings.from_env({}))
        rev_hash = "a" * 64
        ext_fp = jobs.extract_input_fingerprint(rev_hash, spec)
        self.assertEqual(len(ext_fp), 64)
        key1 = jobs.compute_job_key("EXTRACT", "SOURCE_MESSAGE", 1, spec.processing_run_id, ext_fp)
        key2 = jobs.compute_job_key("EXTRACT", "SOURCE_MESSAGE", 1, spec.processing_run_id, ext_fp)
        self.assertEqual(key1, key2)

        val_fp = jobs.validate_input_fingerprint("b" * 64, spec)
        emb_fp = jobs.embed_input_fingerprint("c" * 64, spec, signature_version="sig-v1")
        emb_fp_v2 = jobs.embed_input_fingerprint("c" * 64, spec, signature_version="sig-v2")
        self.assertNotEqual(emb_fp, emb_fp_v2)
        match_fp = jobs.match_input_fingerprint(emb_fp, spec)
        apply_fp = jobs.apply_input_fingerprint(match_fp, spec)
        for fp in (val_fp, emb_fp, match_fp, apply_fp):
            self.assertEqual(len(fp), 64)

        for bad_args in (
            ("UNKNOWN", "SOURCE_MESSAGE", 1, spec.processing_run_id, ext_fp),
            ("EXTRACT", "UNKNOWN", 1, spec.processing_run_id, ext_fp),
            ("EXTRACT", "SOURCE_MESSAGE", 0, spec.processing_run_id, ext_fp),
            ("EXTRACT", "SOURCE_MESSAGE", True, spec.processing_run_id, ext_fp),
            ("EXTRACT", "SOURCE_MESSAGE", 1, spec.processing_run_id, "not-a-sha256"),
        ):
            with self.assertRaises(jobs.JobError):
                jobs.compute_job_key(*bad_args)

    def test_ensure_utc_rejects_naive_datetime(self):
        with self.assertRaises(jobs.JobError):
            jobs.ensure_utc(datetime(2026, 11, 22, 12, 0, 0))
        aware = jobs.ensure_utc(datetime(2026, 11, 22, 12, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(aware.tzinfo, timezone.utc)

    def test_cli_jobs_status_validates_config_and_protects_secrets(self):
        with patch.dict("os.environ", {}, clear=True), redirect_stderr(StringIO()):
            self.assertEqual(main(["jobs", "status"]), 2)

        env = {"DATABASE_URL": "postgresql://telegram:secret-canary@db:5432/telegram_data"}
        sample_status = {
            "status": "OK",
            "processing_runs": 1,
            "jobs_by_stage": {stage: {} for stage in jobs.STAGES},
            "stale_lease_count": 0,
            "candidates_by_quality": {},
            "review_cases_by_status": {},
            "pipeline_error_count": 0,
        }
        stdout = StringIO()
        with patch.dict("os.environ", env, clear=True), \
                patch.object(jobs.JobQueue, "queue_status", return_value=sample_status), \
                redirect_stdout(stdout):
            self.assertEqual(main(["jobs", "status", "--json"]), 0)
        self.assertEqual(json.loads(stdout.getvalue())["status"], "OK")

        stdout = StringIO()
        with patch.dict("os.environ", env, clear=True), \
                patch.object(jobs.JobQueue, "queue_status",
                             side_effect=jobs.JobError("Échec PostgreSQL dans la file de jobs.")), \
                redirect_stdout(stdout):
            self.assertEqual(main(["jobs", "status", "--json"]), 1)
        self.assertNotIn("secret-canary", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
