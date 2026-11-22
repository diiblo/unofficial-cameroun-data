"""Groupes anti-fuite sur des sources synthétiques uniquement."""

import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import unittest


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
SPEC = importlib.util.spec_from_file_location("prepare_evaluation_groups", SCRIPTS / "prepare_evaluation_groups.py")
MODULE = importlib.util.module_from_spec(SPEC)
sys.path.insert(0, str(SCRIPTS))
try:
    SPEC.loader.exec_module(MODULE)
finally:
    sys.path.pop(0)


class EvaluationGroupsTests(unittest.TestCase):
    def setUp(self):
        def source(identity, text):
            return {"message_id": identity, "channel_id": 42, "raw_text": text,
                    "text_sha256": MODULE.digest(text.encode()), "published_unixtime": identity}
        self.sample = [dict(source(identity, text), sample_id=f"message-{identity}")
                       for identity, text in ((1, ""), (2, ""), (3, "Incident A"), (5, "Incident B"))]
        self.annotations = {"records": []}
        for item in self.sample:
            text = item["raw_text"]
            events = []
            if text:
                events = [{"event_type": "OTHER_PUBLIC_SAFETY", "event_subtype": "OTHER",
                    "event_date_raw": None, "event_time_raw": None, "weapon_raw": None, "context_tags": [],
                    "location": {k: None for k in ("city_raw", "country_raw", "district_raw", "locality_raw", "neighborhood_raw", "region_raw")},
                    "impact": {k: None for k in ("death_count", "injured_count", "missing_count", "displaced_count", "arrested_count", "kidnapped_count", "rescued_count")},
                    "factual_summary": "Signalement synthétique.",
                    "evidence": [{"field": f, "quote": text} for f in ("event_type", "event_subtype")]}]
            self.annotations["records"].append({"sample_id": item["sample_id"], "text_sha256": item["text_sha256"],
                "annotation": {"status": "VALIDATED", "annotation_method": "HUMAN_REVIEWED", "annotator_id": "test",
                    "is_relevant": bool(events), "events": events, "event_group_ids": ["shared"] if events else [],
                    "notes": "Revu.", "review_flags": [], "split": None}})
        self.sources = {"channel_id": 42, "source_export_sha256": "synthetic-export", "messages": [
            source(3, "Incident A"), source(4, "Incident C"), source(6, "Incident D")]}
        lookup = {s["message_id"]: s for s in self.sources["messages"]}
        self.matching = {"source_export_sha256": "synthetic-export", "pairs": []}
        for identity, left, right, label in (("pair-a", 3, 4, "DISTINCT_EVENT"), ("pair-b", 4, 6, "UNCERTAIN")):
            self.matching["pairs"].append({"pair_id": identity, "left": {"message_id": left,
                "event_focus": lookup[left]["raw_text"], "evidence": [lookup[left]["raw_text"]]},
                "right": {"message_id": right, "event_focus": lookup[right]["raw_text"], "evidence": [lookup[right]["raw_text"]]},
                "proposed_label": label, "status": "DRAFT", "annotation_method": "AI_PROPOSED", "annotator_id": None,
                "reason": "Comparaison à revoir.", "review_flags": [], "split": None, "changes": []})

    def inputs(self):
        sample = MODULE.encoded(self.sample).encode()
        sources = MODULE.encoded(self.sources).encode()
        self.annotations["source_sample_sha256"] = hashlib.sha256(sample).hexdigest()
        self.matching["sources_sha256"] = hashlib.sha256(sources).hexdigest()
        return {"sample": sample, "annotations": MODULE.encoded(self.annotations).encode(),
                "sources": sources, "matching": MODULE.encoded(self.matching).encode()}

    def test_transitive_links_span_both_tasks_even_for_negative_or_uncertain_pairs(self):
        result = MODULE.prepare(self.inputs())
        self.assertIn([3, 4, 5, 6], [g["message_ids"] for g in result["groups"]])
        self.assertEqual(result["summary"]["cross_task_messages"], 1)
        self.assertEqual(result["summary"]["holdout_messages"], 0)
        self.assertEqual(result["summary"]["matching_reference_pairs"], 0)
        self.assertEqual(result["status"], "NOT_FROZEN")
        self.assertTrue(all(node["split"] == "CALIBRATION" for node in result["memberships"]))

    def test_empty_texts_do_not_link_unrelated_messages(self):
        groups = [g["message_ids"] for g in MODULE.prepare(self.inputs())["groups"]]
        self.assertIn([1], groups)
        self.assertIn([2], groups)

    def test_identical_nonempty_text_links_different_ids(self):
        self.sample[1].update(raw_text="Incident A", text_sha256=MODULE.digest(b"Incident A"))
        self.annotations["records"][1]["text_sha256"] = self.sample[1]["text_sha256"]
        result = MODULE.prepare(self.inputs())
        self.assertIn([2, 3, 4, 5, 6], [g["message_ids"] for g in result["groups"]])

    def test_group_ids_do_not_depend_on_input_order(self):
        first = MODULE.prepare(self.inputs())["groups"]
        self.sample.reverse()
        self.annotations["records"].reverse()
        self.sources["messages"].reverse()
        self.matching["pairs"].reverse()
        self.assertEqual(first, MODULE.prepare(self.inputs())["groups"])

    def test_different_texts_for_same_id_or_different_channel_are_rejected(self):
        self.sources["messages"][0].update(raw_text="Incident A modifié", text_sha256=MODULE.digest("Incident A modifié".encode()))
        with self.assertRaisesRegex(ValueError, "contradictoire"):
            MODULE.prepare(self.inputs())
        self.sources["messages"][0].update(raw_text="Incident A", text_sha256=MODULE.digest(b"Incident A"), channel_id=99)
        with self.assertRaisesRegex(ValueError, "autre canal"):
            MODULE.prepare(self.inputs())

    def test_mixed_or_missing_partition_assignments_are_rejected(self):
        MODULE.validate_assignments([[1, 2], [3]], {1: "CALIBRATION", 2: "CALIBRATION", 3: "HOLDOUT"})
        for mapping in ({1: "CALIBRATION", 2: "HOLDOUT", 3: "HOLDOUT"}, {1: "CALIBRATION"}):
            with self.assertRaises(ValueError):
                MODULE.validate_assignments([[1, 2], [3]], mapping)
        with self.assertRaisesRegex(ValueError, "plusieurs groupes"):
            MODULE.validate_assignments([[1, 2], [2, 3]], {1: "CALIBRATION", 2: "CALIBRATION", 3: "CALIBRATION"})
        self.matching["pairs"][0]["split"] = "HOLDOUT"
        with self.assertRaisesRegex(ValueError, "explorée"):
            MODULE.prepare(self.inputs())

    def test_reserved_related_message_gets_no_reference_label(self):
        inputs = self.inputs()
        inputs["related_links"] = MODULE.encoded({"source_export_sha256": "synthetic-export", "links": [
            {"left_message_id": 5, "right_message_id": 99, "reason": "Suite possible."}]}).encode()
        result = MODULE.prepare(inputs)
        node = next(n for n in result["memberships"] if n["message_id"] == 99)
        self.assertIsNone(node["text_sha256"])
        self.assertFalse(node["extraction_reference"])
        self.assertEqual(node["matching_reference_pairs"], [])
        self.assertIn([3, 4, 5, 6, 99], [g["message_ids"] for g in result["groups"]])

    def test_draft_annotation_keeps_links_without_becoming_reference(self):
        annotation = self.annotations["records"][2]["annotation"]
        annotation.update(status="DRAFT", annotation_method="AI_PROPOSED", annotator_id=None)
        result = MODULE.prepare(self.inputs())
        node = next(n for n in result["memberships"] if n["message_id"] == 3)
        self.assertFalse(node["extraction_reference"])
        self.assertIn([3, 4, 5, 6], [g["message_ids"] for g in result["groups"]])


if __name__ == "__main__":
    unittest.main()
