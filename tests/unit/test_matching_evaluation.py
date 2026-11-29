"""Mesures non vacuement parfaites, exclusions des brouillons et diagnostic sans fuite."""

from contextlib import redirect_stdout
from copy import deepcopy
from hashlib import sha256
from io import StringIO
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from telegram_data.cli import main
from telegram_data.extraction import ExtractionError
from telegram_data.jobs import canonical_sha256
from telegram_data.matching_evaluation import MatchingEvaluationError, evaluate_matching_predictions, validate_benchmark
from telegram_data.matching_probe import run_pairwise_calibration, select_focus_candidate
from telegram_data.settings import Settings

SCRIPTS = Path(__file__).resolve().parents[2]/"scripts"
SPEC = importlib.util.spec_from_file_location("prepare_matching_evaluation",SCRIPTS/"prepare_matching_evaluation.py")
PREP = importlib.util.module_from_spec(SPEC)
sys.path.insert(0,str(SCRIPTS))
try:
    SPEC.loader.exec_module(PREP)
finally:
    sys.path.pop(0)


class MatchingEvaluationTests(unittest.TestCase):
    def setUp(self):
        labels = ["SAME_EVENT","UPDATE","DISTINCT_EVENT","UNCERTAIN","SAME_EVENT"]
        self.benchmark = {"schema_version":"matching-benchmark-v1","scope":"CALIBRATION","manifest_status":"NOT_FROZEN",
            "criteria_status":"PROPOSED","provenance":{key:"a"*64 for key in ("matching_sha256","sources_sha256","groups_sha256")},
            "pairs":[{"pair_id":f"case-{i}","label":label,"reference_sha256":str(i)*64,
                      "status":"VALIDATED" if i < 4 else "DRAFT","annotation_method":"HUMAN_REVIEWED" if i < 4 else "AI_PROPOSED",
                      "annotator_id":"synthetic-reviewer" if i < 4 else None,"group_id":f"group-{i}","split":"CALIBRATION",
                      "source_message_ids":[2*i,2*i+1]} for i,label in enumerate(labels)]}
        self.predictions = {"schema_version":"matching-predictions-v1","benchmark_sha256":canonical_sha256(self.benchmark),
            "mode":"PAIRWISE_SINGLE_NEIGHBOR","policy_id":"synthetic-policy","records":[
                {"pair_id":f"case-{i}","reference_sha256":str(i)*64,"status":"SUCCEEDED","decision":decision,
                 "requires_review":True,"target":"left" if i < 2 else None,"latency_ms":10*(i+1)}
                for i,decision in enumerate(("SAME_EVENT","UPDATE_PROPOSED","NEW_EVENT","REVIEW_REQUIRED"))]}

    def metrics(self):
        return evaluate_matching_predictions(self.benchmark,self.predictions)

    def test_manual_policy_has_no_measurable_automatic_precision_and_does_not_pass_a_gate(self):
        metrics = self.metrics()
        self.assertEqual(metrics["coverage"]["excluded_drafts"],1)
        self.assertEqual(metrics["proposals"]["decision_accuracy"],1)
        self.assertEqual(metrics["review"]["orientation_rate"],1)
        self.assertIsNone(metrics["automation"]["precision"])
        self.assertIsNone(metrics["automation"]["false_fusion_rate"])
        self.assertEqual(metrics["automation"]["false_fusions"],0)
        self.assertIsNone(metrics["accepted_impacts"]["accuracy"])
        self.assertIsNone(metrics["gate_passed"])

    def test_false_fusion_and_wrong_target_are_counted_separately_from_safe_proposals(self):
        self.predictions["records"][2].update(decision="SAME_EVENT",target="left",requires_review=False)
        self.predictions["records"][1]["target"] = "other"
        metrics = self.metrics()
        self.assertEqual(metrics["automation"]["false_fusions"],1)
        self.assertEqual(metrics["automation"]["precision"],0)
        self.assertEqual(metrics["automation"]["false_fusion_rate"],1)
        self.assertEqual(metrics["proposals"]["false_associations"],2)
        self.assertEqual(metrics["proposals"]["update_recall"],0)

    def test_missing_predictions_and_technical_errors_stay_in_the_accuracy_denominator(self):
        self.predictions["records"].pop(0)
        self.predictions["records"][0] = {"pair_id":"case-1","reference_sha256":"1"*64,"status":"FAILED","error_code":"EXTRACTION_FAILED"}
        metrics = self.metrics()
        self.assertEqual(metrics["coverage"]["missing_predictions"],1)
        self.assertEqual(metrics["coverage"]["technical_failures"],1)
        self.assertEqual(metrics["coverage"]["prediction_coverage"],.5)
        self.assertEqual(metrics["proposals"]["decision_accuracy"],.333333)
        self.assertEqual(metrics["proposals"]["update_recall"],0)

    def test_uncertain_reference_is_not_a_negative_label(self):
        self.predictions["records"][3].update(decision="SAME_EVENT",target="left",requires_review=False)
        metrics = self.metrics()
        self.assertEqual(metrics["automation"]["unresolved_automatic_actions"],1)
        self.assertEqual(metrics["automation"]["association_count"],0)
        self.assertEqual(metrics["proposals"]["association_count"],2)
        self.assertEqual(metrics["proposals"]["decision_accuracy"],1)

    def test_stale_duplicate_unknown_and_draft_predictions_are_refused(self):
        bad = []
        for changes in ({"pair_id":"case-4"},{"reference_sha256":"f"*64},{"requires_review":"false"},
                        {"decision":"REVIEW_REQUIRED","requires_review":False},{"latency_ms":float("nan")},
                        {"target":[]},{"decision":{}},{"status":[]}):
            prediction = deepcopy(self.predictions)
            prediction["records"][0].update(changes)
            bad.append(prediction)
        bad.append({**self.predictions,"records":self.predictions["records"]*2})
        bad.append({**self.predictions,"benchmark_sha256":"f"*64})
        for predictions in bad:
            with self.subTest(predictions=predictions),self.assertRaises(MatchingEvaluationError):
                evaluate_matching_predictions(self.benchmark,predictions)

    def test_holdout_requires_freezing_and_groups_cannot_conflict(self):
        for kind in ("scope","annotator","group"):
            benchmark = deepcopy(self.benchmark)
            if kind == "scope":
                benchmark["scope"] = "HOLDOUT"
            elif kind == "annotator":
                benchmark["pairs"][0]["annotator_id"] = None
            else:
                benchmark["pairs"][1]["source_message_ids"] = [0,3]
            with self.assertRaises(MatchingEvaluationError):
                validate_benchmark(benchmark)

    def test_no_validated_reference_is_not_perfect_and_latencies_are_real_samples(self):
        self.assertEqual(self.metrics()["latency_ms"],{"count":4,"p50":20,"p95":40,"max":40})
        self.benchmark["pairs"] = [self.benchmark["pairs"][-1]]
        self.predictions.update(benchmark_sha256=canonical_sha256(self.benchmark),records=[])
        metrics = self.metrics()
        self.assertIsNone(metrics["proposals"]["decision_accuracy"])
        self.assertIsNone(metrics["coverage"]["prediction_coverage"])

    def test_cli_is_offline_and_does_not_require_database_or_echo_bad_json(self):
        with tempfile.TemporaryDirectory() as folder:
            benchmark, predictions = Path(folder)/"benchmark.json", Path(folder)/"predictions.json"
            benchmark.write_text(json.dumps(self.benchmark))
            predictions.write_text(json.dumps(self.predictions))
            args = ["match","evaluate","--benchmark",str(benchmark),"--predictions",str(predictions),"--json"]
            with patch.dict("os.environ",{},clear=True),patch("psycopg.connect") as connect,redirect_stdout(StringIO()) as output:
                self.assertEqual(main(args),0)
                self.assertEqual(json.loads(output.getvalue())["status"],"CALIBRATION_DIAGNOSTIC")
                connect.assert_not_called()
                predictions.write_text('secret-canary')
                output.truncate(0)
                output.seek(0)
                self.assertEqual(main(args),1)
                self.assertNotIn("secret-canary",output.getvalue())


