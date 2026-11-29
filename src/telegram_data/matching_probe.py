"""Diagnostic de calibration sur paires : aucune écriture canonique, aucun label fourni aux modèles."""

from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import tempfile

from telegram_data.embeddings import EmbeddingError, OllamaEmbeddingProvider, SIGNATURE_VERSION, build_candidate_signature
from telegram_data.extraction import ExtractionError, OllamaExtractionProvider, PROMPT_VERSION, SCHEMA_VERSION
from telegram_data.ingestion import normalize_text
from telegram_data.jobs import canonical_sha256
from telegram_data.matching import POLICY_ID, propose_match
from telegram_data.matching_evaluation import MatchingEvaluationError, require, validate_benchmark
from telegram_data.validation import validate_and_normalize_candidate


def select_focus_candidate(candidates, *, clean_text, focus, published_at):
    focus = normalize_text(focus)
    start = clean_text.find(focus)
    require(start >= 0 and focus and clean_text.find(focus,start+1) < 0, "FOCUS_AMBIGUOUS")
    end = start + len(focus)
    selected = []
    for candidate in candidates:
        validated = validate_and_normalize_candidate(candidate,clean_text=clean_text,published_at=published_at)
        if validated.quality_status == "REJECTED":
            continue
        payload = validated.normalized_json
        if any(proof["start_offset"] < end and proof["end_offset"] > start for proof in payload.get("evidence",[])):
            selected.append(payload)
    require(len(selected) == 1, "FOCUS_CANDIDATE_UNRESOLVED")
    return selected[0]


