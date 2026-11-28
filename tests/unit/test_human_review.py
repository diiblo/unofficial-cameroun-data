"""Intégration de décisions humaines sur des sources synthétiques."""

import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import unittest


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
SPEC = importlib.util.spec_from_file_location("apply_human_review", SCRIPTS / "apply_human_review.py")
MODULE = importlib.util.module_from_spec(SPEC)
sys.path.insert(0, str(SCRIPTS))
try:
    SPEC.loader.exec_module(MODULE)
finally:
    sys.path.pop(0)


class HumanReviewTests(unittest.TestCase):
    def setUp(self):
        text = "Récit synthétique."
        self.sample = [{"sample_id": "message-1", "raw_text": text, "stratum": "plain_text",
                        "text_sha256": hashlib.sha256(text.encode()).hexdigest()}]
        sample_bytes = MODULE.encoded(self.sample).encode()
        self.annotations = {"source_sample_sha256": MODULE.digest(sample_bytes), "records": [
            {"sample_id": "message-1", "text_sha256": self.sample[0]["text_sha256"], "annotation": {
                "status": "DRAFT", "annotation_method": "AI_PROPOSED", "annotator_id": None,
                "is_relevant": False, "events": [], "event_group_ids": [], "split": None,
                "notes": "Aucun fait.", "review_flags": ["human_review_required"]}}]}
        self.sources = {"source_export_sha256": "export-test", "messages": []}
        for identity, content in ((1, text), (2, "Récit synthétique. Suspect arrêté.")):
            self.sources["messages"].append({"message_id": identity, "raw_text": content,
                "date_raw": "2026-01-01", "published_unixtime": identity,
                "text_sha256": hashlib.sha256(content.encode()).hexdigest()})
        self.matching = {"source_export_sha256": "export-test", "pairs": [{
            "pair_id": "match-001", "left": {"message_id": 1, "event_focus": text, "evidence": [text]},
            "right": {"message_id": 2, "event_focus": text, "evidence": [text]}, "proposed_label": "SAME_EVENT",
            "status": "DRAFT", "annotation_method": "AI_PROPOSED", "annotator_id": None,
            "reason": "Même récit proposé.", "changes": [], "review_flags": ["human_review_required"], "split": None}]}
        self.matching["technical_summary"] = MODULE.validate_pairs(self.matching["pairs"], self.sources["messages"])
        summary = MODULE.validate_annotations(self.annotations, self.sample, sample_bytes)
        self.inputs = {"sample": sample_bytes, "annotations": MODULE.encoded(self.annotations).encode(),
                       "matching": MODULE.encoded(self.matching).encode(), "sources": MODULE.encoded(self.sources).encode(),
                       "annotation_report": (MODULE.render_annotations(self.annotations, self.sample, summary)
                                             + "\n- **1** : Valider.\n").encode(),
                       "pair_report": MODULE.render_pairs(self.matching, self.sources).encode()}
        self.plan = {"reviewer": "operator-test", "reviewed_on": "2026-11-22", "extraction": [
            {"sample_id": "message-1", "action": "CONFIRM", "reason": "Texte revu."}], "matching": [
            {"pair_id": "match-001", "action": "CONFIRM", "requested_label": "SAME_EVENT",
             "origin": "CONVERSATION", "reason": "Même récit confirmé."}]}
        self.refresh_hashes()

    def refresh_hashes(self):
        self.plan["input_sha256"] = {key: MODULE.digest(value) for key, value in self.inputs.items()}

    def apply(self):
        return MODULE.apply_review(self.inputs, self.plan)

    def test_applies_attributed_decisions_in_copies_with_provenance(self):
        original = copy.deepcopy(self.inputs)
        annotations, matching, ledger = self.apply()
        self.assertEqual(annotations["records"][0]["annotation"]["annotator_id"], "operator-test")
        self.assertEqual(annotations["status"], "HUMAN_REVIEWED")
        self.assertEqual(matching["technical_summary"]["human_validations"], 1)
        self.assertEqual(matching["status"], "HUMAN_REVIEWED")
        self.assertEqual(ledger["summary"]["pending_extraction"], 0)
        self.assertEqual(ledger["summary"]["pending_matching"], 0)
        self.assertEqual(self.inputs, original)
        self.assertEqual(ledger["plan_sha256"], MODULE.digest(MODULE.encoded(self.plan).encode()))

    def test_missing_or_misidentified_comment_cannot_be_confirmed(self):
        for replacement in ("", "- 9 : Valider."):
            self.inputs["annotation_report"] = self.inputs["annotation_report"].split(b"- **1**")[0] + replacement.encode()
            self.refresh_hashes()
            with self.assertRaisesRegex(ValueError, "commentaire absent ou mal attribué"):
                self.apply()

    def test_missing_heading_can_be_recovered_only_with_intact_contents_and_comment(self):
        self.inputs["annotation_report"] = self.inputs["annotation_report"].replace(b"## message-1", b"## message-")
        self.refresh_hashes()
        _, _, ledger = self.apply()
        self.assertTrue(ledger["extraction"][0]["heading_recovered"])

    def test_explicit_conversation_resolves_missing_comment(self):
        self.inputs["annotation_report"] = self.inputs["annotation_report"].split(b"- **1**")[0]
        self.refresh_hashes()
        self.plan["extraction"][0]["conversation_confirmation"] = "L’opérateur confirme l’exclusion."
        annotations, _, ledger = self.apply()
        self.assertEqual(annotations["status"], "HUMAN_REVIEWED")
        self.assertEqual(ledger["extraction"][0]["issues"], ["missing_comment"])

    def test_corrected_events_and_review_labels_still_require_sources(self):
        event = {"event_type": "OTHER_PUBLIC_SAFETY", "event_subtype": "OTHER", "event_date_raw": None,
                 "event_time_raw": None, "weapon_raw": None, "context_tags": [], "factual_summary": "Signalement.",
                 "location": {key: None for key in ("city_raw", "country_raw", "district_raw", "locality_raw", "neighborhood_raw", "region_raw")},
                 "impact": {key: None for key in ("death_count", "injured_count", "missing_count", "displaced_count", "arrested_count", "kidnapped_count", "rescued_count")},
                 "evidence": [{"field": field, "quote": "Récit synthétique."} for field in ("event_type", "event_subtype")]}
        label = {"event_index": 0, "label": "POWER_OUTAGE", "quote": "Récit synthétique."}
        self.plan["extraction"][0].update(action="CORRECT", annotation_patch={"is_relevant": True, "events": [event],
            "event_group_ids": ["test-group"], "review_labels": [label]})
        self.assertEqual(self.apply()[2]["summary"]["extraction"]["events"], 1)
        for field, value in (("quote", "Citation absente"), ("event_index", True), ("event_index", 1), ("label", "UNKNOWN")):
            old = label[field]
            label[field] = value
            with self.assertRaises(ValueError):
                self.apply()
            label[field] = old

    def test_correction_cannot_override_review_attribution(self):
        self.plan["extraction"][0].update(action="CORRECT", annotation_patch={"annotator_id": "autre"})
        with self.assertRaisesRegex(ValueError, "correction d’annotation"):
            self.apply()

    def test_review_version_cannot_escape_output_directory(self):
        self.plan["version"] = "../outside"
        with self.assertRaisesRegex(ValueError, "Version de revue"):
            self.apply()

    def test_changed_source_or_embedded_annotation_is_rejected(self):
        original = self.inputs["annotation_report"]
        for old, new, error in (("Récit synthétique.", "Autre récit.", "texte source"),
                                 ('"is_relevant": false', '"is_relevant": true', "annotation intégrée")):
            self.inputs["annotation_report"] = original.replace(old.encode(), new.encode())
            self.refresh_hashes()
            with self.assertRaisesRegex(ValueError, error):
                self.apply()

    def test_stale_inputs_and_duplicate_decisions_are_rejected(self):
        self.inputs["pair_report"] += b"\n"
        with self.assertRaisesRegex(ValueError, "Empreintes"):
            self.apply()
        self.refresh_hashes()
        self.plan["extraction"].append(copy.deepcopy(self.plan["extraction"][0]))
        with self.assertRaisesRegex(ValueError, "dupliquée"):
            self.apply()

    def test_unmarked_pair_is_not_a_report_approval(self):
        self.plan["matching"][0]["origin"] = "REPORT"
        with self.assertRaisesRegex(ValueError, "label explicite absent"):
            self.apply()

    def test_pending_human_label_is_recorded_without_adoption(self):
        self.inputs["pair_report"] += b"\n**001 : UPDATE**\n"
        self.refresh_hashes()
        self.plan["matching"][0].update(action="PENDING", requested_label="UPDATE", reason="Lien à étayer.")
        _, matching, ledger = self.apply()
        self.assertEqual(matching["pairs"][0]["status"], "DRAFT")
        self.assertEqual(matching["pairs"][0]["proposed_label"], "SAME_EVENT")
        self.assertEqual(ledger["matching"][0]["requested_label"], "UPDATE")
        self.assertEqual(ledger["summary"]["pending_matching"], 1)

    def test_update_requires_exact_quotes_even_with_a_human_plan(self):
        decision = self.plan["matching"][0]
        decision.update(action="RELABEL", requested_label="UPDATE", changes=[{
            "field": "investigation_status", "before_quote": "Suspect inconnu",
            "after_quote": "Suspect arrêté", "interpretation": "Arrestation rapportée."}])
        with self.assertRaisesRegex(ValueError, "preuve de changement"):
            self.apply()
        decision["changes"][0]["before_quote"] = "Récit synthétique."
        _, matching, _ = self.apply()
        self.assertEqual(matching["pairs"][0]["proposed_label"], "UPDATE")


if __name__ == "__main__":
    unittest.main()
