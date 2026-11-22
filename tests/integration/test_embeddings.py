"""Tests d’intégration PostgreSQL/pgvector des espaces vectoriels, signatures et recherche exacte (Gate 7)."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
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

from telegram_data.embeddings import (
    EmbeddingError,
    EmbeddingRepository,
    OllamaEmbeddingProvider,
    build_candidate_signature,
    process_next_embed_job,
)
from telegram_data.ingestion import HistoricalAdapter
from telegram_data.jobs import JobQueue, ProcessingRunSpec
from telegram_data.migrations import run_migrations
from telegram_data.settings import Settings
from telegram_data.validation import process_next_validate_job


class EmbeddingsPipelineIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.admin_dsn = os.environ.get("DATABASE_URL")
        if not self.admin_dsn:
            self.fail("DATABASE_URL nécessaire ; utiliser le service Compose integration-tests.")
        self.database = "telegram_data_embeddings_" + uuid4().hex
        with psycopg.connect(self.admin_dsn, autocommit=True, connect_timeout=5) as connection:
            connection.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(self.database)))
        self.addCleanup(self.drop_database)
        self.settings = replace(
            Settings.from_env({}),
            database_url=make_conninfo(self.admin_dsn, dbname=self.database),
        )
        run_migrations(self.settings, apply=True)
        self.queue = JobQueue(self.settings)
        self.repo = EmbeddingRepository(self.settings)
        self.spec = ProcessingRunSpec.from_settings(self.settings)

    def drop_database(self):
        with psycopg.connect(self.admin_dsn, autocommit=True, connect_timeout=5) as connection:
            connection.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(self.database)))

    def query(self, statement: str, parameters=None):
        with psycopg.connect(self.settings.database_url, autocommit=True) as connection:
            cursor = connection.execute(statement, parameters)
            return cursor.fetchall() if cursor.description else []

    def test_embed_worker_space_isolation_expanded_recall_and_model_change(self):
        payload = {
            "name": "Embeddings Channel",
            "type": "public_channel",
            "id": 994411,
            "messages": [
                {
                    "id": 1,
                    "type": "message",
                    "date": "2026-03-10T10:00:00",
                    "date_unixtime": "1773136800",
                    "text": "Ce matin à Douala, un accident de bus a fait 2 morts.",
                },
            ],
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            export_path = Path(tmpdir) / "sample.json"
            export_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            HistoricalAdapter(self.settings, source_name="test_embeddings").ingest_file(export_path)

        t0 = datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc)
        self.queue.enqueue_extract_jobs(self.spec, source_name="test_embeddings", now=t0)
        ext_claim = self.queue.claim_next_job(worker_id="w-ext", stages=("EXTRACT",), now=t0)
        self.queue.complete_extract_job(
            job_id=ext_claim.job_id,
            worker_id="w-ext",
            lease_token=ext_claim.lease_token,
            run_spec=self.spec,
            model_digest="sha256:" + "a" * 64,
            raw_output={"message_id": "1", "is_relevant": True, "events": []},
            candidates=[{
                "event_type": "ACCIDENT",
                "event_subtype": "ROAD",
                "event_date_raw": "Ce matin",
                "event_time_raw": None,
                "location": {
                    "country_raw": None, "region_raw": None, "city_raw": "Douala",
                    "district_raw": None, "neighborhood_raw": None, "locality_raw": None,
                },
                "impact": {
                    "death_count": 2, "injured_count": None, "missing_count": None,
                    "displaced_count": None, "arrested_count": None,
                    "kidnapped_count": None, "rescued_count": None,
                },
                "context_tags": [],
                "weapon_raw": None,
                "factual_summary": "Accident de bus à Douala faisant 2 morts.",
                "evidence": [
                    {"field": "event_type", "quote": "accident de bus"},
                    {"field": "event_subtype", "quote": "accident de bus"},
                    {"field": "event_date_raw", "quote": "Ce matin"},
                    {"field": "location.city_raw", "quote": "Douala"},
                    {"field": "impact.death_count", "quote": "2 morts"},
                ],
            }],
            now=t0,
        )

        # 1. VALIDATE produit normalized_json et crée le job EMBED
        val_res = process_next_validate_job(self.settings, self.queue, self.spec, now=t0)
        self.assertEqual(val_res["quality_status"], "AUTO_VALIDATED")
        self.assertIsNotNone(val_res["embed_job_id"])

        # 2. Exécution du worker EMBED avec un premier espace vectoriel (4 dimensions)
        provider_v1 = OllamaEmbeddingProvider(self.settings, timeout=10.0)
        with patch.object(
            OllamaEmbeddingProvider,
            "embed_texts",
            return_value=([[1.0, 0.0, 0.0, 0.0]], "sha256:" + "1" * 64, 25),
        ):
            emb_res = process_next_embed_job(
                self.settings,
                self.queue,
                provider_v1,
                self.repo,
                self.spec,
                now=t0,
            )
        self.assertEqual(emb_res["status"], "SUCCEEDED")
        self.assertIsNotNone(emb_res["match_job_id"])

        # Vérifier la persistance dans staging.embedding_specs et staging.event_candidate_embeddings
        specs = self.query("SELECT embedding_spec_id, dimensions, model_digest FROM staging.embedding_specs")
        self.assertEqual(len(specs), 1)
        spec_1_id = int(specs[0][0])
        self.assertEqual(specs[0][1], 4)

        cand_embs = self.query(
            "SELECT candidate_id, embedding_spec_id, dimensions, signature_version, vector_dims(embedding) "
            "FROM staging.event_candidate_embeddings"
        )
        self.assertEqual(len(cand_embs), 1)
        self.assertEqual(cand_embs[0][1], spec_1_id)
        self.assertEqual(cand_embs[0][2], 4)
        self.assertEqual(cand_embs[0][4], 4)

        # 3. Changement de modèle/digest d’embeddings (sans refaire EXTRACT) :
        # l’ancien vecteur est conservé et un second espace vectoriel (spec_2, 6 dimensions) coexiste sans écrasement
        spec_record_1 = self.repo.ensure_embedding_spec(
            model_id=self.settings.embedding_model,
            model_digest="sha256:" + "1" * 64,
            dimensions=4,
        )
        spec_record_2 = self.repo.ensure_embedding_spec(
            model_id="qwen3-embedding:other",
            model_digest="sha256:" + "2" * 64,
            dimensions=6,
        )
        self.assertNotEqual(spec_record_1.embedding_spec_id, spec_record_2.embedding_spec_id)

        norm_row = self.query("SELECT candidate_id, normalized_json FROM staging.event_candidates")[0]
        candidate_id, normalized_json = int(norm_row[0]), norm_row[1]
        sig = build_candidate_signature(normalized_json)
        self.repo.store_candidate_embedding(
            candidate_id=candidate_id,
            processing_run_id=str(self.spec.processing_run_id),
            spec=spec_record_2,
            signature=sig,
            vector=[1.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            latency_ms=30,
            now=t0,
        )
        # Les deux vecteurs du même candidat coexistent dans staging.event_candidate_embeddings
        self.assertEqual(
            self.query("SELECT count(*) FROM staging.event_candidate_embeddings WHERE candidate_id = %s", (candidate_id,)),
            [(2,)],
        )
        # Contrainte de dimension : impossible d’insérer un vecteur de 6 dimensions sous spec_record_1 (4 dim)
        with self.assertRaises(EmbeddingError):
            self.repo.store_candidate_embedding(
                candidate_id=candidate_id,
                processing_run_id=str(self.spec.processing_run_id),
                spec=spec_record_1,
                signature=sig,
                vector=[1.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                now=t0,
            )

        # 4. Recherche exacte pgvector : isolation des espaces et voie de rappel élargie (date/lieu inconnu)
        # Enregistrer 2 événements canoniques dans spec_record_1 et 1 événement dans spec_record_2
        ev_douala = self.repo.register_canonical_event_with_embedding(
            processing_run_id=str(self.spec.processing_run_id),
            normalized_json=normalized_json,
            spec=spec_record_1,
            vector=[1.0, 0.0, 0.0, 0.0],
            now=t0,
        )
        ev_yaounde_norm = {
            **normalized_json,
            "event_date": "2026-01-01",
            "location": {
                **normalized_json["location"],
                "region": "Centre",
                "department": "Mfoundi",
                "city": "Yaoundé",
            },
            "factual_summary": "Accident ancien à Yaoundé.",
        }
        ev_yaounde = self.repo.register_canonical_event_with_embedding(
            processing_run_id=str(self.spec.processing_run_id),
            normalized_json=ev_yaounde_norm,
            spec=spec_record_1,
            vector=[0.8, 0.6, 0.0, 0.0],
            now=t0,
        )
        # Événement enregistré uniquement dans l’espace spec_record_2 (6 dimensions)
        self.repo.register_canonical_event_with_embedding(
            processing_run_id=str(self.spec.processing_run_id),
            normalized_json={**normalized_json, "factual_summary": "Autre espace vectoriel."},
            spec=spec_record_2,
            vector=[1.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            now=t0,
        )

        # Recherche standard (date=2026-03-10 et région=Littoral connues) dans spec_record_1 :
        # seul ev_douala est compatible (ev_yaounde est filtré par date/région ; l’événement de spec_2 n’est jamais comparé)
        neighbors_std = self.repo.search_canonical_neighbors(
            candidate_normalized_json=normalized_json,
            query_vector=[1.0, 0.0, 0.0, 0.0],
            spec=spec_record_1,
            top_k=5,
        )
        self.assertEqual(len(neighbors_std), 1)
        self.assertEqual(neighbors_std[0].event_id, ev_douala["event_id"])
        self.assertEqual(neighbors_std[0].recall_mode, "STANDARD")
        self.assertAlmostEqual(neighbors_std[0].cosine_similarity, 1.0, places=5)

        # Recherche avec date et lieu INCONNUS -> bascule en voie de rappel élargie (EXPANDED_UNKNOWN_DATE_OR_LOCATION) :
        # ni ev_douala ni ev_yaounde ne sont éliminés dans spec_record_1, mais spec_record_2 reste exclu !
        unknown_candidate = {
            **normalized_json,
            "event_date": None,
            "temporal_precision": "UNKNOWN",
            "location": {
                **normalized_json["location"],
                "region": None,
                "city": None,
                "location_precision": "UNKNOWN",
            },
        }
        neighbors_expanded = self.repo.search_canonical_neighbors(
            candidate_normalized_json=unknown_candidate,
            query_vector=[1.0, 0.0, 0.0, 0.0],
            spec=spec_record_1,
            top_k=5,
        )
        self.assertEqual(len(neighbors_expanded), 2)
        self.assertEqual(
            [n.event_id for n in neighbors_expanded],
            [ev_douala["event_id"], ev_yaounde["event_id"]],
        )
        self.assertEqual(neighbors_expanded[0].recall_mode, "EXPANDED_UNKNOWN_DATE_OR_LOCATION")


if __name__ == "__main__":
    unittest.main()