def write_extraction_cache(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".extraction-cache-", delete=False) as file:
            temporary = Path(file.name)
            json.dump(payload, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def run_pairwise_calibration(benchmark, matching, sources, settings, *, extraction_provider=None,
                             embedding_provider=None, extraction_digest=None, timeout=180, progress=None,
                             cache_path: Path | None = None, max_new_extractions: int | None = None):
    require(max_new_extractions is None or (type(max_new_extractions) is int and max_new_extractions > 0),
            "Limite de nouvelles extractions invalide.")
    pairs = validate_benchmark(benchmark)
    require(benchmark["scope"] == "CALIBRATION", "Ce diagnostic ne consomme aucun jeu final.")
    references = {pair["pair_id"]:pair for pair in pairs if pair["status"] == "VALIDATED"}
    require(bool(references), "Aucune paire validée pour le diagnostic.")
    lookup = {source["message_id"]:source for source in sources["messages"]}
    require(len(lookup) == len(sources["messages"]), "Sources dupliquées.")
    selected_pairs = [pair for pair in matching["pairs"] if pair["pair_id"] in references]
    require(len(selected_pairs) == len(references) and len({pair["pair_id"] for pair in selected_pairs}) == len(references), "Couverture des paires différente.")
    for pair in selected_pairs:
        require(canonical_sha256(pair) == references[pair["pair_id"]]["reference_sha256"], "Référence différente du benchmark.")
        for side in ("left","right"):
            source = lookup.get(pair[side]["message_id"])
            require(source is not None and sha256(source["raw_text"].encode()).hexdigest() == source["text_sha256"], "Source altérée.")
    extractor = extraction_provider or OllamaExtractionProvider(settings,timeout=timeout)
    embedder = embedding_provider or OllamaEmbeddingProvider(settings,timeout=timeout)
    if extraction_digest is None:
        extraction_digest = OllamaEmbeddingProvider(replace(settings,embedding_model=settings.extraction_model),timeout=timeout).fetch_model_digest()
    benchmark_sha256 = canonical_sha256(benchmark)
    cache, selected, errors, extraction_times, extraction_failures = {}, {}, {}, {}, {}
    required_ids = {pair[side]["message_id"] for pair in selected_pairs for side in ("left", "right")}
    new_extractions = 0
    if cache_path is not None and Path(cache_path).exists():
        try:
            saved = json.loads(Path(cache_path).read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            raise MatchingEvaluationError("EXTRACTION_CACHE_INVALID") from None
        require(isinstance(saved, dict) and saved.get("extraction_digest") == extraction_digest
                and saved.get("prompt_version") == extractor.prompt_version
                and saved.get("benchmark_sha256") == benchmark_sha256,
                "EXTRACTION_CACHE_INCOMPATIBLE")
        entries = saved.get("entries")
        require(isinstance(entries, dict), "EXTRACTION_CACHE_INVALID")
        for key, entry in entries.items():
            try:
                mid = int(key)
            except (ValueError, TypeError):
                raise MatchingEvaluationError("EXTRACTION_CACHE_INVALID") from None
            require(str(mid) == key and mid in required_ids and isinstance(entry, dict)
                    and isinstance(entry.get("candidates"), list), "EXTRACTION_CACHE_INVALID")
            cache[mid] = entry["candidates"]
            if isinstance(entry.get("latency_ms"), int):
                extraction_times[mid] = entry["latency_ms"]
        failures = saved.get("failures", {})
        require(isinstance(failures, dict), "EXTRACTION_CACHE_INVALID")
        for key, code in failures.items():
            try:
                mid = int(key)
            except (ValueError, TypeError):
                raise MatchingEvaluationError("EXTRACTION_CACHE_INVALID") from None
            require(str(mid) == key and mid in required_ids and mid not in cache
                    and isinstance(code, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", code),
                    "EXTRACTION_CACHE_INVALID")
            cache[mid] = None
            extraction_failures[mid] = code
    for pair in selected_pairs:
        for side in ("left","right"):
            target = pair[side]
            identity = target["message_id"]
            source = lookup[identity]
            text = normalize_text(source["raw_text"])
            published = datetime.fromtimestamp(source["published_unixtime"],timezone.utc)
            if identity not in cache:
                if max_new_extractions is not None and new_extractions >= max_new_extractions:
                    return {"status": "PARTIAL_EXTRACTIONS", "new_extractions": new_extractions,
                            "successful_extractions": sum(value is not None for value in cache.values()),
                            "failed_extractions": len(extraction_failures),
                            "remaining_unattempted": len(required_ids - cache.keys())}
                new_extractions += 1
                try:
                    result = extractor.extract_message(source_message_id=identity,message_id=identity,clean_text=text,
                                                       published_at=published,model_digest=extraction_digest)
                    cache[identity] = result.candidates
                    extraction_times[identity] = result.latency_ms
                except ExtractionError as error:
                    cache[identity] = None
                    extraction_failures[identity] = error.error_code
                if cache_path is not None:
                    write_extraction_cache(Path(cache_path), {
                            "extraction_digest": extraction_digest,
                            "prompt_version": extractor.prompt_version,
                            "benchmark_sha256": benchmark_sha256,
                            "entries": {
                                str(m): {"candidates": c, "latency_ms": extraction_times.get(m, 0)}
                                for m, c in cache.items() if c is not None
                            },
                            "failures": {str(m): code for m, code in extraction_failures.items()},
                        })
                if progress:
                    progress(len(cache))
            try:
                require(cache[identity] is not None, "EXTRACTION_FAILED")
                selected[(pair["pair_id"],side)] = select_focus_candidate(cache[identity],clean_text=text,
                                                           focus=target["event_focus"],published_at=published)
            except MatchingEvaluationError as error:
                errors.setdefault(pair["pair_id"], str(error))
    keys = [key for key in selected if key[0] not in errors]
    signatures, vectors, embedding_digest, embedding_ms = {}, {}, None, 0
    if keys:
        try:
            signatures = {key:build_candidate_signature(selected[key]) for key in keys}
            generated, embedding_digest, embedding_ms = embedder.embed_texts([signatures[key].signature_text for key in keys])
            require(len(generated) == len(keys), "EMBEDDING_COUNT_MISMATCH")
            dimensions = len(generated[0])
            require(dimensions > 0 and all(len(vector) == dimensions and all(type(x) in {int,float} and math.isfinite(x) for x in vector)
                                          for vector in generated), "INVALID_EMBEDDING")
            vectors = dict(zip(keys,generated))
        except (EmbeddingError, MatchingEvaluationError):
            for pair in selected_pairs:
                if pair["pair_id"] not in errors:
                    errors[pair["pair_id"]] = "EMBEDDING_FAILED"
    records = []
    for pair in selected_pairs:
        identity = pair["pair_id"]
        record = {"pair_id":identity,"reference_sha256":references[identity]["reference_sha256"]}
        if identity in errors:
            record.update(status="FAILED",error_code=errors[identity])
        else:
            left_key, right_key = (identity,"left"), (identity,"right")
            left, right = selected[left_key], selected[right_key]
            similarity = max(-1.0,min(1.0,sum(a*b for a,b in zip(vectors[left_key],vectors[right_key]))))
            location = left.get("location") or {}
            neighbor = {key:left.get(key) for key in ("event_type","event_subtype","event_date","event_time","temporal_precision","impact")}
            neighbor.update({key:location.get(key) for key in ("country","region","city","neighborhood","location_precision")})
            neighbor.update(event_id="left",current_revision_id=1,current_revision_no=1,signature_hash=signatures[left_key].signature_hash,
                            cosine_distance=1-similarity,cosine_similarity=similarity)
            proposal = propose_match(right,[neighbor],signature_hash=signatures[right_key].signature_hash)
            record.update(status="SUCCEEDED",decision=proposal["decision"],requires_review=proposal["requires_review"],
                          target=proposal["target_event_id"],proposal=proposal)
        records.append(record)
    return {"schema_version":"matching-predictions-v1","mode":"PAIRWISE_SINGLE_NEIGHBOR","policy_id":POLICY_ID,
            "benchmark_sha256":canonical_sha256(benchmark),"records":records,
            "model_info":{"extraction_model":settings.extraction_model,"extraction_digest":extraction_digest,
                          "embedding_model":settings.embedding_model,"embedding_digest":embedding_digest,
                          "prompt_version":PROMPT_VERSION,"schema_version":SCHEMA_VERSION,"signature_version":SIGNATURE_VERSION,
                          "dimensions":len(next(iter(vectors.values()))) if vectors else None},
            "timing":{"extraction_messages":len(cache),"successful_extraction_ms":sum(extraction_times.values()),"embedding_batch_ms":embedding_ms},
            "limitations":["PAIRWISE_BASELINE_IS_SIMULATED","NO_PGVECTOR_RECALL_MEASURE","NO_CANONICAL_WRITE","NO_ACCEPTED_IMPACT_MEASURE"]}
