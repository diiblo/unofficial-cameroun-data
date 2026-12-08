"""Contrôles unitaires du fournisseur d’extraction Ollama, du schéma JSON, du chunking et des preuves (Gate 5)."""

import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.error import URLError

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))
try:
    from telegram_data import extraction
    from telegram_data.settings import Settings
finally:
    sys.path.pop(0)


def make_valid_event(
    *,
    event_type: str = "ACCIDENT",
    event_subtype: str | None = "ROAD",
    city_raw: str | None = "Yaoundé",
    death_count: int | None = 2,
    quote_type: str = "accident de la circulation",
    quote_city: str = "Yaoundé",
    quote_deaths: str = "2 morts",
) -> dict:
    location = {k: None for k in extraction.LOCATION_FIELDS}
    location["city_raw"] = city_raw
    impact = {k: None for k in extraction.IMPACT_FIELDS}
    impact["death_count"] = death_count
    evidence = [{"field": "event_type", "quote": quote_type}]
    if event_subtype is not None:
        evidence.append({"field": "event_subtype", "quote": quote_type})
    if city_raw is not None:
        evidence.append({"field": "location.city_raw", "quote": quote_city})
    if death_count is not None:
        evidence.append({"field": "impact.death_count", "quote": quote_deaths})
    return {
        "event_type": event_type,
        "event_subtype": event_subtype,
        "event_date_raw": None,
        "event_time_raw": None,
        "location": location,
        "impact": impact,
        "context_tags": [],
        "weapon_raw": None,
        "factual_summary": "Selon le message, un accident a causé deux morts à Yaoundé.",
        "evidence": evidence,
    }


