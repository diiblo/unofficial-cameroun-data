"""Parcours de revue réels sur bases jetables et textes entièrement synthétiques."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from telegram_data.embeddings import EmbeddingRepository, build_candidate_signature
from telegram_data.extraction import IMPACT_FIELDS
from telegram_data.ingestion import HistoricalAdapter
from telegram_data.jobs import JobQueue, ProcessingRunSpec, LeaseExpiredError
from telegram_data.matching import process_next_match_job
from telegram_data.migrations import run_migrations
from telegram_data.review import ReviewRepository, ReviewConflict, ReviewError
from telegram_data.settings import Settings


class ReviewFixture(unittest.TestCase):
    migration_catalog = None

    def setUp(self):
        self.admin = os.environ["DATABASE_URL"]
        self.database = "telegram_data_review_" + uuid4().hex
        with psycopg.connect(self.admin,autocommit=True) as connection:
            connection.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(self.database)))
        self.addCleanup(self.cleanup_database)
        self.settings = replace(Settings.from_env({}),database_url=make_conninfo(self.admin,dbname=self.database))
        run_migrations(self.settings,apply=True,migrations=self.migration_catalog)
        self.queue, self.review = JobQueue(self.settings), ReviewRepository(self.settings)
        self.run = ProcessingRunSpec.from_settings(self.settings)
        self.embeddings = EmbeddingRepository(self.settings)
        self.embedding_spec = self.embeddings.ensure_embedding_spec(model_id="synthetic-model",model_digest="sha256:"+"a"*64,
                                                                    dimensions=4,signature_version="sig-v1")
        self.counter = 0

    def cleanup_database(self):
        with psycopg.connect(self.admin,autocommit=True) as connection:
            connection.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(self.database)))

    def query(self, query, params=None):
        with psycopg.connect(self.settings.database_url,autocommit=True) as connection:
            result = connection.execute(query,params)
            return result.fetchall() if result.description else []

    def candidate(self, deaths, *, city="Douala", neighborhood=None, injured=None, match=True):
        self.counter += 1
        place = city + (f", quartier {neighborhood}" if neighborhood else "")
        text = f"Le 10 mars 2026 à {place}, un accident de bus a fait {deaths} morts"
        text += f" et {injured} blessés." if injured is not None else "."
        evidence = []
        for field,quote in (("event_type","accident de bus"),("event_date_raw","10 mars 2026"),
                            ("location.city_raw",city),("impact.death_count",f"{deaths} morts")):
            start = text.index(quote)
            evidence.append(dict(field=field,quote=quote,start_offset=start,end_offset=start+len(quote)))
        if injured is not None:
            quote = f"{injured} blessés"
            start = text.index(quote)
            evidence.append(dict(field="impact.injured_count",quote=quote,start_offset=start,end_offset=start+len(quote)))
        if neighborhood:
            start = text.index(neighborhood)
            evidence.append(dict(field="location.neighborhood_raw",quote=neighborhood,start_offset=start,end_offset=start+len(neighborhood)))
        normalized = dict(event_type="ACCIDENT",event_subtype="ROAD",event_date="2026-03-10",event_time=None,
            temporal_precision="DAY",event_date_raw="10 mars 2026",event_time_raw=None,
            location=dict(country="Cameroun",region="Littoral",city=city,neighborhood=neighborhood,
                          location_precision="NEIGHBORHOOD" if neighborhood else "CITY",geo_ref_version="geo-v1"),
            impact={key:deaths if key=="death_count" else injured if key=="injured_count" else None for key in IMPACT_FIELDS},context_tags=[],weapon_raw=None,
            factual_summary=f"Accident de bus à {city} faisant {deaths} morts.",evidence=evidence,
            clean_text_hash=sha256(text.encode()).hexdigest())
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"synthetic.json"
            path.write_text(json.dumps(dict(id=991144,name="Synthetic Review",type="public_channel",messages=[
                dict(id=self.counter,type="message",date="2026-03-10T10:00:00",date_unixtime="1773136800",text=text)])))
            HistoricalAdapter(self.settings,source_name="synthetic_review").ingest_file(path)
        self.queue.enqueue_extract_jobs(self.run,source_name="synthetic_review")
        claim = self.queue.claim_next_job(worker_id="test",stages=("EXTRACT",))
        self.queue.complete_extract_job(job_id=claim.job_id,worker_id="test",lease_token=claim.lease_token,
            run_spec=self.run,candidates=[normalized],raw_output={"events":[normalized]})
        claim = self.queue.claim_next_job(worker_id="test",stages=("VALIDATE",))
        candidate_id = claim.candidate_id
        self.queue.complete_validate_job(job_id=claim.job_id,worker_id="test",lease_token=claim.lease_token,
            run_spec=self.run,normalized_json=normalized,quality_status="AUTO_VALIDATED")
        claim = self.queue.claim_next_job(worker_id="test",stages=("EMBED",))
        metadata = self.embeddings.store_candidate_embedding(candidate_id=candidate_id,
            processing_run_id=claim.processing_run_id,spec=self.embedding_spec,signature=build_candidate_signature(normalized),
            vector=[1,0,0,0])
        self.queue.complete_embed_job(job_id=claim.job_id,worker_id="test",lease_token=claim.lease_token,
                                      run_spec=self.run,embedding_metadata=metadata)
        if not match:
            return candidate_id
        result = process_next_match_job(self.settings,self.queue,self.run)
        self.assertEqual(result["status"],"SUCCEEDED")
        self.assertEqual(result["apply_job_status"],"BLOCKED")
        return self.review.show_case(result["review_case_id"])

    def decide(self, case, action, **kwargs):
        return self.review.decide(case["review_case_id"],action=action,operator_id="synthetic-reviewer",
            reason="Décision de test synthétique.",expected_version=case["case_version"],**kwargs)


class ReviewIntegrationTests(ReviewFixture):
    def test_create_link_and_accept_two_then_three_without_summing(self):
        first = self.candidate(2,injured=7)
        self.assertEqual(first["proposal"]["decision"],"NEW_EVENT")
        self.assertEqual(self.query("SELECT count(*) FROM core.events"),[(0,)])
        event_id = self.decide(first,"CREATE_EVENT")["event_id"]
        second = self.candidate(3)
        self.assertEqual(second["proposal"]["decision"],"UPDATE_PROPOSED")
        self.assertEqual(self.query("SELECT death_count,injured_count,rescued_count FROM core.event_impacts"),[(2,7,None)])
        self.decide(second,"ACCEPT_UPDATE",event_id=event_id,expected_event_revision=1)
        self.assertEqual(self.query("SELECT death_count,injured_count,rescued_count FROM core.event_impacts"),[(3,7,None)])
        self.assertEqual(self.query("SELECT revision_no,after_json->'impact'->>'death_count' FROM core.event_revisions ORDER BY revision_no"),
                         [(1,"2"),(2,"3")])
        third = self.candidate(3)
        self.assertEqual(third["proposal"]["decision"],"SAME_EVENT")
        self.decide(third,"LINK_EXISTING",event_id=event_id,expected_event_revision=2)
        self.assertEqual(self.query("SELECT count(*) FROM core.event_mentions"),[(3,)])
        self.assertEqual(self.query("SELECT count(*) FROM core.event_revisions"),[(2,)])
        self.assertEqual(self.query("SELECT count(*) FROM core.event_embeddings WHERE is_current"),[(1,)])
        self.assertEqual(self.query("SELECT status FROM pipeline.processing_jobs WHERE stage='APPLY'"),[("SUCCEEDED",)]*3)
        self.assertEqual(len(self.review.show_event(event_id)["revisions"]),2)
        for table in ("audit.review_actions","audit.match_decisions","core.event_revisions","core.event_observations"):
            with self.assertRaises(psycopg.Error) as error:
                self.query(f"DELETE FROM {table}")
            self.assertEqual(error.exception.sqlstate,"55000")

    def test_contradiction_is_observed_without_replacing_the_accepted_impact(self):
        event_id = self.decide(self.candidate(2),"CREATE_EVENT")["event_id"]
        case = self.candidate(1)
        self.decide(case,"LINK_EXISTING",event_id=event_id,expected_event_revision=1)
        self.assertEqual(self.query("SELECT death_count FROM core.event_impacts"),[(2,)])
        values = self.query("SELECT value_json FROM core.event_observations WHERE field='impact.death_count' ORDER BY observation_id")
        self.assertEqual(values,[(2,),(1,)])

    def test_identical_vectors_for_distinct_neighborhoods_keep_two_events_and_valid_revision_links(self):
        first_id = self.decide(self.candidate(2,neighborhood="Akwa"),"CREATE_EVENT")["event_id"]
        second = self.candidate(2,neighborhood="Makepe Missoke")
        self.assertEqual(second["proposal"]["decision"],"NEW_EVENT")
        self.assertIn("NEIGHBORHOOD_CONFLICT",second["proposal"]["neighbors"][0]["blockers"])
        second_id = self.decide(second,"CREATE_EVENT")["event_id"]
        self.assertNotEqual(first_id,second_id)
        with self.assertRaises(psycopg.Error) as error:
            self.query("UPDATE core.events SET current_revision_id=(SELECT current_revision_id FROM core.events WHERE event_id=%s) "
                       "WHERE event_id=%s",(second_id,first_id))
        self.assertEqual(error.exception.sqlstate,"23503")
        self.assertEqual(self.query("SELECT count(*) FROM core.events"),[(2,)])

    def test_defer_reject_and_required_identity_leave_no_canonical_event(self):
        case = self.candidate(2)
        for identity,reason in (("","test"),("test"," ")):
            with self.assertRaises(ReviewError):
                self.review.decide(case["review_case_id"],action="CREATE_EVENT",operator_id=identity,reason=reason,expected_version=1)
        self.decide(case,"DEFER")
        with self.assertRaises(ReviewConflict):
            self.decide(case,"CREATE_EVENT")
        case = self.review.show_case(case["review_case_id"])
        self.assertEqual(case["status"],"OPEN")
        self.decide(case,"REJECT_CANDIDATE")
        self.assertEqual(self.query("SELECT count(*) FROM core.events"),[(0,)])
        self.assertEqual(self.query("SELECT quality_status FROM staging.event_candidates"),[("REJECTED",)])
        self.assertEqual(len(self.review.show_case(case["review_case_id"])["actions"]),2)

    def test_concurrent_decisions_and_obsolete_event_revision_conflict(self):
        case = self.candidate(2)
        def decide():
            try:
                return self.decide(case,"CREATE_EVENT")["event_id"]
            except ReviewConflict:
                return "CONFLICT"
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _:decide(),range(2)))
        self.assertEqual(results.count("CONFLICT"),1)
        event_id = next(result for result in results if result != "CONFLICT")
        one, two = self.candidate(3), self.candidate(4)
        self.decide(one,"ACCEPT_UPDATE",event_id=event_id,expected_event_revision=1)
        with self.assertRaises(ReviewConflict):
            self.decide(two,"ACCEPT_UPDATE",event_id=event_id,expected_event_revision=1)
        self.assertEqual(self.query("SELECT death_count FROM core.event_impacts"),[(3,)])
        self.assertEqual(self.review.show_case(two["review_case_id"])["status"],"OPEN")

    def test_application_failure_rolls_back_every_write(self):
        case = self.candidate(2)
        with patch.object(ReviewRepository,"_finish_apply",side_effect=ReviewError("Échec synthétique.")):
            with self.assertRaises(ReviewError):
                self.decide(case,"CREATE_EVENT")
        for table in ("core.events","core.event_mentions","core.event_observations","core.event_revisions","audit.review_actions"):
            self.assertEqual(self.query(f"SELECT count(*) FROM {table}"),[(0,)])
        self.assertEqual(self.review.show_case(case["review_case_id"])["status"],"OPEN")
        self.decide(case,"CREATE_EVENT")

    def test_candidate_drift_and_expired_matching_worker_are_rejected(self):
        case = self.candidate(2)
        self.query("UPDATE staging.event_candidates SET normalized_json=jsonb_set(normalized_json,'{factual_summary}', '\"changed\"') "
                   "WHERE candidate_id=%s", (case["candidate_id"],))
        with self.assertRaises(ReviewConflict):
            self.decide(case,"CREATE_EVENT")
        self.candidate(3,match=False)
        from datetime import datetime,timezone,timedelta
        now = datetime.now(timezone.utc)
        claim = self.queue.claim_next_job(worker_id="stale",stages=("MATCH",),lease_seconds=1,now=now)
        with self.assertRaises(LeaseExpiredError):
            self.queue.complete_match_job(job_id=claim.job_id,worker_id="stale",lease_token=claim.lease_token,
                run_spec=self.run,decision="REVIEW_REQUIRED",match_payload={},now=now+timedelta(seconds=2))
        self.assertEqual(self.query("SELECT count(*) FROM audit.match_decisions"),[(1,)])

    def test_run_filter_and_changed_normalization_before_matching(self):
        candidate_id = self.candidate(2,match=False)
        other = replace(self.run,matching_policy_id="synthetic-other-run")
        self.queue.ensure_processing_run(other)
        self.assertIsNone(self.queue.claim_next_job(worker_id="other",stages=("MATCH",),
                                                   processing_run_id=str(other.processing_run_id)))
        self.assertEqual(self.query("SELECT attempts FROM pipeline.processing_jobs WHERE stage='MATCH'"),[(0,)])
        self.query("UPDATE staging.event_candidates SET normalized_json=jsonb_set(normalized_json,'{impact,death_count}','99') "
                   "WHERE candidate_id=%s", (candidate_id,))
        result = process_next_match_job(self.settings,self.queue,self.run)
        self.assertEqual(result["status"],"FAILED")
        self.assertEqual(self.query("SELECT count(*) FROM audit.match_decisions"),[(0,)])

    def test_reprocessing_an_applied_candidate_never_reopens_the_human_decision(self):
        case = self.candidate(2)
        self.decide(case,"CREATE_EVENT")
        candidate_id = case["candidate_id"]
        metadata = self.query("SELECT artifact_payload FROM pipeline.stage_artifacts WHERE stage='EMBED' AND candidate_id=%s",
                              (candidate_id,))[0][0]
        self.query("INSERT INTO pipeline.processing_jobs "
            "(job_key,stage,entity_type,entity_id,source_message_id,candidate_id,processing_run_id,input_fingerprint) "
            "SELECT %s,stage,entity_type,entity_id,source_message_id,candidate_id,processing_run_id,%s "
            "FROM pipeline.processing_jobs WHERE stage='EMBED' AND candidate_id=%s", ("f"*64,"e"*64,candidate_id))
        claim = self.queue.claim_next_job(worker_id="reprocess",stages=("EMBED",))
        self.queue.complete_embed_job(job_id=claim.job_id,worker_id="reprocess",lease_token=claim.lease_token,
            run_spec=self.run,embedding_metadata={**metadata,"latency_ms":999})
        self.assertEqual(process_next_match_job(self.settings,self.queue,self.run)["status"],"FAILED")
        self.assertEqual(self.review.show_case(case["review_case_id"])["status"],"RESOLVED")
        self.assertEqual(self.query("SELECT quality_status FROM staging.event_candidates"),[("HUMAN_VALIDATED",)])
        self.assertEqual(self.query("SELECT count(*) FROM core.event_mentions"),[(1,)])
