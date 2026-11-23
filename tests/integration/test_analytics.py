"""Tests d’intégration PostgreSQL des vues analytics.*, des exports et de leur réconciliation (Gate 9)."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from telegram_data.analytics import (
    AnalyticsError,
    AnalyticsRepository,
    FORBIDDEN_PII_FIELDS,
    SHEET_NAMES,
    read_parquet_table,
    read_xlsx_sheet_rows,
)
from telegram_data.corrections import CorrectionRepository
from telegram_data.embeddings import build_candidate_signature
from telegram_data.extraction import IMPACT_FIELDS
from telegram_data.ingestion import HistoricalAdapter
from telegram_data.matching import process_next_match_job
from tests.integration.test_review import ReviewFixture


class AnalyticsIntegrationTests(ReviewFixture):
    def setUp(self):
        super().setUp()
        self.analytics = AnalyticsRepository(self.settings)
        self.corrections = CorrectionRepository(self.settings)

    def candidate_with_geo(self, deaths, *, city="Douala", neighborhood="Bonabéri", injured=None,
                           location_precision="NEIGHBORHOOD", latitude=4.0714, longitude=9.6611):
        self.counter += 1
        place = city + (f", quartier {neighborhood}" if neighborhood else "")
        text = f"Le 10 mars 2026 à {place}, un accident de bus a fait {deaths} morts"
        text += f" et {injured} blessés." if injured is not None else "."
        evidence = []
        for field, quote in (("event_type", "accident de bus"), ("event_date_raw", "10 mars 2026"),
                             ("location.city_raw", city), ("impact.death_count", f"{deaths} morts")):
            start = text.index(quote)
            evidence.append(dict(field=field, quote=quote, start_offset=start, end_offset=start + len(quote)))
        if injured is not None:
            quote = f"{injured} blessés"
            start = text.index(quote)
            evidence.append(dict(field="impact.injured_count", quote=quote, start_offset=start, end_offset=start + len(quote)))
        if neighborhood:
            start = text.index(neighborhood)
            evidence.append(dict(field="location.neighborhood_raw", quote=neighborhood, start_offset=start, end_offset=start + len(neighborhood)))

        from hashlib import sha256
        normalized = dict(
            event_type="ACCIDENT",
            event_subtype="ROAD",
            event_date="2026-03-10",
            event_time=None,
            temporal_precision="DAY",
            event_date_raw="10 mars 2026",
            event_time_raw=None,
            location=dict(
                country="Cameroun",
                region="Littoral",
                city=city if location_precision in {"CITY", "NEIGHBORHOOD"} else None,
                neighborhood=neighborhood if location_precision == "NEIGHBORHOOD" else None,
                location_precision=location_precision,
                geo_ref_version="geo-v1",
                latitude=latitude,
                longitude=longitude,
            ),
            impact={key: deaths if key == "death_count" else injured if key == "injured_count" else None for key in IMPACT_FIELDS},
            context_tags=[],
            weapon_raw=None,
            factual_summary=f"Accident de bus à {city} faisant {deaths} morts.",
            evidence=evidence,
            clean_text_hash=sha256(text.encode()).hexdigest(),
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "synthetic.json"
            path.write_text(json.dumps(dict(
                id=991144, name="Synthetic Review", type="public_channel",
                messages=[dict(id=self.counter, type="message", date="2026-03-10T10:00:00", date_unixtime="1773136800", text=text)],
            )))
            HistoricalAdapter(self.settings, source_name="synthetic_review").ingest_file(path)

        self.queue.enqueue_extract_jobs(self.run, source_name="synthetic_review")
        claim = self.queue.claim_next_job(worker_id="test", stages=("EXTRACT",))
        self.queue.complete_extract_job(
            job_id=claim.job_id, worker_id="test", lease_token=claim.lease_token,
            run_spec=self.run, candidates=[normalized], raw_output={"events": [normalized]},
        )
        claim = self.queue.claim_next_job(worker_id="test", stages=("VALIDATE",))
        candidate_id = claim.candidate_id
        self.queue.complete_validate_job(
            job_id=claim.job_id, worker_id="test", lease_token=claim.lease_token,
            run_spec=self.run, normalized_json=normalized, quality_status="AUTO_VALIDATED",
        )
        claim = self.queue.claim_next_job(worker_id="test", stages=("EMBED",))
        metadata = self.embeddings.store_candidate_embedding(
            candidate_id=candidate_id, processing_run_id=claim.processing_run_id,
            spec=self.embedding_spec, signature=build_candidate_signature(normalized),
            vector=[1, 0, 0, 0],
        )
        self.queue.complete_embed_job(
            job_id=claim.job_id, worker_id="test", lease_token=claim.lease_token,
            run_spec=self.run, embedding_metadata=metadata,
        )
        result = process_next_match_job(self.settings, self.queue, self.run)
        self.assertEqual(result["status"], "SUCCEEDED")
        return self.review.show_case(result["review_case_id"])

    def test_views_exclude_archived_and_unreviewed_impacts_omit_pii_and_reconcile_exports(self):
        # 1. Créer un premier fait à Douala/Bonabéri (latitude/longitude présentes) : 2 morts, 7 blessés, puis mis à jour à 3 morts
        c1 = self.candidate_with_geo(2, city="Douala", neighborhood="Bonabéri", injured=7)
        ev1_id = self.decide(c1, "CREATE_EVENT")["event_id"]

        # Mise à jour acceptée : 3 morts (le bilan courant devient 3 morts et 7 blessés, jamais 5)
        c2 = self.candidate_with_geo(3, city="Douala", neighborhood="Bonabéri")
        self.decide(c2, "ACCEPT_UPDATE", event_id=ev1_id, expected_event_revision=1)

        # 2. Ajouter une observation contradictoire (99 morts) rattachée par LINK_EXISTING sans modifier la révision courante
        c_contradict = self.candidate_with_geo(99, city="Douala", neighborhood="Bonabéri")
        self.decide(c_contradict, "LINK_EXISTING", event_id=ev1_id, expected_event_revision=2)

        # 3. Créer un second événement qui sera ensuite fusionné (MERGED) dans ev1_id, pour vérifier que les événements archivés
        #    ne sont jamais comptés deux fois dans analytics.events_flat / analytics.facts_impacts
        c_to_merge = self.candidate_with_geo(3, city="Douala", neighborhood="Bonabéri")
        ev_merged_id = self.decide(c_to_merge, "CREATE_EVENT")["event_id"]
        mentions_all = [r[0] for r in self.query("SELECT mention_id FROM core.event_mentions ORDER BY mention_id")]
        merge_plan = {
            "operation": "MERGE_EVENTS",
            "events": [
                {"event_id": ev1_id, "expected_revision": 2},
                {"event_id": ev_merged_id, "expected_revision": 1},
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
        self.corrections.correct(merge_plan, operator_id="synthetic-reviewer", reason="Fusion test Gate 9.", apply=True)

        # 4. Créer un événement régional sans coordonnées ville/quartier (exclus du GeoJSON, inclus dans SQL/CSV/Parquet/XLSX)
        c_regional = self.candidate_with_geo(
            4, city="Douala", neighborhood=None,
            location_precision="REGION", latitude=None, longitude=None,
        )
        ev2_id = self.decide(c_regional, "CREATE_EVENT")["event_id"]
        self.assertGreater(ev2_id, 0)

        # 5. Créer un candidat laissé en attente de revue (OPEN) et un candidat rejeté (REJECTED) :
        #    leurs bilans (50 et 60 morts) ne doivent jamais entrer dans les agrégats canoniques
        c_open = self.candidate_with_geo(50, city="Douala", neighborhood="Bonabéri")
        c_rejected = self.candidate_with_geo(60, city="Douala", neighborhood="Bonabéri")
        self.decide(c_rejected, "REJECT_CANDIDATE")
        self.assertEqual(c_open["status"], "OPEN")

        # 6. Vérifier le snapshot SQL et les exports complets
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "exports"
            manifest = self.analytics.export_all(out_dir)

            self.assertEqual(manifest["status"], "OK")
            self.assertEqual(manifest["reconciliation"]["status"], "RECONCILED")
            self.assertEqual(manifest["reconciliation"]["reconciliation_delta"], 0)

            # Seuls ev1_id (3 morts, 7 blessés) et ev2_id (4 morts) sont actifs -> 2 événements actifs, 7 morts, 7 blessés
            sql_agg = manifest["sql_aggregates"]
            self.assertEqual(sql_agg["active_events_count"], 2)
            self.assertEqual(sql_agg["geolocated_events_count"], 1)
            self.assertEqual(sql_agg["impact_totals"]["death_count"], 7)
            self.assertEqual(sql_agg["impact_totals"]["injured_count"], 7)

            # Comptabilité des volumes
            vols = manifest["volumes"]
            self.assertEqual(vols["active_canonical_events"], 2)
            self.assertEqual(vols["merged_canonical_events"], 1)
            self.assertEqual(vols["open_review_cases"], 1)
            self.assertEqual(vols["rejected_candidates"], 1)
            self.assertEqual(vols["active_assigned_mentions"], 5)

            # Vérifier la présence des 7 feuilles dans le classeur XLSX et des 7 fichiers CSV / Parquet
            for sheet_name in SHEET_NAMES:
                slug = sheet_name.lower()
                self.assertTrue((out_dir / "csv" / f"{slug}.csv").exists())
                self.assertTrue((out_dir / "parquet" / f"{slug}.parquet").exists())
                xlsx_rows = read_xlsx_sheet_rows(out_dir / "telegram_data_analytics.xlsx", sheet_name)
                parquet_table = read_parquet_table(out_dir / "parquet" / f"{slug}.parquet")
                self.assertEqual(len(xlsx_rows), len(parquet_table["rows"]))
                for r in xlsx_rows:
                    self.assertTrue(set(r.keys()).isdisjoint(FORBIDDEN_PII_FIELDS))

            # Vérifier qu’aucun fichier exporté ne contient l’identité personnelle de l’opérateur "synthetic-reviewer"
            for exported_file in out_dir.rglob("*"):
                if exported_file.is_file() and exported_file.suffix in {".csv", ".geojson", ".json"}:
                    content = exported_file.read_text(encoding="utf-8")
                    self.assertNotIn("synthetic-reviewer", content)

            # Vérifier qu’une altération d’un export est immédiatement détectée par reconcile_exports
            events_csv = out_dir / "csv" / "events.csv"
            original_csv = events_csv.read_text(encoding="utf-8")
            events_csv.write_text(original_csv.replace(",3,7,", ",999,7,"), encoding="utf-8")
            with self.assertRaises(AnalyticsError):
                self.analytics.reconcile_exports(out_dir)


if __name__ == "__main__":
    unittest.main()