class MatchingPreparationTests(unittest.TestCase):
    def setUp(self):
        self.sources = {"channel_id":42,"source_export_sha256":"synthetic-export","messages":[
            {"message_id":i,"channel_id":42,"raw_text":f"Incident synthétique {i}.","published_unixtime":1773136800+i,
             "text_sha256":sha256(f"Incident synthétique {i}.".encode()).hexdigest()} for i in range(1,5)]}
        self.matching = {"source_export_sha256":"synthetic-export","pairs":[]}
        for i in range(2):
            pair = {"pair_id":f"pair-{i}","proposed_label":"SAME_EVENT","status":"VALIDATED" if i == 0 else "DRAFT",
                    "annotation_method":"HUMAN_REVIEWED" if i == 0 else "AI_PROPOSED","annotator_id":"synthetic-reviewer" if i == 0 else None,
                    "reason":"Test synthétique.","review_flags":[],"split":None,"changes":[]}
            for side,source in zip(("left","right"),self.sources["messages"][2*i:2*i+2]):
                pair[side] = {"message_id":source["message_id"],"event_focus":source["raw_text"],"evidence":[source["raw_text"]]}
            self.matching["pairs"].append(pair)

    def inputs(self):
        sources = json.dumps(self.sources).encode()
        self.matching["sources_sha256"] = sha256(sources).hexdigest()
        matching = json.dumps(self.matching).encode()
        groups = {"status":"NOT_FROZEN","source_export_sha256":"synthetic-export",
            "input_sha256":{"matching":sha256(matching).hexdigest(),"sources":sha256(sources).hexdigest()},
            "groups":[{"group_id":f"g{i}","split":"CALIBRATION","message_ids":[2*i+1,2*i+2]} for i in range(2)],
            "memberships":[{"message_id":s["message_id"],"channel_id":42,"text_sha256":s["text_sha256"],"split":"CALIBRATION"}
                           for s in self.sources["messages"]]}
        return {"matching":matching,"sources":sources,"groups":json.dumps(groups).encode()}

    def test_preparation_preserves_drafts_and_refuses_stale_groups(self):
        inputs = self.inputs()
        benchmark = PREP.prepare(inputs)
        self.assertEqual([pair["status"] for pair in benchmark["pairs"]],["VALIDATED","DRAFT"])
        groups = json.loads(inputs["groups"])
        groups["input_sha256"]["matching"] = "f"*64
        with self.assertRaises(ValueError):
            PREP.prepare({**inputs,"groups":json.dumps(groups).encode()})

    def test_probe_sends_only_validated_sources_to_extractor_and_no_labels_to_model(self):
        benchmark = PREP.prepare(self.inputs())
        extractor = SimpleNamespace(extract_message=lambda **kwargs:SimpleNamespace(candidates=[{}],latency_ms=1))
        embedder = SimpleNamespace(embed_texts=lambda texts:([[1,0] for _ in texts],"synthetic-digest",2))
        payload = {"event_type":"ACCIDENT","event_subtype":"ROAD","event_date":"2026-03-10","temporal_precision":"DAY",
                   "location":{"city":"Douala","region":"Littoral","location_precision":"CITY"},"impact":{},
                   "factual_summary":"Accident synthétique.","evidence":[]}
        with patch.object(extractor,"extract_message",wraps=extractor.extract_message) as extract, \
                patch("telegram_data.matching_probe.select_focus_candidate",return_value=payload):
            predictions = run_pairwise_calibration(benchmark,self.matching,self.sources,Settings(),extraction_provider=extractor,
                embedding_provider=embedder,extraction_digest="synthetic-digest")
            self.assertEqual(extract.call_count,2)
            for call in extract.call_args_list:
                self.assertNotIn("label",call.kwargs)
                self.assertIn(call.kwargs["message_id"],(1,2))
        metrics = evaluate_matching_predictions(benchmark,predictions)
        self.assertEqual(metrics["coverage"]["excluded_drafts"],1)
        self.assertEqual(metrics["proposals"]["decision_accuracy"],1)

    def test_probe_records_unresolved_focus_as_a_failure_instead_of_inventing_a_fact(self):
        benchmark = PREP.prepare(self.inputs())
        extractor = SimpleNamespace(extract_message=lambda **kwargs:SimpleNamespace(candidates=[],latency_ms=1))
        embedder = SimpleNamespace(embed_texts=lambda texts:self.fail("Aucun embedding attendu."))
        predictions = run_pairwise_calibration(benchmark,self.matching,self.sources,Settings(),extraction_provider=extractor,
            embedding_provider=embedder,extraction_digest="synthetic-digest")
        self.assertEqual(predictions["records"][0]["status"],"FAILED")
        metrics = evaluate_matching_predictions(benchmark,predictions)
        self.assertEqual(metrics["coverage"]["technical_failures"],1)
        self.assertEqual(metrics["proposals"]["decision_accuracy"],0)

    def test_unique_candidate_without_focus_evidence_remains_unresolved(self):
        candidate = SimpleNamespace(quality_status="AUTO_VALIDATED", normalized_json={
            "evidence": [{"start_offset": 8, "end_offset": 13}],
        })
        with patch("telegram_data.matching_probe.validate_and_normalize_candidate", return_value=candidate):
            with self.assertRaisesRegex(ValueError, "FOCUS_CANDIDATE_UNRESOLVED"):
                select_focus_candidate([{}], clean_text="cible. autre fait", focus="cible", published_at=None)

    def test_calibration_cache_reuses_successes_and_refuses_incompatible_content(self):
        benchmark = PREP.prepare(self.inputs())
        extractor = SimpleNamespace(prompt_version="extract-v2", extract_message=lambda **kwargs: SimpleNamespace(candidates=[{}], latency_ms=1))
        embedder = SimpleNamespace(embed_texts=lambda texts: ([[1, 0] for _ in texts], "synthetic-digest", 2))
        payload = {"event_type": "ACCIDENT", "event_subtype": "ROAD", "event_date": "2026-03-10",
                   "temporal_precision": "DAY", "location": {"city": "Douala", "region": "Littoral",
                   "location_precision": "CITY"}, "impact": {}, "factual_summary": "Accident synthétique.",
                   "evidence": []}
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(extractor, "extract_message", wraps=extractor.extract_message) as extract, \
                patch("telegram_data.matching_probe.select_focus_candidate", return_value=payload):
            cache = Path(folder) / "cache.json"
            def run():
                return run_pairwise_calibration(benchmark, self.matching, self.sources, Settings(),
                    extraction_provider=extractor, embedding_provider=embedder,
                    extraction_digest="synthetic-digest", cache_path=cache)
            run()
            self.assertEqual(extract.call_count, 2)
            run()
            self.assertEqual(extract.call_count, 2)
            saved = json.loads(cache.read_text())
            saved["entries"]["1"]["candidates"] = None
            cache.write_text(json.dumps(saved))
            with self.assertRaisesRegex(MatchingEvaluationError, "EXTRACTION_CACHE_INVALID"):
                run()
            self.assertEqual(extract.call_count, 2)
            self.assertEqual(json.loads(cache.read_text()), saved)
            saved["entries"]["1"]["candidates"] = [{}]
            saved["prompt_version"] = "extract-v1"
            cache.write_text(json.dumps(saved))
            with self.assertRaisesRegex(MatchingEvaluationError, "EXTRACTION_CACHE_INCOMPATIBLE"):
                run()
            self.assertEqual(extract.call_count, 2)
            self.assertEqual(json.loads(cache.read_text()), saved)
            saved["prompt_version"] = "extract-v2"
            saved["benchmark_sha256"] = "f" * 64
            cache.write_text(json.dumps(saved))
            with self.assertRaisesRegex(MatchingEvaluationError, "EXTRACTION_CACHE_INCOMPATIBLE"):
                run()
            self.assertEqual(extract.call_count, 2)
            self.assertEqual(json.loads(cache.read_text()), saved)

    def test_calibration_cache_records_failure_codes_and_skips_them_on_resume(self):
        benchmark = PREP.prepare(self.inputs())
        extractor = SimpleNamespace(prompt_version="extract-v2", extract_message=lambda **kwargs: self.fail("Remplacé par le mock."))
        embedder = SimpleNamespace(embed_texts=lambda texts: self.fail("Aucun embedding attendu."))
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(extractor, "extract_message", side_effect=ExtractionError(
                    "Contenu privé à ne pas écrire", error_code="OLLAMA_TIMEOUT")) as extract:
            cache = Path(folder) / "cache.json"
            run_pairwise_calibration(benchmark, self.matching, self.sources, Settings(),
                extraction_provider=extractor, embedding_provider=embedder,
                extraction_digest="synthetic-digest", cache_path=cache)
            saved = json.loads(cache.read_text())
            self.assertEqual(saved["entries"], {})
            self.assertEqual(saved["failures"], {"1": "OLLAMA_TIMEOUT", "2": "OLLAMA_TIMEOUT"})
            self.assertNotIn("Contenu privé", cache.read_text())
            extract.reset_mock()
            run_pairwise_calibration(benchmark, self.matching, self.sources, Settings(),
                extraction_provider=extractor, embedding_provider=embedder,
                extraction_digest="synthetic-digest", cache_path=cache)
            self.assertEqual(extract.call_count, 0)
            self.assertEqual(json.loads(cache.read_text())["failures"], saved["failures"])

    def test_limited_calibration_resumes_without_publishing_partial_metrics(self):
        benchmark = PREP.prepare(self.inputs())
        extractor = SimpleNamespace(prompt_version="extract-v2", extract_message=lambda **kwargs: SimpleNamespace(
            candidates=[{}], latency_ms=1))
        embedder = SimpleNamespace(embed_texts=lambda texts: ([[1, 0] for _ in texts], "synthetic-digest", 2))
        payload = {"event_type": "ACCIDENT", "event_subtype": "ROAD", "event_date": "2026-03-10",
                   "temporal_precision": "DAY", "location": {"city": "Douala", "region": "Littoral",
                   "location_precision": "CITY"}, "impact": {}, "factual_summary": "Accident synthétique.",
                   "evidence": []}
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(extractor, "extract_message", wraps=extractor.extract_message) as extract, \
                patch.object(embedder, "embed_texts", wraps=embedder.embed_texts) as embed, \
                patch("telegram_data.matching_probe.select_focus_candidate", return_value=payload):
            cache = Path(folder) / "cache.json"
            arguments = dict(extraction_provider=extractor, embedding_provider=embedder,
                             extraction_digest="synthetic-digest", cache_path=cache,
                             max_new_extractions=1)
            partial = run_pairwise_calibration(benchmark, self.matching, self.sources, Settings(), **arguments)
            self.assertEqual(partial, {"status": "PARTIAL_EXTRACTIONS", "new_extractions": 1,
                                       "successful_extractions": 1, "failed_extractions": 0,
                                       "remaining_unattempted": 1})
            self.assertEqual(extract.call_count, 1)
            embed.assert_not_called()
            self.assertEqual(list(Path(folder).glob(".extraction-cache-*")), [])
            predictions = run_pairwise_calibration(benchmark, self.matching, self.sources, Settings(), **arguments)
            self.assertEqual(extract.call_count, 2)
            self.assertEqual(predictions["records"][0]["status"], "SUCCEEDED")
            self.assertEqual(embed.call_count, 1)

    def test_failed_extraction_does_not_block_next_fresh_message(self):
        benchmark = PREP.prepare(self.inputs())
        extractor = SimpleNamespace(prompt_version="extract-v2", extract_message=lambda **kwargs: None)
        embedder = SimpleNamespace(embed_texts=lambda texts: self.fail("Aucun embedding attendu."))
        with tempfile.TemporaryDirectory() as folder, patch.object(extractor, "extract_message", side_effect=[
                ExtractionError("Délai dépassé", error_code="OLLAMA_TIMEOUT"),
                SimpleNamespace(candidates=[], latency_ms=1)]) as extract:
            arguments = dict(extraction_provider=extractor, embedding_provider=embedder,
                             extraction_digest="synthetic-digest", cache_path=Path(folder) / "cache.json",
                             max_new_extractions=1)
            partial = run_pairwise_calibration(benchmark, self.matching, self.sources, Settings(), **arguments)
            self.assertEqual(partial["status"], "PARTIAL_EXTRACTIONS")
            self.assertEqual(partial["remaining_unattempted"], 1)
            predictions = run_pairwise_calibration(benchmark, self.matching, self.sources, Settings(), **arguments)
            self.assertEqual(extract.call_count, 2)
            self.assertEqual(predictions["records"][0]["error_code"], "EXTRACTION_FAILED")
