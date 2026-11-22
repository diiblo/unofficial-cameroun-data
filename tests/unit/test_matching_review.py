"""Vérification des paires sur des messages synthétiques uniquement."""

import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
SPEC = importlib.util.spec_from_file_location("prepare_matching_review", SCRIPTS / "prepare_matching_review.py")
MODULE = importlib.util.module_from_spec(SPEC)
sys.path.insert(0, str(SCRIPTS))
try:
    SPEC.loader.exec_module(MODULE)
finally:
    sys.path.pop(0)


class MatchingReviewTests(unittest.TestCase):
    def setUp(self):
        self.messages = []
        for message_id, text in [(1, "Accident à Ville-A : 2 morts."),
                                 (2, "Accident à Ville-A : 3 morts. Arrestation du conducteur."),
                                 (3, "Accident à Ville-A : trois victimes.")]:
            self.messages.append({"message_id": message_id, "published_unixtime": message_id,
                                  "raw_text": text, "text_sha256": hashlib.sha256(text.encode()).hexdigest()})
        self.pairs = [self.pair("test-1", 1, 2)]

    @staticmethod
    def pair(pair_id, left, right, label="SAME_EVENT"):
        focus = "Accident à Ville-A"
        target = lambda message_id: {"message_id": message_id, "event_focus": focus, "evidence": [focus]}
        return {"pair_id": pair_id, "left": target(left), "right": target(right),
                "proposed_label": label, "status": "DRAFT", "annotation_method": "AI_PROPOSED",
                "annotator_id": None, "reason": "Proposition à revoir.", "review_flags": [],
                "changes": [], "split": None}

    def validate(self):
        used = {pair[side]["message_id"] for pair in self.pairs for side in ("left", "right")}
        return MODULE.validate_pairs(self.pairs, [message for message in self.messages if message["message_id"] in used])

    def test_valid_drafts_have_no_human_validation_or_assigned_split(self):
        result = self.validate()
        self.assertEqual(result["pairs"], 1)
        self.assertEqual(result["drafts"], 1)
        self.assertEqual(result["human_validations"], 0)
        self.assertEqual(result["assigned_components"], 0)

    def test_fabricated_focus_or_evidence_is_rejected(self):
        self.pairs[0]["left"]["event_focus"] = "Fait inexistant"
        with self.assertRaisesRegex(ValueError, "passage cible"):
            self.validate()
        self.pairs[0]["left"]["event_focus"] = "Accident à Ville-A"
        self.pairs[0]["right"]["evidence"] = ["Citation inventée"]
        with self.assertRaisesRegex(ValueError, "citation absente"):
            self.validate()

    def test_duplicate_reverse_comparison_is_rejected(self):
        self.pairs.append(self.pair("test-2", 2, 1))
        with self.assertRaisesRegex(ValueError, "comparaison dupliquée"):
            self.validate()

    def test_two_facts_in_one_message_are_separate_targets(self):
        distinct = self.pair("test-2", 1, 2, "DISTINCT_EVENT")
        distinct["right"] = {"message_id": 2, "event_focus": "Arrestation du conducteur",
                             "evidence": ["Arrestation du conducteur"]}
        self.pairs.append(distinct)
        self.assertEqual(self.validate()["labels"]["DISTINCT_EVENT"], 1)

    def test_transitive_same_fact_cannot_also_be_distinct(self):
        self.pairs.extend([self.pair("test-2", 2, 3), self.pair("test-3", 1, 3, "DISTINCT_EVENT")])
        with self.assertRaisesRegex(ValueError, "contradiction"):
            self.validate()

    def test_linked_messages_cannot_cross_partitions(self):
        self.pairs[0]["split"] = "CALIBRATION"
        other = self.pair("test-2", 2, 3, "UNCERTAIN")
        other["split"] = "HOLDOUT"
        self.pairs.append(other)
        with self.assertRaisesRegex(ValueError, "deux partitions"):
            self.validate()

    def update_pair(self):
        self.pairs[0]["proposed_label"] = "UPDATE"
        self.pairs[0]["changes"] = [{"field": "impact.death_count", "before_quote": "2 morts",
                                    "after_quote": "3 morts", "interpretation": "Proposition de bilan révisé."}]

    def test_update_requires_sourced_change(self):
        self.update_pair()
        self.assertEqual(self.validate()["labels"]["UPDATE"], 1)
        self.pairs[0]["changes"][0]["after_quote"] = "5 morts"
        with self.assertRaisesRegex(ValueError, "preuve de changement"):
            self.validate()

    def test_update_cannot_point_back_to_earlier_publication(self):
        self.update_pair()
        self.messages[1]["published_unixtime"] = 0
        with self.assertRaisesRegex(ValueError, "publication antérieure"):
            self.validate()

    def test_preparation_cannot_claim_human_approval(self):
        self.pairs[0].update(status="VALIDATED", annotation_method="HUMAN_REVIEWED", annotator_id="operator-test")
        with self.assertRaisesRegex(ValueError, "proposition IA"):
            self.validate()

    def test_review_accepts_attributed_human_decision_and_counts_statuses(self):
        self.pairs[0].update(status="VALIDATED", annotation_method="HUMAN_REVIEWED", annotator_id="operator-test")
        result = MODULE.validate_pairs(self.pairs, self.messages[:2], allow_human=True)
        self.assertEqual(result["human_validations"], 1)
        self.assertEqual(result["drafts"], 0)
        for actor in (None, "", "   "):
            self.pairs[0]["annotator_id"] = actor
            with self.assertRaisesRegex(ValueError, "non attribuée"):
                MODULE.validate_pairs(self.pairs, self.messages[:2], allow_human=True)

    def test_reviewed_update_still_requires_exact_source_quotes(self):
        self.update_pair()
        self.pairs[0].update(status="VALIDATED", annotation_method="HUMAN_REVIEWED", annotator_id="operator-test")
        self.pairs[0]["changes"][0]["before_quote"] = "Suspect non identifié"
        with self.assertRaisesRegex(ValueError, "preuve de changement"):
            MODULE.validate_pairs(self.pairs, self.messages[:2], allow_human=True)

    def test_tampered_message_hash_is_rejected(self):
        self.messages[0]["raw_text"] += " Modification."
        with self.assertRaisesRegex(ValueError, "Empreinte"):
            self.validate()

    def test_prepare_uses_root_channel_and_rejects_wrong_export(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "synthetic.json"
            path.write_text(json.dumps({"messages": [
                {"id": message["message_id"], "date_unixtime": str(message["published_unixtime"]),
                 "text": message["raw_text"]} for message in self.messages[:2]], "id": 42}))
            selection = {"source_export_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                         "pairs": self.pairs, "dataset_version": "synthetic-v1"}
            sources, dataset, summary = MODULE.prepare(path, selection)
            self.assertEqual(sources["channel_id"], 42)
            self.assertEqual(summary["source_messages"], 2)
            self.assertEqual(dataset["sources_sha256"], hashlib.sha256(MODULE.encoded(sources).encode()).hexdigest())
            selection["source_export_sha256"] = "stale"
            with self.assertRaisesRegex(ValueError, "Empreinte"):
                MODULE.prepare(path, selection)

    def test_conflicting_output_is_preserved_without_partial_write(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            existing = folder / "annotation.json"
            existing.write_text("Travail humain")
            with self.assertRaisesRegex(ValueError, "Sortie existante différente"):
                MODULE.write_outputs(folder, {"new.json": "Nouveau", "annotation.json": "Remplacement"})
            self.assertEqual(existing.read_text(), "Travail humain")
            self.assertFalse((folder / "new.json").exists())


if __name__ == "__main__":
    unittest.main()
