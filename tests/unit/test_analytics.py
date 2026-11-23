"""Tests unitaires hors ligne de la couche analytique, des exports CSV/XLSX/Parquet/GeoJSON et de l’exclusion PII (Gate 9)."""

from __future__ import annotations

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(SRC))
try:
    from telegram_data.analytics import (
        ANALYTICS_CONTRACT_VERSION,
        AnalyticsError,
        DATA_DICTIONARY,
        FORBIDDEN_PII_FIELDS,
        SHEET_NAMES,
        _dataset_columns,
        _normalize_row,
        build_events_geojson,
        compute_reference_aggregates,
        read_csv_events_for_reconciliation,
        read_parquet_table,
        read_xlsx_sheet_rows,
        write_csv_bytes,
        write_parquet_bytes,
        write_xlsx_bytes,
    )
    from telegram_data.cli import main
    from telegram_data.migrations import load_migrations
finally:
    sys.path.pop(0)


class AnalyticsUnitTests(unittest.TestCase):
    def test_migration_0007_is_present_and_defines_reference_views_without_pii(self):
        catalog = load_migrations()
        self.assertGreaterEqual(len(catalog), 7)
        mig = catalog[6]
        self.assertEqual(mig.name, "0007_analytics_views.sql")
        sql_text = mig.content.decode("utf-8")
        for view_name in (
            "analytics.events_flat",
            "analytics.facts_events",
            "analytics.facts_impacts",
            "analytics.dim_location",
            "analytics.event_mentions_flat",
            "analytics.review_overview",
            "analytics.run_metadata",
            "analytics.volume_reconciliation",
        ):
            self.assertIn(view_name, sql_text)
        # Vérifier qu’aucune colonne du dictionnaire analytique n’expose d’identité personnelle ni de texte brut
        dict_fields = {d.field_name for d in DATA_DICTIONARY}
        self.assertTrue(dict_fields.isdisjoint(FORBIDDEN_PII_FIELDS))
        with self.assertRaises(AnalyticsError):
            _normalize_row({"operator_id": "secret-user"}, ["operator_id"])

    def test_csv_parquet_xlsx_and_geojson_roundtrip_and_reconcile_identically(self):
        events_cols = _dataset_columns("Events")
        sample_events = [
            _normalize_row({
                "event_id": 1,
                "canonical_event_uid": "00000000-0000-0000-0000-000000000001",
                "status": "ACTIVE",
                "current_revision_id": 10,
                "current_revision_no": 2,
                "current_revision_at": "2026-03-10T12:00:00+00:00",
                "event_type": "ACCIDENT",
                "event_subtype": "ROAD",
                "event_date": "2026-03-10",
                "event_time": "08:00:00",
                "temporal_precision": "EXACT",
                "location_id": 100,
                "country": "Cameroun",
                "region": "Littoral",
                "department": "Wouri",
                "city": "Douala",
                "district": "Douala IV",
                "neighborhood": "Bonabéri",
                "locality": None,
                "location_precision": "NEIGHBORHOOD",
                "geo_ref_version": "geo-v1",
                "latitude": 4.0714,
                "longitude": 9.6611,
                "srid": 4326,
                "factual_summary": "Accident à Bonabéri avec bilan révisé à 3 morts et 7 blessés.",
                "context_tags": ["HIGHWAY"],
                "weapon_raw": None,
                "death_count": 3,
                "injured_count": 7,
                "missing_count": None,
                "displaced_count": None,
                "arrested_count": None,
                "kidnapped_count": None,
                "rescued_count": None,
                "active_mention_count": 2,
                "created_by_run_id": "00000000-0000-0000-0000-000000000099",
                "created_at": "2026-03-10T10:00:00+00:00",
                "updated_at": "2026-03-10T12:00:00+00:00",
            }, events_cols),
            _normalize_row({
                "event_id": 2,
                "canonical_event_uid": "00000000-0000-0000-0000-000000000002",
                "status": "ACTIVE",
                "current_revision_id": 11,
                "current_revision_no": 1,
                "current_revision_at": "2026-03-11T09:00:00+00:00",
                "event_type": "DISASTER",
                "event_subtype": "FLOOD",
                "event_date": "2026-03-11",
                "event_time": None,
                "temporal_precision": "DAY",
                "location_id": 101,
                "country": "Cameroun",
                "region": "Extrême-Nord",
                "department": None,
                "city": None,
                "district": None,
                "neighborhood": None,
                "locality": "Zone rurale",
                "location_precision": "REGION",
                "geo_ref_version": "geo-v1",
                "latitude": None,
                "longitude": None,
                "srid": None,
                "factual_summary": "Inondation régionale sans ville précise.",
                "context_tags": [],
                "weapon_raw": None,
                "death_count": None,
                "injured_count": None,
                "missing_count": 4,
                "displaced_count": 120,
                "arrested_count": None,
                "kidnapped_count": None,
                "rescued_count": None,
                "active_mention_count": 1,
                "created_by_run_id": "00000000-0000-0000-0000-000000000099",
                "created_at": "2026-03-11T09:00:00+00:00",
                "updated_at": "2026-03-11T09:00:00+00:00",
            }, events_cols),
        ]

        ref_agg = compute_reference_aggregates(sample_events)
        self.assertEqual(ref_agg["active_events_count"], 2)
        self.assertEqual(ref_agg["geolocated_events_count"], 1)
        self.assertEqual(ref_agg["impact_totals"]["death_count"], 3)
        self.assertEqual(ref_agg["impact_totals"]["injured_count"], 7)
        self.assertEqual(ref_agg["impact_totals"]["missing_count"], 4)
        self.assertEqual(ref_agg["impact_totals"]["displaced_count"], 120)

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            csv_path = root / "events.csv"
            csv_path.write_bytes(write_csv_bytes(sample_events, events_cols))
            csv_rows = read_csv_events_for_reconciliation(csv_path)
            self.assertEqual(compute_reference_aggregates(csv_rows), ref_agg)

            parquet_path = root / "events.parquet"
            parquet_path.write_bytes(write_parquet_bytes("Events", sample_events, events_cols))
            parquet_table = read_parquet_table(parquet_path)
            self.assertEqual(parquet_table["dataset"], "Events")
            self.assertEqual(compute_reference_aggregates(parquet_table["rows"]), ref_agg)

            datasets = {
                name: (sample_events if name == "Events" else [], _dataset_columns(name))
                for name in SHEET_NAMES
            }
            xlsx_path = root / "analytics.xlsx"
            xlsx_path.write_bytes(write_xlsx_bytes(datasets))
            xlsx_rows = read_xlsx_sheet_rows(xlsx_path, "Events")
            self.assertEqual(compute_reference_aggregates(xlsx_rows), ref_agg)

            geojson_obj = build_events_geojson(sample_events)
            self.assertEqual(geojson_obj["contract_version"], ANALYTICS_CONTRACT_VERSION)
            # Seul l’événement 1 (NEIGHBORHOOD) possède une géométrie GeoJSON ; l’événement 2 (REGION) est exclu
            self.assertEqual(len(geojson_obj["features"]), 1)
            self.assertEqual(geojson_obj["features"][0]["id"], 1)
            self.assertEqual(geojson_obj["features"][0]["geometry"]["coordinates"], [9.6611, 4.0714])

    def test_cli_export_commands_and_validation(self):
        fake_manifest = {
            "status": "OK",
            "reconciliation": {
                "status": "RECONCILED",
                "active_events_count": 2,
                "reconciliation_delta": 0,
            },
        }
        stdout = StringIO()
        with patch.dict("os.environ", {"DATABASE_URL": "postgresql://test@db/app"}, clear=True), \
                patch("telegram_data.analytics.AnalyticsRepository.export_all", return_value=fake_manifest), \
                redirect_stdout(stdout):
            self.assertEqual(main(["export", "all", "--output-dir", "/tmp/out", "--json"]), 0)
        self.assertEqual(json.loads(stdout.getvalue())["status"], "OK")


if __name__ == "__main__":
    unittest.main()
