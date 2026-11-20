"""Contrôles d'annotations synthétiques ; aucune source personnelle."""

import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "scripts/annotation_review.py"
SPEC = importlib.util.spec_from_file_location("annotation_review", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class AnnotationReviewTests(unittest.TestCase):
    def setUp(self):
        text = "Un accident de la route à Ville-Test a fait 2 morts."
        self.sample = [{"sample_id": "test-1", "raw_text": text,
                        "text_sha256": hashlib.sha256(text.encode()).hexdigest()}]
        self.source_bytes = json.dumps(self.sample).encode()
        proof = lambda field: {"field": field, "quote": text}
        event = {
            "event_type": "ACCIDENT", "event_subtype": "ROAD", "event_date_raw": None,
            "event_time_raw": None, "location": dict.fromkeys(MODULE.LOCATION_FIELDS),
            "impact": dict.fromkeys(MODULE.IMPACT_FIELDS), "context_tags": [],
            "weapon_raw": None, "factual_summary": "Selon le message, un accident a fait deux morts.",
            "evidence": [proof("event_type"), proof("event_subtype"), proof("impact.death_count")],
        }
        event["impact"]["death_count"] = 2
        self.dataset = {"source_sample_sha256": hashlib.sha256(self.source_bytes).hexdigest(),
                        "records": [{"sample_id": "test-1", "text_sha256": self.sample[0]["text_sha256"],
                            "annotation": {"status": "DRAFT", "annotation_method": "AI_PROPOSED",
                                "annotator_id": None, "is_relevant": True, "events": [event],
                                "notes": "À relire.", "review_flags": [],
                                "event_group_ids": ["draft-test"], "split": None}}]}

    def validate(self):
        return MODULE.validate_annotations(self.dataset, self.sample, self.source_bytes)

    def test_draft_stays_separate_from_human_validation(self):
        summary = self.validate()
        self.assertEqual(summary["draft"], 1)
        self.assertNotIn("validated", summary)
        self.assertEqual(summary["events"], 1)

    def test_fabricated_or_missing_evidence_is_rejected(self):
        event = self.dataset["records"][0]["annotation"]["events"][0]
        event["evidence"][0]["quote"] = "Une citation inventée"
        with self.assertRaisesRegex(ValueError, "citation absente"):
            self.validate()
        event["evidence"] = []
        with self.assertRaisesRegex(ValueError, "sans preuve"):
            self.validate()

    def test_incompatible_subtype_and_extra_field_are_rejected(self):
        event = self.dataset["records"][0]["annotation"]["events"][0]
        event["event_subtype"] = "HOMICIDE"
        with self.assertRaises(ValueError):
            self.validate()
        event["event_subtype"] = "ROAD"
        event["event_id"] = "invented-id"
        with self.assertRaises(ValueError):
            self.validate()

    def test_boolean_or_negative_impact_is_rejected(self):
        impact = self.dataset["records"][0]["annotation"]["events"][0]["impact"]
        for count in (True, -1, 1.5, "2"):
            with self.subTest(count=count):
                impact["death_count"] = count
                with self.assertRaises(ValueError):
                    self.validate()

    def test_source_changes_and_unknown_references_are_rejected(self):
        self.dataset["source_sample_sha256"] = "stale"
        with self.assertRaisesRegex(ValueError, "Empreinte"):
            self.validate()
        self.dataset["source_sample_sha256"] = hashlib.sha256(self.source_bytes).hexdigest()
        self.dataset["records"][0]["sample_id"] = "unknown"
        with self.assertRaises(ValueError):
            self.validate()

    def test_duplicate_and_incomplete_coverage_are_rejected(self):
        self.dataset["records"].append(copy.deepcopy(self.dataset["records"][0]))
        with self.assertRaises(ValueError):
            self.validate()
        self.dataset["records"] = []
        with self.assertRaisesRegex(ValueError, "Couverture"):
            self.validate()

    def test_unresolved_case_is_not_a_negative_label(self):
        annotation = self.dataset["records"][0]["annotation"]
        annotation.update(is_relevant=None, events=None, event_group_ids=[], review_flags=["scope_boundary"])
        summary = self.validate()
        self.assertEqual(summary["unresolved"], 1)
        self.assertNotIn("not_relevant", summary)
        annotation["review_flags"] = []
        with self.assertRaises(ValueError):
            self.validate()

    def test_false_human_validation_is_rejected(self):
        annotation = self.dataset["records"][0]["annotation"]
        annotation["status"] = "VALIDATED"
        with self.assertRaises(ValueError):
            self.validate()
        annotation.update(annotation_method="HUMAN_REVIEWED", annotator_id="operator-test")
        self.assertEqual(self.validate()["validated"], 1)

    def test_same_fact_cannot_leak_across_partitions(self):
        second_source = copy.deepcopy(self.sample[0])
        second_source["sample_id"] = "test-2"
        self.sample.append(second_source)
        self.source_bytes = json.dumps(self.sample).encode()
        self.dataset["source_sample_sha256"] = hashlib.sha256(self.source_bytes).hexdigest()
        second_record = copy.deepcopy(self.dataset["records"][0])
        second_record["sample_id"] = "test-2"
        self.dataset["records"][0]["annotation"]["split"] = "CALIBRATION"
        second_record["annotation"]["split"] = "HOLDOUT"
        self.dataset["records"].append(second_record)
        with self.assertRaisesRegex(ValueError, "deux partitions"):
            self.validate()

    def test_source_markdown_is_fenced_as_literal_text(self):
        result = MODULE.fenced("```\n# Titre contenu dans la source")
        self.assertTrue(result.startswith("````\n"))
        self.assertTrue(result.endswith("\n````"))


if __name__ == "__main__":
    unittest.main()
