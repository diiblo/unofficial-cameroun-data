"""Couverture et sélection sur des sources fabriquées."""

import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
SPEC = importlib.util.spec_from_file_location("audit_annotation_coverage", SCRIPTS / "audit_annotation_coverage.py")
MODULE = importlib.util.module_from_spec(SPEC)
sys.path.insert(0, str(SCRIPTS))
try:
    SPEC.loader.exec_module(MODULE)
finally:
    sys.path.pop(0)


class AnnotationCoverageTests(unittest.TestCase):
    def setUp(self):
        self.text = "Une inondation est signalée."
        self.sample = [{"sample_id": "message-1", "message_id": 1, "raw_text": self.text,
                        "date_unixtime": "1704067200", "text_sha256": MODULE.text_hash(self.text)}]
        self.sample_bytes = MODULE.encoded(self.sample).encode()
        event = {"event_type": "DISASTER", "event_subtype": "FLOOD", "event_date_raw": "inondation",
                 "event_time_raw": None, "weapon_raw": None, "context_tags": [], "factual_summary": "Signalement.",
                 "location": {key: None for key in ("city_raw", "country_raw", "district_raw", "locality_raw", "neighborhood_raw", "region_raw")},
                 "impact": {key: None for key in ("death_count", "injured_count", "missing_count", "displaced_count", "arrested_count", "kidnapped_count", "rescued_count")},
                 "evidence": [{"field": field, "quote": "inondation"} for field in ("event_type", "event_subtype", "event_date_raw")]}
        self.annotation = {"status": "VALIDATED", "annotation_method": "HUMAN_REVIEWED", "annotator_id": "test-operator",
            "is_relevant": True, "events": [event], "event_group_ids": ["g1"], "notes": "Revue.", "review_flags": [], "split": None}
        self.dataset = {"source_sample_sha256": hashlib.sha256(self.sample_bytes).hexdigest(),
            "records": [{"sample_id": "message-1", "text_sha256": self.sample[0]["text_sha256"], "annotation": self.annotation}]}

    def test_counts_mentions_without_inventing_regions(self):
        self.annotation["events"].append(copy.deepcopy(self.annotation["events"][0]))
        self.annotation["events"][1]["event_subtype"] = None
        self.annotation["event_group_ids"].append("g1")
        result = MODULE.coverage(self.sample_bytes, self.dataset)
        self.assertEqual(result["event_mentions"], 2)
        self.assertEqual(result["subtype_mentions"]["DISASTER/NULL"], 1)
        self.assertEqual(result["declared_groups"], 1)
        self.assertEqual(result["multi_event_messages"], 1)
        self.assertEqual(result["mentions_without_region"], 2)
        self.assertEqual(result["explicit_region_mentions_raw"], {})
        self.assertEqual(result["publication_years_utc"], {"2024": 1})
        self.assertNotIn("DISASTER", result["missing_categories"])
        self.assertIn("DISASTER/LANDSLIDE", result["missing_subtypes"])

    def test_drafts_do_not_improve_validated_coverage(self):
        self.annotation.update(status="DRAFT", annotation_method="AI_PROPOSED", annotator_id=None)
        result = MODULE.coverage(self.sample_bytes, self.dataset)
        self.assertEqual(result["event_mentions"], 0)
        self.assertEqual(result["category_mentions"]["DISASTER"], 0)

    def test_altered_source_is_rejected_even_if_sample_hash_is_updated(self):
        self.sample[0]["raw_text"] += " Un ajout."
        altered = MODULE.encoded(self.sample).encode()
        self.dataset["source_sample_sha256"] = hashlib.sha256(altered).hexdigest()
        with self.assertRaisesRegex(ValueError, "altéré"):
            MODULE.coverage(altered, self.dataset)

    def export(self, directory):
        path = Path(directory) / "synthetic.json"
        path.write_text(json.dumps({"id": 42, "messages": [
            {"id": identity, "type": "message", "date_unixtime": str(1704067200 + identity), "text": text}
            for identity, text in [(1, self.text), (2, "Une inondation au village B."),
                                   (3, "Boko Haram est évoqué dans un commentaire."), (4, self.text)]]}))
        return path

    def test_keyword_pistes_are_repeatable_unannotated_and_exclude_source_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.export(directory)
            first = MODULE.select_candidates(path, {"DISASTER": 3, "ARMED_CONFLICT": 1}, {2}, {MODULE.text_hash(self.text)})
            self.assertEqual([item["message_id"] for item in first], [3])
            self.assertEqual(first, MODULE.select_candidates(path, {"DISASTER": 3, "ARMED_CONFLICT": 1}, {2}, {MODULE.text_hash(self.text)}))
            self.assertIsNone(first[0]["annotation"]["is_relevant"])
            self.assertEqual(first[0]["annotation"]["status"], "UNANNOTATED")

    def test_curated_selection_requires_exact_quote_and_preserves_source(self):
        selection = {"items": [{"message_id": 2, "search_hint": "DISASTER", "quote": "inondation", "reason": "Piste."}]}
        with tempfile.TemporaryDirectory() as directory:
            path = self.export(directory)
            original = path.read_bytes()
            found = MODULE.select_curated(path, selection, set(), set())
            self.assertEqual(found[0]["channel_id"], 42)
            self.assertEqual(path.read_bytes(), original)
            selection["items"][0]["quote"] = "Citation inventée"
            with self.assertRaisesRegex(ValueError, "Citation ciblée"):
                MODULE.select_curated(path, selection, set(), set())

    def test_curated_selection_rejects_duplicates_existing_sources_and_absent_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.export(directory)
            item = {"message_id": 1, "search_hint": "DISASTER", "quote": "inondation", "reason": "Piste."}
            for items, excluded, hashes in (([item, item], set(), set()), ([item], {1}, set()),
                                            ([item], set(), {MODULE.text_hash(self.text)}),
                                            ([dict(item, message_id=99)], set(), set())):
                with self.assertRaises(ValueError):
                    MODULE.select_curated(path, {"items": items}, excluded, hashes)


if __name__ == "__main__":
    unittest.main()
