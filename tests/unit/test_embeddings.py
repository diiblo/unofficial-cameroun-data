"""Tests unitaires hors ligne des signatures versionnées, d’OllamaEmbeddingProvider et du rappel (Gate 7)."""

from __future__ import annotations

from contextlib import redirect_stdout
from io import StringIO
import json
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(SRC))
try:
    from telegram_data.cli import main
    from telegram_data.embeddings import (
        EmbeddingError,
        OllamaEmbeddingProvider,
        SIGNATURE_VERSION,
        SIGNATURE_VERSION_V2_NO_ANCHORS,
        build_candidate_signature,
        compute_embedding_spec_hash,
        evaluate_neighbor_recall,
        normalize_l2_vector,
        run_embedding_search_smoke,
    )
    from telegram_data.matching_probe import rank_canonical_neighbors_in_space
    from telegram_data.migrations import load_migrations
    from telegram_data.settings import Settings
finally:
    sys.path.pop(0)


class EmbeddingUnitTests(unittest.TestCase):
    def test_migration_0004_is_present_in_catalog(self):
        catalog = load_migrations()
        self.assertGreaterEqual(len(catalog), 4)
        self.assertEqual(catalog[3].name, "0004_embeddings_search.sql")

    def test_candidate_signature_is_deterministic_and_neutralizes_casualty_counts(self):
        base_candidate = {
            "event_type": "ACCIDENT",
            "event_subtype": "ROAD",
            "event_date": "2026-03-10",
            "event_time": "08:00:00",
            "temporal_precision": "EXACT",
            "location": {
                "country": "Cameroun",
                "region": "Littoral",
                "department": "Wouri",
                "city": "Douala",
                "neighborhood": "Bonabéri",
                "locality": None,
                "location_precision": "NEIGHBORHOOD",
                "geo_ref_version": "geo-v1",
            },
            "impact": {
                "death_count": 2,
                "injured_count": 5,
                "missing_count": None,
                "displaced_count": None,
                "arrested_count": None,
                "kidnapped_count": None,
                "rescued_count": None,
            },
            "context_tags": ["HIGHWAY", "NIGHT_INCIDENT"],
            "weapon_raw": None,
            "evidence": [
                {"field": "event_type", "quote": "collision entre un camion et un bus"},
                {"field": "location.neighborhood_raw", "quote": "Bonabéri"},
                {"field": "impact.death_count", "quote": "2 morts"},
                {"field": "impact.injured_count", "quote": "5 blessés"},
            ],
            "factual_summary": "Collision entre un camion et un bus à Bonabéri faisant 2 morts et 5 blessés.",
        }
        updated_candidate = {
            **base_candidate,
            "context_tags": ["NIGHT_INCIDENT", "HIGHWAY"],  # ordre inversé -> trié déterministement
            "impact": {
                **base_candidate["impact"],
                "death_count": 3,
                "injured_count": 7,
            },
            "evidence": [
                {"field": "event_type", "quote": "collision entre un camion et un bus"},
                {"field": "location.neighborhood_raw", "quote": "Bonabéri"},
                {"field": "impact.death_count", "quote": "3 morts"},
                {"field": "impact.injured_count", "quote": "7 blessés"},
            ],
            "factual_summary": "Collision entre un camion et un bus à Bonabéri faisant 3 morts et 7 blessés.",
        }

        sig_1 = build_candidate_signature(base_candidate)
        sig_2 = build_candidate_signature(updated_candidate)
        self.assertEqual(sig_1.signature_version, SIGNATURE_VERSION)
        self.assertEqual(sig_1.signature_text, sig_2.signature_text)
        self.assertEqual(sig_1.signature_hash, sig_2.signature_hash)
        self.assertNotIn("2 morts", sig_1.signature_text)
        self.assertNotIn("3 morts", sig_2.signature_text)
        self.assertIn("[morts]", sig_1.signature_text)

        with self.assertRaises(EmbeddingError):
            build_candidate_signature(base_candidate, signature_version="sig-v999")

    def test_embedding_spec_hash_and_vector_l2_normalization(self):
        hash_a = compute_embedding_spec_hash(
            model_id="qwen3-embedding:4b",
            model_digest="sha256:aaa",
            dimensions=2560,
            signature_version="sig-v1",
        )
        hash_b = compute_embedding_spec_hash(
            model_id="qwen3-embedding:4b",
            model_digest="sha256:bbb",
            dimensions=2560,
            signature_version="sig-v1",
        )
        hash_c = compute_embedding_spec_hash(
            model_id="qwen3-embedding:4b",
            model_digest="sha256:aaa",
            dimensions=1024,
            signature_version="sig-v1",
        )
        self.assertNotEqual(hash_a, hash_b)
        self.assertNotEqual(hash_a, hash_c)

        normed = normalize_l2_vector([3.0, 4.0])
        self.assertAlmostEqual(normed[0], 0.6)
        self.assertAlmostEqual(normed[1], 0.8)
        self.assertAlmostEqual(math.hypot(*normed), 1.0)

        for bad_vec in ([], [0.0, 0.0], [float("nan"), 1.0], [True, 1.0]):
            with self.assertRaises(EmbeddingError):
                normalize_l2_vector(bad_vec)

    def test_ollama_provider_and_neighbor_recall_evaluator(self):
        settings = Settings.from_env({})
        provider = OllamaEmbeddingProvider(settings, timeout=10.0)

        def fake_request(path: str, payload: dict | None = None) -> dict:
            if path == "/api/tags":
                return {"models": [{"name": settings.embedding_model, "digest": "sha256:" + "d" * 64}]}
            if path == "/api/embed":
                return {
                    "model": settings.embedding_model,
                    "embeddings": [
                        [1.0, 0.0, 0.0, 0.0],
                        [0.98, 0.1, 0.0, 0.0],
                        [0.0, 1.0, 0.0, 0.0],
                    ][: len(payload["input"])],
                }
            raise AssertionError(f"Chemin inattendu : {path}")

        with patch.object(OllamaEmbeddingProvider, "_request_json", side_effect=fake_request):
            vectors, digest, latency = provider.embed_texts(["Texte 1", "Texte 2"])
            self.assertEqual(len(vectors), 2)
            self.assertEqual(len(vectors[0]), 4)
            self.assertEqual(digest, "sha256:" + "d" * 64)
            self.assertGreaterEqual(latency, 1)

            smoke = run_embedding_search_smoke(settings, timeout=10.0)
            self.assertEqual(smoke["status"], "OK")
            self.assertGreater(smoke["same_event_update_cosine"], smoke["distinct_event_cosine"])

        metrics = evaluate_neighbor_recall([
            {"query_id": "q1", "expected_event_id": 10, "retrieved_event_ids": [10, 20, 30], "latency_ms": 40},
            {"query_id": "q2", "expected_event_id": 20, "retrieved_event_ids": [15, 20, 30], "latency_ms": 60},
            {"query_id": "q3", "expected_event_id": 99, "retrieved_event_ids": [1, 2, 3], "latency_ms": 80},
            {"query_id": "q4", "expected_event_id": 50, "retrieved_event_ids": [], "failed": True},
        ])
        self.assertEqual(metrics["total_queries"], 4)
        self.assertEqual(metrics["evaluated_queries"], 3)
        self.assertEqual(metrics["failure_count"], 1)
        self.assertAlmostEqual(metrics["recall"]["recall@1"], 0.3333, places=4)
        self.assertAlmostEqual(metrics["recall"]["recall@3"], 0.6667, places=4)
        self.assertEqual(metrics["latency_ms"]["p50"], 60)

        stdout = StringIO()
        with patch("telegram_data.embeddings.run_embedding_search_smoke", return_value=smoke), \
                redirect_stdout(stdout):
            self.assertEqual(main(["embed-smoke", "--json"]), 0)
        self.assertEqual(json.loads(stdout.getvalue())["status"], "OK")

    def test_recipe_change_produces_distinct_spec_hash_and_isolates_neighbor_ranking(self):
        candidate = {
            "event_type": "ACCIDENT",
            "event_subtype": "ROAD",
            "event_date": "2026-03-10",
            "event_time": None,
            "temporal_precision": "DAY",
            "location": {
                "country": "Cameroun",
                "region": "Littoral",
                "department": "Wouri",
                "city": "Douala",
                "neighborhood": "Bonabéri",
                "locality": None,
                "location_precision": "NEIGHBORHOOD",
                "geo_ref_version": "geo-v1",
            },
            "context_tags": [],
            "weapon_raw": None,
            "evidence": [{"field": "event_type", "quote": "collision"}],
            "factual_summary": "Collision routière à Bonabéri.",
        }
        sig_v1 = build_candidate_signature(candidate, signature_version=SIGNATURE_VERSION)
        sig_v2 = build_candidate_signature(candidate, signature_version=SIGNATURE_VERSION_V2_NO_ANCHORS)
        self.assertIn("anchors: collision", sig_v1.signature_text)
        self.assertIn("anchors: NONE", sig_v2.signature_text)
        self.assertNotEqual(sig_v1.signature_hash, sig_v2.signature_hash)

        spec_v1 = compute_embedding_spec_hash(
            model_id="qwen3-embedding:4b", model_digest="sha256:aaa", dimensions=2, signature_version=SIGNATURE_VERSION
        )
        spec_v2 = compute_embedding_spec_hash(
            model_id="qwen3-embedding:4b",
            model_digest="sha256:aaa",
            dimensions=2,
            signature_version=SIGNATURE_VERSION_V2_NO_ANCHORS,
        )
        self.assertNotEqual(spec_v1, spec_v2)

        index_entries = [
            {"event_id": "target:1", "normalized": candidate, "vector": [1.0, 0.0], "spec_hash": spec_v1},
            {"event_id": "other-space:1", "normalized": candidate, "vector": [1.0, 0.0], "spec_hash": spec_v2},
        ]
        mode, hits_v1 = rank_canonical_neighbors_in_space(
            candidate, [1.0, 0.0], query_spec_hash=spec_v1, index_entries=index_entries, top_k=5
        )
        self.assertEqual(mode, "STANDARD")
        self.assertEqual([h["event_id"] for h in hits_v1], ["target:1"])


if __name__ == "__main__":
    unittest.main()
