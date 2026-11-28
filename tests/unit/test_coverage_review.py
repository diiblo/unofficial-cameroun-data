"""Intégration du complément sur des textes fabriqués."""

import copy
import hashlib
import importlib.util
from pathlib import Path
import sys
import unittest


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
SPEC = importlib.util.spec_from_file_location("integrate_coverage_review", SCRIPTS / "integrate_coverage_review.py")
MODULE = importlib.util.module_from_spec(SPEC)
sys.path.insert(0, str(SCRIPTS))
try:
    SPEC.loader.exec_module(MODULE)
finally:
    sys.path.pop(0)


class CoverageReviewTests(unittest.TestCase):
    def setUp(self):
        text = "Un enfant est porté disparu."
        self.candidate = {"message_id": 2, "channel_id": 42, "raw_text": text,
            "text_sha256": MODULE.text_hash(text), "date_raw": "2026-01-01", "published_unixtime": 1767225600,
            "text_format": "string"}
        sample = [{"sample_id": "message-1", "message_id": 1, "raw_text": "Publicité.",
                   "text_sha256": MODULE.text_hash("Publicité."), "date_unixtime": "1767225600"}]
        empty = {"status": "VALIDATED", "annotation_method": "HUMAN_REVIEWED", "annotator_id": "test-operator",
            "is_relevant": False, "events": [], "event_group_ids": [], "split": None, "notes": "Exclu.", "review_flags": []}
        sample_bytes = MODULE.encoded(sample).encode()
        base = {"source_sample_sha256": hashlib.sha256(sample_bytes).hexdigest(), "records": [
            {"sample_id": "message-1", "text_sha256": sample[0]["text_sha256"], "annotation": empty}]}
        self.report = "## message-2\n\n```\n" + text + "\n```\n\nDécision humaine : Il est peut-être mort.\n"
        self.inputs = {"sample": sample_bytes, "annotations": MODULE.encoded(base).encode(),
                       "candidates": MODULE.encoded([self.candidate]).encode(), "report": self.report.encode()}
        self.plan = {"reviewer": "test-operator", "decisions": [{"message_id": 2,
            "comment": "Il est peut-être mort.", "resolution": "Hypothèse conservée sans bilan confirmé.",
            "annotation": copy.deepcopy(empty)}]}
        self.refresh_hashes()

    def refresh_hashes(self):
        self.plan["input_sha256"] = {key: hashlib.sha256(value).hexdigest() for key, value in self.inputs.items()}

    def test_merges_copies_and_keeps_original_review_and_provenance(self):
        original = copy.deepcopy(self.inputs)
        sample, merged, summary, audit = MODULE.integrate(self.inputs, self.plan)
        self.assertEqual(len(sample), 2)
        self.assertEqual(summary["validated"], 2)
        self.assertEqual(merged["status"], "HUMAN_REVIEWED")
        self.assertEqual(audit["validated_messages"], 2)
        self.assertEqual(merged["records"][1]["human_review"]["comment"], "Il est peut-être mort.")
        self.assertEqual(self.inputs, original)

    def test_hypothesis_does_not_automatically_fill_death_count_or_validate(self):
        e = {"event_type": "DISAPPEARANCE", "event_subtype": "MISSING_PERSON", "event_date_raw": None,
             "event_time_raw": None, "weapon_raw": None, "context_tags": [], "factual_summary": "Un enfant est recherché.",
             "location": {k: None for k in ("city_raw", "country_raw", "district_raw", "locality_raw", "neighborhood_raw", "region_raw")},
             "impact": {k: None for k in ("death_count", "injured_count", "missing_count", "displaced_count", "arrested_count", "kidnapped_count", "rescued_count")},
             "evidence": [{"field": f, "quote": "porté disparu"} for f in ("event_type", "event_subtype")]}
        self.plan["decisions"][0]["annotation"].update(status="DRAFT", annotation_method="AI_PROPOSED", annotator_id=None,
            is_relevant=True, events=[e], event_group_ids=["g1"], review_flags=["human_hypothesis_unconfirmed"])
        _, merged, summary, audit = MODULE.integrate(self.inputs, self.plan)
        self.assertIsNone(merged["records"][1]["annotation"]["events"][0]["impact"]["death_count"])
        self.assertEqual(summary["draft"], 1)
        self.assertEqual(audit["category_mentions"]["DISAPPEARANCE"], 0)

    def test_source_or_human_comment_changes_are_rejected(self):
        for report in (self.report.replace("Un enfant", "Un adulte"), self.report.replace("Il est peut-être mort.", "Autre décision.")):
            self.inputs["report"] = report.encode()
            self.refresh_hashes()
            with self.assertRaises(ValueError):
                MODULE.integrate(self.inputs, self.plan)

    def test_duplicate_decisions_and_wrong_review_actor_are_rejected(self):
        self.plan["decisions"].append(copy.deepcopy(self.plan["decisions"][0]))
        with self.assertRaises(ValueError):
            MODULE.integrate(self.inputs, self.plan)
        self.plan["decisions"].pop()
        self.plan["decisions"][0]["annotation"]["annotator_id"] = "other-operator"
        with self.assertRaises(ValueError):
            MODULE.integrate(self.inputs, self.plan)

    def test_empty_or_unanswered_report_does_not_approve_a_candidate(self):
        self.inputs["report"] = self.report.replace("Il est peut-être mort.", "à renseigner.").encode()
        self.refresh_hashes()
        with self.assertRaises(ValueError):
            MODULE.integrate(self.inputs, self.plan)


if __name__ == "__main__":
    unittest.main()