class ExtractionUnitTests(unittest.TestCase):
    def test_ollama_timeout_is_distinct_from_unreachable_service(self):
        provider = extraction.OllamaExtractionProvider(Settings())
        for failure, expected in ((TimeoutError(), "OLLAMA_TIMEOUT"),
                                  (URLError(TimeoutError()), "OLLAMA_TIMEOUT"),
                                  (URLError("connection refused"), "OLLAMA_UNREACHABLE")):
            with self.subTest(expected=expected), patch("telegram_data.extraction.build_opener") as opener:
                opener.return_value.open.side_effect = failure
                with self.assertRaises(extraction.ExtractionError) as error:
                    provider._call_ollama_generate("Texte synthétique")
                self.assertEqual(error.exception.error_code, expected)

    def test_packaged_taxonomy_matches_repository_taxonomy(self):
        from importlib.resources import files
        repo_taxonomy = (ROOT / "taxonomy" / "v3.json").read_text(encoding="utf-8").strip()
        pkg_taxonomy = files("telegram_data").joinpath("taxonomy/v3.json").read_text(encoding="utf-8").strip()
        self.assertEqual(repo_taxonomy, pkg_taxonomy)
        loaded = extraction.load_taxonomy()
        self.assertEqual(loaded["version"], "3")
        self.assertEqual(len(loaded["event_types"]), 8)

    def test_json_schema_and_prompts_cover_taxonomy_and_strict_rules(self):
        schema = extraction.build_extraction_json_schema()
        self.assertFalse(schema["additionalProperties"])
        item_schema = schema["properties"]["events"]["items"]
        self.assertFalse(item_schema["additionalProperties"])
        self.assertEqual(set(item_schema["required"]), set(extraction.EVENT_FIELDS))

        sys_prompt = extraction.build_extraction_system_prompt()
        for category in ("CRIME", "ARMED_CONFLICT", "DISASTER", "OTHER_PUBLIC_SAFETY"):
            self.assertIn(category, sys_prompt)
        user_prompt = extraction.build_extraction_user_prompt(
            42, "Texte de test", published_at="2026-01-10T08:30:00+00:00", chunk_index=1, total_chunks=3
        )
        self.assertIn("message_id : 42", user_prompt)
        self.assertIn("Segment : 2/3", user_prompt)

    def test_validate_extraction_payload_enriches_exact_unicode_offsets(self):
        text = "Alerte 🚨 : un grave accident de la circulation à Yaoundé a fait 2 morts."
        ev = make_valid_event()
        payload = {"message_id": "101", "is_relevant": True, "events": [ev]}
        is_rel, validated = extraction.validate_extraction_payload(payload, text, expected_message_id=101)
        self.assertTrue(is_rel)
        self.assertEqual(len(validated), 1)
        for proof in validated[0]["evidence"]:
            start, end = proof["start_offset"], proof["end_offset"]
            self.assertEqual(text[start:end], proof["quote"])

        # Cas 0 événement
        empty_payload = {"message_id": "102", "is_relevant": False, "events": []}
        is_rel0, validated0 = extraction.validate_extraction_payload(empty_payload, text, expected_message_id="102")
        self.assertFalse(is_rel0)
        self.assertEqual(validated0, [])

    def test_validate_extraction_payload_rejects_invalid_taxonomy_fabricated_quotes_and_missing_proofs(self):
        text = "Un accident de la circulation à Yaoundé a fait 2 morts."
        base_ev = make_valid_event()

        # 1. Incohérence is_relevant / events
        with self.assertRaises(extraction.ExtractionError) as err:
            extraction.validate_extraction_payload({"message_id": "1", "is_relevant": False, "events": [base_ev]}, text)
        self.assertEqual(err.exception.error_code, "RELEVANCE_EVENTS_INCONSISTENT")

        # 2. Sous-type incompatible avec event_type
        bad_sub = copy.deepcopy(base_ev)
        bad_sub["event_subtype"] = "HOMICIDE"
        with self.assertRaises(extraction.ExtractionError) as err:
            extraction.validate_extraction_payload({"message_id": "1", "is_relevant": True, "events": [bad_sub]}, text)
        self.assertEqual(err.exception.error_code, "INCOMPATIBLE_EVENT_SUBTYPE")

        # 3. Impact booléen ou négatif
        for bad_count in (True, -1):
            bad_imp = copy.deepcopy(base_ev)
            bad_imp["impact"]["death_count"] = bad_count
            with self.assertRaises(extraction.ExtractionError) as err:
                extraction.validate_extraction_payload({"message_id": "1", "is_relevant": True, "events": [bad_imp]}, text)
            self.assertEqual(err.exception.error_code, "INVALID_IMPACT_VALUE")

        # 4. Citation inventée absente du texte source
        fab = copy.deepcopy(base_ev)
        fab["evidence"][0]["quote"] = "citation totalement inventée"
        fab["evidence"][1]["quote"] = "citation totalement inventée"
        with self.assertRaises(extraction.ExtractionError) as err:
            extraction.validate_extraction_payload(
                {"message_id": "1", "is_relevant": True, "events": [fab]},
                "Un événement routier à Yaoundé a fait 2 victimes.",
            )
        self.assertEqual(err.exception.error_code, "FABRICATED_EVIDENCE_QUOTE")

        # 5. Champ critique renseigné sans preuve correspondante
        unbacked = copy.deepcopy(base_ev)
        unbacked["impact"]["death_count"] = None
        unbacked["evidence"] = [e for e in unbacked["evidence"] if e["field"] != "impact.death_count"]
        unbacked["impact"]["injured_count"] = 5
        with self.assertRaises(extraction.ExtractionError) as err:
            extraction.validate_extraction_payload({"message_id": "1", "is_relevant": True, "events": [unbacked]}, text)
        self.assertEqual(err.exception.error_code, "UNSUPPORTED_CRITICAL_FIELDS")

    def test_evidence_cannot_be_reanchored_to_a_different_impact_or_concatenated_words(self):
        text = "Un accident de la circulation à Yaoundé a fait 2 morts."
        event = make_valid_event(death_count=3, quote_deaths="3 morts")
        with self.assertRaises(extraction.ExtractionError) as error:
            extraction.validate_extraction_payload({"message_id": "1", "is_relevant": True, "events": [event]}, text)
        self.assertEqual(error.exception.error_code, "FABRICATED_EVIDENCE_QUOTE")

        with self.assertRaises(extraction.ExtractionError) as error:
            extraction.locate_quote_offsets("mortblessé", "mort blessé")
        self.assertEqual(error.exception.error_code, "FABRICATED_EVIDENCE_QUOTE")
        source = "victime torturée,maltraitée"
        start, end = extraction.locate_quote_offsets(source, "torturée, maltraitée")
        self.assertEqual(source[start:end], "torturée,maltraitée")

    def test_long_message_chunking_preserves_offsets_and_reconciles_local_candidates(self):
        intro = "Premier fait : un accident de la circulation à Yaoundé a fait 2 morts.\n\n"
        filler = ("Contexte intermédiaire sans autre incident particulier sur cet axe routier. " * 35) + "\n\n"
        overlap_fact = "Rappel à la frontière : un incendie industriel à Douala a ravagé un entrepôt.\n\n"
        outro = "Dernier fait distinct : une inondation à Maroua a déplacé 30 personnes."
        full_text = intro + filler + overlap_fact + filler + outro
        self.assertGreater(len(full_text), 4000)

        chunks = extraction.chunk_clean_text(
            full_text, source_message_id=77, max_chunk_chars=1800, overlap_chars=300
        )
        self.assertGreaterEqual(len(chunks), 3)
        for chunk in chunks:
            self.assertEqual(full_text[chunk.start_offset:chunk.end_offset], chunk.text)

        # Simuler l'extraction de l'accident dans le chunk 0, de l'incendie dans deux chunks chevauchants, et de l'inondation dans le dernier chunk
        tax = extraction.load_taxonomy()
        ev_road = extraction.validate_and_enrich_event_candidate(
            make_valid_event(), full_text, tax, chunk_start=chunks[0].start_offset, chunk_end=chunks[0].end_offset
        )
        ev_fire_a = extraction.validate_and_enrich_event_candidate(
            make_valid_event(
                event_type="ACCIDENT",
                event_subtype="FIRE",
                city_raw="Douala",
                death_count=None,
                quote_type="incendie industriel",
                quote_city="Douala",
            ),
            full_text,
            tax,
        )
        ev_fire_b = copy.deepcopy(ev_fire_a)
        ev_flood = extraction.validate_and_enrich_event_candidate(
            make_valid_event(
                event_type="DISASTER",
                event_subtype="FLOOD",
                city_raw="Maroua",
                death_count=None,
                quote_type="inondation",
                quote_city="Maroua",
            ),
            full_text,
            tax,
        )

        reconciled = extraction.reconcile_chunk_candidates([[ev_road, ev_fire_a], [ev_fire_b, ev_flood]])
        self.assertEqual(len(reconciled), 3)
        self.assertEqual([c["event_subtype"] for c in reconciled], ["ROAD", "FIRE", "FLOOD"])

    def test_provider_skips_llm_on_service_or_empty_messages_and_parses_valid_output(self):
        settings = Settings.from_env({})
        provider = extraction.OllamaExtractionProvider(settings)

        with patch.object(provider, "_call_ollama_generate") as mock_call:
            res_service = provider.extract_message(
                source_message_id=1, message_id=10, clean_text="Texte de service", message_type="service"
            )
            res_empty = provider.extract_message(
                source_message_id=2, message_id=11, clean_text="   \n ", message_type="message"
            )
            mock_call.assert_not_called()
            self.assertFalse(res_service.is_relevant)
            self.assertEqual(res_service.candidates, [])
            self.assertFalse(res_empty.is_relevant)
            self.assertEqual(res_empty.candidates, [])

        text = "Un accident de la circulation à Yaoundé a fait 2 morts."
        model_json = {"message_id": "12", "is_relevant": True, "events": [make_valid_event()]}
        ollama_envelope = {"model": settings.extraction_model, "done": True, "response": __import__("json").dumps(model_json)}
        with patch.object(provider, "_call_ollama_generate", return_value=ollama_envelope):
            res_valid = provider.extract_message(
                source_message_id=3, message_id=12, clean_text=text, message_type="message"
            )
        self.assertTrue(res_valid.is_relevant)
        self.assertEqual(len(res_valid.candidates), 1)
        self.assertEqual(res_valid.candidates[0]["impact"]["death_count"], 2)

    def test_provider_repairs_unproven_impacts_but_keeps_required_event_proof(self):
        settings = Settings.from_env({})
        provider = extraction.OllamaExtractionProvider(settings)
        text = "Un accident de la circulation à Yaoundé a fait 2 morts."

        def extract(event):
            payload = {"message_id": "12", "is_relevant": True, "events": [event]}
            envelope = {"model": settings.extraction_model, "done": True, "response": __import__("json").dumps(payload)}
            with patch.object(provider, "_call_ollama_generate", return_value=envelope) as call:
                result = provider.extract_message(source_message_id=3, message_id=12, clean_text=text)
            call.assert_called_once()
            return result

        fabricated_count = make_valid_event()
        fabricated_count["evidence"][-1]["quote"] = "3 morts"
        result = extract(fabricated_count)
        self.assertIsNone(result.candidates[0]["impact"]["death_count"])
        self.assertEqual(len(result.raw_output["chunks"][0]["repair_actions"]), 2)
        self.assertEqual(result.raw_output["chunks"][0]["output"]["events"][0]["impact"]["death_count"], 2)

        unsupported_count = make_valid_event()
        unsupported_count["impact"]["injured_count"] = 5
        result = extract(unsupported_count)
        self.assertEqual(result.candidates[0]["impact"]["death_count"], 2)
        self.assertIsNone(result.candidates[0]["impact"]["injured_count"])

        missing_event_proof = make_valid_event(event_subtype=None, death_count=None)
        missing_event_proof["evidence"][0]["quote"] = "citation inventée"
        with self.assertRaises(extraction.ExtractionError) as error:
            extract(missing_event_proof)
        self.assertEqual(error.exception.error_code, "FABRICATED_EVIDENCE_QUOTE")

    def test_evaluation_metrics_ignore_drafts_and_check_targets(self):
        text1 = "Un accident de la circulation à Yaoundé a fait 2 morts."
        text2 = "Bonjour à tous."
        sample = [
            {"sample_id": "s1", "raw_text": text1},
            {"sample_id": "s2", "raw_text": text2},
            {"sample_id": "s3-draft", "raw_text": text2},
        ]
        ev1 = make_valid_event()
        dataset = {
            "records": [
                {
                    "sample_id": "s1",
                    "annotation": {
                        "status": "VALIDATED",
                        "annotation_method": "HUMAN_REVIEWED",
                        "is_relevant": True,
                        "events": [ev1],
                    },
                },
                {
                    "sample_id": "s2",
                    "annotation": {
                        "status": "VALIDATED",
                        "annotation_method": "HUMAN_REVIEWED",
                        "is_relevant": False,
                        "events": [],
                    },
                },
                {
                    "sample_id": "s3-draft",
                    "annotation": {
                        "status": "DRAFT",
                        "annotation_method": "AI_PROPOSED",
                        "is_relevant": False,
                        "events": [],
                    },
                },
            ]
        }
        predictions = {
            "s1": {"latency_ms": 1200, "payload": {"message_id": "s1", "is_relevant": True, "events": [ev1]}},
            "s2": {"latency_ms": 400, "payload": {"message_id": "s2", "is_relevant": False, "events": []}},
        }
        report = extraction.evaluate_extraction_predictions(
            sample_records=sample,
            annotation_dataset=dataset,
            predictions_by_sample_id=predictions,
        )
        self.assertEqual(report["evaluated_messages"], 2)
        self.assertEqual(report["skipped_draft_messages"], 1)
        self.assertEqual(report["schema_compliance_rate"], 1.0)
        self.assertEqual(report["evidence_exact_quote_rate"], 1.0)
        self.assertEqual(report["null_impact_preservation_rate"], 1.0)
        self.assertEqual(report["relevance"]["f1"], 1.0)
        self.assertTrue(all(report["proposed_targets_check"].values()))

    def test_cli_extract_smoke_reports_status_and_handles_errors(self):
        from contextlib import redirect_stdout
        from io import StringIO
        import json
        from telegram_data.cli import main

        sample_report = {
            "status": "OK",
            "model": "qwen2.5:7b",
            "prompt_version": "extract-v1",
            "schema_version": "event-candidate-v1",
            "cases": [{"case": "zero_event", "expected_candidates": 0, "extracted_candidates": 0}],
            "holdout_evaluated": False,
        }
        stdout = StringIO()
        with patch.dict("os.environ", {}, clear=True), \
                patch.object(extraction, "run_extraction_contract_smoke", return_value=sample_report), \
                redirect_stdout(stdout):
            self.assertEqual(main(["extract-smoke", "--json"]), 0)
        self.assertEqual(json.loads(stdout.getvalue())["status"], "OK")

        stdout = StringIO()
        with patch.dict("os.environ", {}, clear=True), \
                patch.object(extraction, "run_extraction_contract_smoke",
                             side_effect=extraction.ExtractionError("Échec test", error_code="SMOKE_COUNT_MISMATCH")), \
                redirect_stdout(stdout):
            self.assertEqual(main(["extract-smoke", "--json"]), 1)
        self.assertEqual(json.loads(stdout.getvalue())["error_code"], "SMOKE_COUNT_MISMATCH")

    def test_run_extraction_calibration_seeds_short_circuits_empty_and_resumes_by_slice(self):
        from hashlib import sha256
        import json
        import tempfile
        from types import SimpleNamespace
        from telegram_data.matching_evaluation import MatchingEvaluationError
        from telegram_data.matching_probe import run_extraction_calibration

        text1 = "Un accident de la circulation à Yaoundé a fait 2 morts."
        text2 = "Bonjour à tous."
        ev1 = extraction.validate_and_enrich_event_candidate(
            make_valid_event(), text1, extraction.load_taxonomy()
        )
        sample = [
            {
                "sample_id": "message-10",
                "message_id": 10,
                "source_type": "message",
                "date_unixtime": "1710000000",
                "raw_text": "",
                "text_sha256": None,
            },
            {
                "sample_id": "message-20",
                "message_id": 20,
                "source_type": "message",
                "date_unixtime": "1710000100",
                "raw_text": text1,
                "text_sha256": sha256(text1.encode("utf-8")).hexdigest(),
            },
            {
                "sample_id": "message-30",
                "message_id": 30,
                "source_type": "message",
                "date_unixtime": "1710000200",
                "raw_text": text2,
                "text_sha256": sha256(text2.encode("utf-8")).hexdigest(),
            },
        ]
        dataset = {
            "source_sample_sha256": "sample-hash-1",
            "records": [
                {
                    "sample_id": "message-10",
                    "annotation": {
                        "status": "VALIDATED",
                        "annotation_method": "HUMAN_REVIEWED",
                        "is_relevant": False,
                        "events": [],
                    },
                },
                {
                    "sample_id": "message-20",
                    "annotation": {
                        "status": "VALIDATED",
                        "annotation_method": "HUMAN_REVIEWED",
                        "is_relevant": True,
                        "events": [ev1],
                    },
                },
                {
                    "sample_id": "message-30",
                    "annotation": {
                        "status": "VALIDATED",
                        "annotation_method": "HUMAN_REVIEWED",
                        "is_relevant": False,
                        "events": [],
                    },
                },
            ],
        }
        calls: list[int] = []

        def fake_extract(*, source_message_id, message_id, clean_text, message_type="message", **kwargs):
            calls.append(int(message_id))
            return SimpleNamespace(candidates=[], latency_ms=15)

        extractor = SimpleNamespace(prompt_version="extract-v2", extract_message=fake_extract)
        with tempfile.TemporaryDirectory() as folder:
            seed_path = Path(folder) / "seed.json"
            cache_path = Path(folder) / "cache.json"
            seed_path.write_text(
                json.dumps({
                    "extraction_digest": "digest-1",
                    "prompt_version": "extract-v2",
                    "entries": {"20": {"candidates": [ev1], "latency_ms": 50}},
                    "failures": {},
                }),
                encoding="utf-8",
            )
            partial = run_extraction_calibration(
                sample,
                dataset,
                Settings.from_env({}),
                sample_sha256="sample-hash-1",
                extraction_provider=extractor,
                extraction_digest="digest-1",
                cache_path=cache_path,
                seed_cache_path=seed_path,
                max_new_extractions=0,
            )
            self.assertEqual(partial["status"], "PARTIAL_EXTRACTIONS")
            self.assertEqual(partial["successful_extractions"], 2)  # message-20 (seed) + message-10 (0ms vide)
            self.assertEqual(partial["remaining_unattempted"], 1)  # message-30 restant
            self.assertEqual(calls, [10])
            self.assertEqual(partial["evaluated_subset_metrics"]["evaluated_messages"], 2)

            progressed: list[int] = []
            completed = run_extraction_calibration(
                sample,
                dataset,
                Settings.from_env({}),
                sample_sha256="sample-hash-1",
                extraction_provider=extractor,
                extraction_digest="digest-1",
                cache_path=cache_path,
                max_new_extractions=1,
                progress=progressed.append,
            )
            self.assertEqual(completed["status"], "COMPLETED")
            self.assertEqual(progressed, [3])
            self.assertEqual(calls, [10, 30])
            self.assertEqual(completed["metrics"]["evaluated_messages"], 3)
            self.assertEqual(completed["metrics"]["relevance"]["f1"], 1.0)

            saved = json.loads(cache_path.read_text(encoding="utf-8"))
            saved["prompt_version"] = "extract-v1"
            cache_path.write_text(json.dumps(saved), encoding="utf-8")
            with self.assertRaisesRegex(MatchingEvaluationError, "EXTRACTION_CACHE_INCOMPATIBLE"):
                run_extraction_calibration(
                    sample,
                    dataset,
                    Settings.from_env({}),
                    sample_sha256="sample-hash-1",
                    extraction_provider=extractor,
                    extraction_digest="digest-1",
                    cache_path=cache_path,
                    max_new_extractions=1,
                )

    def test_repair_unproven_fields_aligns_unique_subtype_clears_deduced_text_and_tolerates_censored_quote(self):
        import json

        text = "Éboulement de terrain à Logbessou faisant plusieurs MO•RTS."
        raw_event = {
            "event_type": "ACCIDENT",
            "event_subtype": "LANDSLIDE",
            "event_date_raw": "hier",  # absent du texte -> doit passer à None
            "event_time_raw": None,
            "location": {
                "country_raw": "Cameroun",  # absent du texte -> doit passer à None
                "region_raw": "Littoral",   # absent du texte -> doit passer à None
                "city_raw": "Logbessou",    # présent dans le texte -> conservé et raccordé
                "district_raw": None,
                "neighborhood_raw": None,
                "locality_raw": None,
            },
            "impact": {
                "death_count": 2,           # sans preuve -> doit passer à None
                "injured_count": None,
                "missing_count": None,
                "displaced_count": None,
                "arrested_count": None,
                "kidnapped_count": None,
                "rescued_count": None,
            },
            "context_tags": [],
            "weapon_raw": "machette",       # absent du texte -> doit passer à None
            "factual_summary": "Éboulement de terrain à Logbessou.",
            "evidence": [
                {"field": "event_type", "quote": "Éboulement de terrain"},
                {"field": "event_subtype", "quote": "plusieurs morts"},  # mot censuré MO•RTS -> localisé
                {"field": "location.country_raw", "quote": "au Cameroun"},  # absent -> retiré
            ],
        }
        settings = Settings.from_env({"TELEGRAM_DATA_EXTRACTION_MODEL": "qwen3:8b"})
        provider = extraction.OllamaExtractionProvider(settings)
        envelope = {
            "model": "qwen3:8b",
            "done": True,
            "response": json.dumps({"message_id": "99", "is_relevant": True, "events": [raw_event]}),
        }
        with patch.object(provider, "_call_ollama_generate", return_value=envelope):
            res = provider.extract_message(source_message_id=99, message_id=99, clean_text=text)
        self.assertEqual(len(res.candidates), 1)
        cand = res.candidates[0]
        self.assertEqual(cand["event_type"], "DISASTER")
        self.assertEqual(cand["event_subtype"], "LANDSLIDE")
        self.assertIsNone(cand["event_date_raw"])
        self.assertIsNone(cand["weapon_raw"])
        self.assertIsNone(cand["location"]["country_raw"])
        self.assertIsNone(cand["location"]["region_raw"])
        self.assertEqual(cand["location"]["city_raw"], "Logbessou")
        self.assertIsNone(cand["impact"]["death_count"])
        quotes = {p["quote"] for p in cand["evidence"]}
        self.assertIn("plusieurs MO•RTS", quotes)
        self.assertIn("Logbessou", quotes)

    def test_ollama_generate_sets_think_false_only_for_qwen3_models(self):
        import json

        captured: list[dict] = []

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, _limit):
                return json.dumps({"model": "ok", "done": True, "response": "{}"}).encode("utf-8")

        class FakeOpener:
            def open(self, request, timeout=None):
                captured.append(json.loads(request.data.decode("utf-8")))
                return FakeResponse()

        with patch.object(extraction, "build_opener", return_value=FakeOpener()):
            extraction.OllamaExtractionProvider(
                Settings.from_env({"TELEGRAM_DATA_EXTRACTION_MODEL": "qwen3:8b"})
            )._call_ollama_generate("prompt")
            extraction.OllamaExtractionProvider(
                Settings.from_env({"TELEGRAM_DATA_EXTRACTION_MODEL": "qwen2.5:7b"})
            )._call_ollama_generate("prompt")

        self.assertIs(captured[0].get("think"), False)
        self.assertNotIn("think", captured[1])

    def test_locate_quote_offsets_accent_dash_fallback_and_non_retryable_fabricated(self):
        source = "Éboulement — 3 morts à l’Extrême-Nord (Cameroun)."
        start, end = extraction.locate_quote_offsets(source, "Eboulement - 3 morts a l'Extreme Nord")
        self.assertEqual(source[start:end], "Éboulement — 3 morts à l’Extrême-Nord")

        with self.assertRaises(extraction.ExtractionError) as err:
            extraction.locate_quote_offsets(source, "citation absente du texte")
        self.assertEqual(err.exception.error_code, "FABRICATED_EVIDENCE_QUOTE")
        self.assertFalse(err.exception.retryable)

    def test_locate_quote_offsets_ordered_anchor_recovery_and_strict_fabricated_rejection(self):
        source = "Alerte : un braquage armé dans une boutique près du marché central de Douala hier soir."
        start, end = extraction.locate_quote_offsets(source, "braquage armé boutique marché central")
        self.assertEqual(source[start:end], "braquage armé dans une boutique près du marché central")

        # Moins de 3 ancres (>= 4 car.), désordre, ou mot fabriqué -> toujours rejeté
        for bad_quote in (
            "braquage Douala",
            "central marché boutique braquage",
            "braquage armé boutique inventée",
        ):
            with self.subTest(bad_quote=bad_quote), self.assertRaises(extraction.ExtractionError) as err:
                extraction.locate_quote_offsets(source, bad_quote)
            self.assertEqual(err.exception.error_code, "FABRICATED_EVIDENCE_QUOTE")

        # Fenêtre trop large (> max(len(quote) * 2, 160)) -> rejeté
        far_source = "braquage " + ("texte neutre " * 25) + "boutique centrale"
        with self.assertRaises(extraction.ExtractionError) as err:
            extraction.locate_quote_offsets(far_source, "braquage boutique centrale")
        self.assertEqual(err.exception.error_code, "FABRICATED_EVIDENCE_QUOTE")

    def test_repair_anchors_event_type_only_when_other_evidence_is_grounded(self):
        import json

        text = "MBANGA\n\nUN ENFANT DISPARU HIER RETROUVÉ NOYÉ DANS UNE RIVIÈRE."
        grounded_event = {
            "event_type": "DISAPPEARANCE",
            "event_subtype": None,
            "event_date_raw": None,
            "event_time_raw": None,
            "location": {
                "country_raw": None,
                "region_raw": None,
                "city_raw": "MBANGA",
                "district_raw": None,
                "neighborhood_raw": None,
                "locality_raw": None,
            },
            "impact": {k: None for k in extraction.IMPACT_FIELDS},
            "context_tags": [],
            "weapon_raw": None,
            "factual_summary": "Enfant disparu retrouvé noyé à Mbanga.",
            "evidence": [
                {"field": "event_type", "quote": "DISAPPEARANCE"},
                {"field": "location.city_raw", "quote": "MBANGA"},
            ],
        }
        provider = extraction.OllamaExtractionProvider(Settings.from_env({"TELEGRAM_DATA_EXTRACTION_MODEL": "qwen2.5:7b"}))
        envelope = {
            "model": "qwen2.5:7b",
            "done": True,
            "response": json.dumps({"message_id": "3331", "is_relevant": True, "events": [grounded_event]}),
        }
        with patch.object(provider, "_call_ollama_generate", return_value=envelope):
            res = provider.extract_message(source_message_id=3331, message_id=3331, clean_text=text)
        self.assertEqual(len(res.candidates), 1)
        self.assertEqual(res.candidates[0]["event_type"], "DISAPPEARANCE")
        ev_fields = {p["field"] for p in res.candidates[0]["evidence"]}
        self.assertIn("event_type", ev_fields)
        self.assertIn("location.city_raw", ev_fields)

        # Sans aucune preuve ancrée dans le texte -> reste rejeté
        ungrounded_event = {
            **grounded_event,
            "location": {k: None for k in extraction.LOCATION_FIELDS},
            "evidence": [{"field": "event_type", "quote": "DISAPPEARANCE"}],
        }
        bad_env = {
            "model": "qwen2.5:7b",
            "done": True,
            "response": json.dumps({"message_id": "3332", "is_relevant": True, "events": [ungrounded_event]}),
        }
        with patch.object(provider, "_call_ollama_generate", return_value=bad_env), self.assertRaises(extraction.ExtractionError) as err:
            provider.extract_message(source_message_id=3332, message_id=3332, clean_text=text)
        self.assertEqual(err.exception.error_code, "FABRICATED_EVIDENCE_QUOTE")

    def test_truncated_invalid_json_is_non_retryable_and_repeat_penalty_is_set(self):
        provider = extraction.OllamaExtractionProvider(Settings.from_env({"TELEGRAM_DATA_EXTRACTION_MODEL": "qwen2.5:7b"}))
        with self.assertRaises(extraction.ExtractionError) as err:
            provider._parse_response_json(
                {"model": "qwen2.5:7b", "done": True, "done_reason": "length", "response": '{"message_id": "1", "events": ['},
                "1",
            )
        self.assertEqual(err.exception.error_code, "INVALID_MODEL_JSON")
        self.assertFalse(err.exception.retryable)

        with self.assertRaises(extraction.ExtractionError) as err2:
            provider._parse_response_json(
                {"model": "qwen2.5:7b", "done": True, "done_reason": "stop", "response": "{bad"},
                "1",
            )
        self.assertEqual(err2.exception.error_code, "INVALID_MODEL_JSON")
        self.assertTrue(err2.exception.retryable)


if __name__ == "__main__":
    unittest.main()
