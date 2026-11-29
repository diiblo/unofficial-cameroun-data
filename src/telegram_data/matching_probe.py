"""Diagnostic de calibration sur paires : aucune écriture canonique, aucun label fourni aux modèles."""

from dataclasses import replace
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import tempfile

from telegram_data.embeddings import (
    EmbeddingError,
    OllamaEmbeddingProvider,
    SIGNATURE_VERSION,
    SIGNATURE_VERSION_V2_NO_ANCHORS,
    SUPPORTED_SIGNATURE_VERSIONS,
    build_candidate_signature,
    compute_embedding_spec_hash,
    evaluate_neighbor_recall,
)
from telegram_data.extraction import (
    ExtractionError,
    OllamaExtractionProvider,
    PROMPT_VERSION,
    SCHEMA_VERSION,
    evaluate_extraction_predictions,
)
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


def rank_canonical_neighbors_in_space(
    query_normalized: dict,
    query_vector: list[float],
    *,
    query_spec_hash: str,
    index_entries: list[dict],
    top_k: int = 10,
    temporal_window_days: int = 7,
) -> tuple[str, list[dict]]:
    """Applique en mémoire les règles exactes de search_canonical_neighbors avec isolation stricte par spec_hash."""
    q_temp_prec = str(query_normalized.get("temporal_precision") or "UNKNOWN")
    q_date_raw = query_normalized.get("event_date")
    q_date = (
        date.fromisoformat(q_date_raw)
        if isinstance(q_date_raw, str) and q_date_raw and q_temp_prec in {"EXACT", "DAY"}
        else None
    )
    q_loc = query_normalized.get("location") if isinstance(query_normalized.get("location"), dict) else {}
    q_loc_prec = str(q_loc.get("location_precision") or "UNKNOWN")
    q_region = q_loc.get("region") if q_loc_prec in {"NEIGHBORHOOD", "CITY", "REGION"} else None

    recall_mode = "STANDARD" if (q_date is not None and bool(q_region)) else "EXPANDED_UNKNOWN_DATE_OR_LOCATION"
    effective_limit = top_k if recall_mode == "STANDARD" else max(top_k, 10)

    scored: list[tuple[float, str, dict]] = []
    for item in index_entries:
        if item.get("spec_hash") != query_spec_hash:
            continue
        cand = item["normalized"]
        c_temp_prec = str(cand.get("temporal_precision") or "UNKNOWN")
        c_date_raw = cand.get("event_date")
        c_date = (
            date.fromisoformat(c_date_raw)
            if isinstance(c_date_raw, str) and c_date_raw and c_temp_prec in {"EXACT", "DAY"}
            else None
        )
        if q_date is not None and c_date is not None and abs((c_date - q_date).days) > temporal_window_days:
            continue

        c_loc = cand.get("location") if isinstance(cand.get("location"), dict) else {}
        c_loc_prec = str(c_loc.get("location_precision") or "UNKNOWN")
        c_region = c_loc.get("region") if c_loc_prec in {"NEIGHBORHOOD", "CITY", "REGION"} else None
        if q_region and c_region and q_region != c_region:
            continue

        sim = max(-1.0, min(1.0, sum(a * b for a, b in zip(query_vector, item["vector"]))))
        dist = round(1.0 - sim, 6)
        scored.append((dist, str(item["event_id"]), {
            "event_id": item["event_id"],
            "cosine_distance": dist,
            "cosine_similarity": round(sim, 6),
            "recall_mode": recall_mode,
        }))

    scored.sort(key=lambda entry: (entry[0], entry[1]))
    return recall_mode, [entry[2] for entry in scored[:effective_limit]]


def run_neighbor_recall_calibration(
    benchmark: dict,
    matching: dict,
    sources: dict,
    coverage_review: dict,
    coverage_sample: list[dict],
    settings,
    *,
    cache_path: Path,
    embedding_provider=None,
    recipe_versions: tuple[str, ...] = (SIGNATURE_VERSION, SIGNATURE_VERSION_V2_NO_ANCHORS),
    timeout: float = 180.0,
) -> dict:
    """Mesure le rappel multi-voisins (Gate 7) et l’isolation de changement de recette sur le benchmark validé."""
    pairs = validate_benchmark(benchmark)
    require(benchmark["scope"] == "CALIBRATION", "Ce diagnostic ne consomme aucun jeu final.")
    require(bool(recipe_versions) and all(v in SUPPORTED_SIGNATURE_VERSIONS for v in recipe_versions),
            "Recette de signature invalide.")
    references = {pair["pair_id"]: pair for pair in pairs if pair["status"] == "VALIDATED"}
    require(bool(references), "Aucune paire validée pour le diagnostic.")
    lookup = {source["message_id"]: source for source in sources["messages"]}
    selected_pairs = [pair for pair in matching["pairs"] if pair["pair_id"] in references]
    require(len(selected_pairs) == len(references), "Couverture des paires différente.")
    required_ids = {pair[side]["message_id"] for pair in selected_pairs for side in ("left", "right")}

    require(Path(cache_path).exists(), "EXTRACTION_CACHE_MISSING")
    try:
        saved = json.loads(Path(cache_path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        raise MatchingEvaluationError("EXTRACTION_CACHE_INVALID") from None
    require(isinstance(saved, dict) and saved.get("prompt_version") == PROMPT_VERSION
            and saved.get("benchmark_sha256") == canonical_sha256(benchmark)
            and isinstance(saved.get("entries"), dict), "EXTRACTION_CACHE_INCOMPATIBLE")

    cache = {int(k): v["candidates"] for k, v in saved["entries"].items()
             if isinstance(v, dict) and isinstance(v.get("candidates"), list)}

    selected_sides: dict[tuple[str, str], dict] = {}
    pair_errors: dict[str, str] = {}
    for pair in selected_pairs:
        for side in ("left", "right"):
            target = pair[side]
            mid = target["message_id"]
            source = lookup[mid]
            text = normalize_text(source["raw_text"])
            published = datetime.fromtimestamp(source["published_unixtime"], timezone.utc)
            try:
                require(mid in cache, "EXTRACTION_FAILED")
                selected_sides[(pair["pair_id"], side)] = select_focus_candidate(
                    cache[mid], clean_text=text, focus=target["event_focus"], published_at=published
                )
            except MatchingEvaluationError as error:
                pair_errors.setdefault(pair["pair_id"], str(error))

    sample_by_id = {item["sample_id"]: item for item in coverage_sample if isinstance(item, dict) and "sample_id" in item}
    distractors: list[tuple[str, int, dict]] = []
    for record in coverage_review.get("records") or []:
        annotation = record.get("annotation") or {}
        require(annotation.get("status") == "VALIDATED" and annotation.get("annotation_method") == "HUMAN_REVIEWED",
                "Annotation de couverture non validée.")
        if not annotation.get("is_relevant"):
            continue
        sample_item = sample_by_id.get(record.get("sample_id"))
        require(sample_item is not None, "Source de couverture absente.")
        mid = int(sample_item["message_id"])
        if mid in required_ids:
            continue
        text = normalize_text(sample_item.get("raw_text") or "")
        published = datetime.fromtimestamp(int(sample_item["date_unixtime"]), timezone.utc)
        for idx, ev in enumerate(annotation.get("events") or []):
            validated = validate_and_normalize_candidate(ev, clean_text=text, published_at=published)
            if validated.quality_status != "REJECTED":
                distractors.append((f"distractor:{record['sample_id']}:{idx}", mid, validated.normalized_json))

    embedder = embedding_provider or OllamaEmbeddingProvider(settings, timeout=timeout)
    positive_pairs = [p for p in selected_pairs if references[p["pair_id"]]["label"] in {"SAME_EVENT", "UPDATE"}]
    distinct_pairs = [p for p in selected_pairs if references[p["pair_id"]]["label"] == "DISTINCT_EVENT"]

    recipes_report: dict[str, dict] = {}
    spec_hashes: dict[str, str] = {}
    all_index_entries: list[dict] = []

    items_to_embed: list[tuple[str, dict]] = []
    for (pid, side), norm_payload in sorted(selected_sides.items()):
        items_to_embed.append((f"pair:{pid}:{side}", norm_payload))
    for dist_id, _, norm_payload in distractors:
        items_to_embed.append((dist_id, norm_payload))
    ordered_keys = [key for key, _ in items_to_embed]

    signatures_by_recipe: dict[str, dict[str, object]] = {}
    unique_texts: list[str] = []
    seen_texts: set[str] = set()
    for recipe in recipe_versions:
        sigs = {key: build_candidate_signature(payload, signature_version=recipe) for key, payload in items_to_embed}
        signatures_by_recipe[recipe] = sigs
        for key in ordered_keys:
            st = sigs[key].signature_text
            if st not in seen_texts:
                seen_texts.add(st)
                unique_texts.append(st)

    unique_vectors, embedding_digest, total_batch_latency_ms = embedder.embed_texts(unique_texts)
    require(len(unique_vectors) == len(unique_texts) and bool(unique_vectors), "EMBEDDING_COUNT_MISMATCH")
    dimensions = len(unique_vectors[0])
    vector_by_text = dict(zip(unique_texts, unique_vectors))
    per_item_latency = max(1, round(total_batch_latency_ms / max(1, len(unique_texts))))

    for recipe in recipe_versions:
        signatures = signatures_by_recipe[recipe]
        batch_latency_ms = round(total_batch_latency_ms / len(recipe_versions))
        spec_hash = compute_embedding_spec_hash(
            model_id=settings.embedding_model,
            model_digest=embedding_digest,
            dimensions=dimensions,
            signature_version=recipe,
        )
        spec_hashes[recipe] = spec_hash
        vectors_by_key = {k: vector_by_text[signatures[k].signature_text] for k in ordered_keys}

        recipe_index: list[dict] = []
        for pair in selected_pairs:
            pid = pair["pair_id"]
            if (pid, "left") in selected_sides:
                entry = {
                    "event_id": f"target:{pid}",
                    "pair_id": pid,
                    "message_id": pair["left"]["message_id"],
                    "normalized": selected_sides[(pid, "left")],
                    "vector": vectors_by_key[f"pair:{pid}:left"],
                    "spec_hash": spec_hash,
                    "signature_version": recipe,
                    "signature_hash": signatures[f"pair:{pid}:left"].signature_hash,
                }
                recipe_index.append(entry)
                all_index_entries.append(entry)
        for dist_id, mid, norm_payload in distractors:
            entry = {
                "event_id": dist_id,
                "pair_id": None,
                "message_id": mid,
                "normalized": norm_payload,
                "vector": vectors_by_key[dist_id],
                "spec_hash": spec_hash,
                "signature_version": recipe,
                "signature_hash": signatures[dist_id].signature_hash,
            }
            recipe_index.append(entry)
            all_index_entries.append(entry)

        end_to_end_queries: list[dict] = []
        resolved_queries: list[dict] = []
        positive_cosines: list[float] = []
        mode_counts = {"STANDARD": 0, "EXPANDED_UNKNOWN_DATE_OR_LOCATION": 0}

        for pair in positive_pairs:
            pid = pair["pair_id"]
            if pid in pair_errors or (pid, "left") not in selected_sides or (pid, "right") not in selected_sides:
                end_to_end_queries.append({
                    "query_id": pid,
                    "expected_event_id": f"target:{pid}",
                    "retrieved_event_ids": [],
                    "failed": True,
                })
                continue

            left_mid = pair["left"]["message_id"]
            right_mid = pair["right"]["message_id"]
            pool = [
                item for item in recipe_index
                if item["event_id"] == f"target:{pid}"
                or (item["message_id"] not in {left_mid, right_mid})
            ]
            q_vec = vectors_by_key[f"pair:{pid}:right"]
            mode, neighbors = rank_canonical_neighbors_in_space(
                selected_sides[(pid, "right")],
                q_vec,
                query_spec_hash=spec_hash,
                index_entries=pool,
                top_k=10,
            )
            mode_counts[mode] += 1
            retrieved_ids = [n["event_id"] for n in neighbors]
            target_vec = vectors_by_key[f"pair:{pid}:left"]
            positive_cosines.append(max(-1.0, min(1.0, sum(a * b for a, b in zip(q_vec, target_vec)))))

            q_record = {
                "query_id": pid,
                "expected_event_id": f"target:{pid}",
                "retrieved_event_ids": retrieved_ids,
                "latency_ms": per_item_latency,
                "failed": False,
            }
            end_to_end_queries.append(q_record)
            resolved_queries.append(q_record)

        distinct_cosines: list[float] = []
        for pair in distinct_pairs:
            pid = pair["pair_id"]
            if pid not in pair_errors and (pid, "left") in selected_sides and (pid, "right") in selected_sides:
                l_vec = vectors_by_key[f"pair:{pid}:left"]
                r_vec = vectors_by_key[f"pair:{pid}:right"]
                distinct_cosines.append(max(-1.0, min(1.0, sum(a * b for a, b in zip(l_vec, r_vec)))))

        recipes_report[recipe] = {
            "signature_version": recipe,
            "spec_hash": spec_hash,
            "embedding_model": settings.embedding_model,
            "embedding_digest": embedding_digest,
            "dimensions": dimensions,
            "canonical_index_size": len(recipe_index),
            "distractor_events": len(distractors),
            "embedded_items_count": len(ordered_keys),
            "batch_latency_ms": batch_latency_ms,
            "recall_modes": mode_counts,
            "end_to_end_positive_pairs": evaluate_neighbor_recall(end_to_end_queries),
            "resolved_positive_pairs": evaluate_neighbor_recall(resolved_queries) if resolved_queries else None,
            "cosine_separation": {
                "positive_pairs_count": len(positive_cosines),
                "positive_min": round(min(positive_cosines), 4) if positive_cosines else None,
                "positive_mean": round(sum(positive_cosines) / len(positive_cosines), 4) if positive_cosines else None,
                "positive_max": round(max(positive_cosines), 4) if positive_cosines else None,
                "distinct_pairs_count": len(distinct_cosines),
                "distinct_min": round(min(distinct_cosines), 4) if distinct_cosines else None,
                "distinct_mean": round(sum(distinct_cosines) / len(distinct_cosines), 4) if distinct_cosines else None,
                "distinct_max": round(max(distinct_cosines), 4) if distinct_cosines else None,
            },
        }

    # Vérifier l’isolation stricte entre espaces vectoriels lors d’un changement de recette
    cross_space_hits = 0
    if len(recipe_versions) >= 2:
        first_recipe, second_recipe = recipe_versions[0], recipe_versions[1]
        first_only_pool = [e for e in all_index_entries if e["spec_hash"] == spec_hashes[first_recipe]]
        sample_entry = first_only_pool[0]
        _, leaked = rank_canonical_neighbors_in_space(
            sample_entry["normalized"],
            sample_entry["vector"],
            query_spec_hash=spec_hashes[second_recipe],
            index_entries=first_only_pool,
            top_k=10,
        )
        cross_space_hits = len(leaked)

    return {
        "schema_version": "embedding-recall-calibration-v1",
        "status": "CALIBRATION_DIAGNOSTIC",
        "scope": "CALIBRATION",
        "gate_passed": None,
        "benchmark_sha256": canonical_sha256(benchmark),
        "positive_pairs_total": len(positive_pairs),
        "distinct_pairs_total": len(distinct_pairs),
        "recipe_isolation": {
            "compared_recipes": list(recipe_versions),
            "distinct_spec_hashes": len(set(spec_hashes.values())) == len(recipe_versions),
            "spec_hashes": spec_hashes,
            "cross_space_returned_neighbors": cross_space_hits,
        },
        "recipes": recipes_report,
    }


def _build_extraction_predictions_map(
    validated_records: list[tuple[str, int]],
    cache: dict[int, list[dict] | None],
    extraction_times: dict[int, int],
    extraction_failures: dict[int, str],
) -> dict[str, dict]:
    predictions: dict[str, dict] = {}
    for sample_id, mid in validated_records:
        if mid not in cache:
            continue
        candidates = cache[mid]
        if candidates is not None:
            predictions[sample_id] = {
                "status": "SUCCEEDED",
                "latency_ms": extraction_times.get(mid, 0),
                "payload": {
                    "message_id": str(mid),
                    "is_relevant": bool(candidates),
                    "events": candidates,
                },
            }
        else:
            predictions[sample_id] = {
                "status": "FAILED",
                "error_code": extraction_failures.get(mid, "EXTRACTION_FAILED"),
                "payload": None,
            }
    return predictions


def run_extraction_calibration(
    sample_records: list[dict],
    annotation_dataset: dict,
    settings,
    *,
    sample_sha256: str | None = None,
    extraction_provider=None,
    extraction_digest: str | None = None,
    timeout: float = 180.0,
    cache_path: Path | None = None,
    seed_cache_path: Path | None = None,
    max_new_extractions: int | None = None,
    progress=None,
) -> dict:
    """Exécute et évalue l’extraction IA (Gate 5) par tranche avec cache atomique et réutilisation sans fuite."""
    require(
        max_new_extractions is None or (type(max_new_extractions) is int and max_new_extractions >= 0),
        "Limite de nouvelles extractions invalide.",
    )
    require(isinstance(sample_records, list) and bool(sample_records), "Échantillon d’extraction vide ou invalide.")
    require(isinstance(annotation_dataset, dict) and isinstance(annotation_dataset.get("records"), list),
            "Jeu d’annotations d’extraction invalide.")
    if sample_sha256 is not None:
        require(annotation_dataset.get("source_sample_sha256") == sample_sha256, "Échantillon différent des annotations.")

    sources_by_sample_id: dict[str, dict] = {}
    for item in sample_records:
        require(isinstance(item, dict) and isinstance(item.get("sample_id"), str) and type(item.get("message_id")) is int,
                "Entrée d’échantillon invalide.")
        sid = item["sample_id"]
        require(sid not in sources_by_sample_id, "Identifiant sample_id dupliqué.")
        raw_text = item.get("raw_text") or ""
        if raw_text:
            require(sha256(raw_text.encode("utf-8")).hexdigest() == item.get("text_sha256"), "Source altérée.")
        sources_by_sample_id[sid] = item

    validated_records: list[tuple[str, int]] = []
    for rec in annotation_dataset["records"]:
        require(isinstance(rec, dict) and rec.get("sample_id") in sources_by_sample_id, "Référence d’échantillon inconnue.")
        ann = rec.get("annotation") or {}
        if ann.get("status") == "VALIDATED" and ann.get("annotation_method") == "HUMAN_REVIEWED":
            sid = rec["sample_id"]
            validated_records.append((sid, int(sources_by_sample_id[sid]["message_id"])))
    require(bool(validated_records), "Aucune annotation validée pour le diagnostic d’extraction.")

    extractor = extraction_provider or OllamaExtractionProvider(settings, timeout=timeout)
    if extraction_digest is None:
        extraction_digest = OllamaEmbeddingProvider(
            replace(settings, embedding_model=settings.extraction_model), timeout=timeout
        ).fetch_model_digest()

    dataset_sha256 = sample_sha256 or canonical_sha256(sample_records)
    required_ids = {mid for _, mid in validated_records}
    cache: dict[int, list[dict] | None] = {}
    extraction_times: dict[int, int] = {}
    extraction_failures: dict[int, str] = {}

    if cache_path is not None and Path(cache_path).exists():
        try:
            saved = json.loads(Path(cache_path).read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            raise MatchingEvaluationError("EXTRACTION_CACHE_INVALID") from None
        require(
            isinstance(saved, dict)
            and saved.get("extraction_digest") == extraction_digest
            and saved.get("prompt_version") == extractor.prompt_version
            and saved.get("sample_sha256") == dataset_sha256,
            "EXTRACTION_CACHE_INCOMPATIBLE",
        )
        entries = saved.get("entries")
        require(isinstance(entries, dict), "EXTRACTION_CACHE_INVALID")
        for key, entry in entries.items():
            try:
                mid = int(key)
            except (ValueError, TypeError):
                raise MatchingEvaluationError("EXTRACTION_CACHE_INVALID") from None
            require(
                str(mid) == key and mid in required_ids and isinstance(entry, dict) and isinstance(entry.get("candidates"), list),
                "EXTRACTION_CACHE_INVALID",
            )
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
            require(
                str(mid) == key and mid in required_ids and mid not in cache and isinstance(code, str)
                and re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", code),
                "EXTRACTION_CACHE_INVALID",
            )
            cache[mid] = None
            extraction_failures[mid] = code

    if seed_cache_path is not None and Path(seed_cache_path).exists():
        try:
            seed = json.loads(Path(seed_cache_path).read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            raise MatchingEvaluationError("EXTRACTION_CACHE_INVALID") from None
        require(
            isinstance(seed, dict)
            and seed.get("extraction_digest") == extraction_digest
            and seed.get("prompt_version") == extractor.prompt_version
            and isinstance(seed.get("entries"), dict),
            "EXTRACTION_CACHE_INCOMPATIBLE",
        )
        seeded_any = False
        for key, entry in seed["entries"].items():
            try:
                mid = int(key)
            except (ValueError, TypeError):
                continue
            if mid in required_ids and mid not in cache and isinstance(entry, dict) and isinstance(entry.get("candidates"), list):
                cache[mid] = entry["candidates"]
                if isinstance(entry.get("latency_ms"), int):
                    extraction_times[mid] = entry["latency_ms"]
                seeded_any = True
        for key, code in (seed.get("failures") or {}).items():
            try:
                mid = int(key)
            except (ValueError, TypeError):
                continue
            if mid in required_ids and mid not in cache and isinstance(code, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", code):
                cache[mid] = None
                extraction_failures[mid] = code
                seeded_any = True
        if seeded_any and cache_path is not None:
            write_extraction_cache(Path(cache_path), {
                "extraction_digest": extraction_digest,
                "prompt_version": extractor.prompt_version,
                "sample_sha256": dataset_sha256,
                "entries": {str(m): {"candidates": c, "latency_ms": extraction_times.get(m, 0)} for m, c in cache.items() if c is not None},
                "failures": {str(m): code for m, code in extraction_failures.items()},
            })

    instant_added = False
    for sample_id, mid in validated_records:
        if mid in cache:
            continue
        source = sources_by_sample_id[sample_id]
        text = normalize_text(source.get("raw_text") or "")
        msg_type = "service" if source.get("source_type") == "service" else "message"
        if msg_type == "service" or not text.strip():
            published = datetime.fromtimestamp(int(source["date_unixtime"]), timezone.utc)
            result = extractor.extract_message(
                source_message_id=mid,
                message_id=mid,
                clean_text=text,
                message_type=msg_type,
                published_at=published,
                model_digest=extraction_digest,
            )
            cache[mid] = result.candidates
            extraction_times[mid] = result.latency_ms
            instant_added = True

    if instant_added and cache_path is not None:
        write_extraction_cache(Path(cache_path), {
            "extraction_digest": extraction_digest,
            "prompt_version": extractor.prompt_version,
            "sample_sha256": dataset_sha256,
            "entries": {str(m): {"candidates": c, "latency_ms": extraction_times.get(m, 0)} for m, c in cache.items() if c is not None},
            "failures": {str(m): code for m, code in extraction_failures.items()},
        })

    new_extractions = 0
    for sample_id, mid in validated_records:
        if mid in cache:
            continue
        source = sources_by_sample_id[sample_id]
        text = normalize_text(source.get("raw_text") or "")
        msg_type = "service" if source.get("source_type") == "service" else "message"
        published = datetime.fromtimestamp(int(source["date_unixtime"]), timezone.utc)

        if max_new_extractions is not None and new_extractions >= max_new_extractions:
            partial_preds = _build_extraction_predictions_map(validated_records, cache, extraction_times, extraction_failures)
            return {
                "status": "PARTIAL_EXTRACTIONS",
                "new_extractions": new_extractions,
                "successful_extractions": sum(v is not None for v in cache.values()),
                "failed_extractions": len(extraction_failures),
                "remaining_unattempted": len(required_ids - cache.keys()),
                "evaluated_subset_metrics": evaluate_extraction_predictions(
                    sample_records=sample_records,
                    annotation_dataset=annotation_dataset,
                    predictions_by_sample_id=partial_preds,
                ),
            }
        new_extractions += 1

        try:
            result = extractor.extract_message(
                source_message_id=mid,
                message_id=mid,
                clean_text=text,
                message_type=msg_type,
                published_at=published,
                model_digest=extraction_digest,
            )
            cache[mid] = result.candidates
            extraction_times[mid] = result.latency_ms
        except ExtractionError as error:
            cache[mid] = None
            extraction_failures[mid] = error.error_code

        if cache_path is not None:
            write_extraction_cache(Path(cache_path), {
                "extraction_digest": extraction_digest,
                "prompt_version": extractor.prompt_version,
                "sample_sha256": dataset_sha256,
                "entries": {str(m): {"candidates": c, "latency_ms": extraction_times.get(m, 0)} for m, c in cache.items() if c is not None},
                "failures": {str(m): code for m, code in extraction_failures.items()},
            })
        if progress and not is_instant:
            progress(len(cache))

    predictions_map = _build_extraction_predictions_map(validated_records, cache, extraction_times, extraction_failures)
    metrics = evaluate_extraction_predictions(
        sample_records=sample_records,
        annotation_dataset=annotation_dataset,
        predictions_by_sample_id=predictions_map,
    )
    return {
        "schema_version": "extraction-calibration-v1",
        "status": "COMPLETED",
        "scope": "CALIBRATION",
        "gate_passed": None,
        "sample_sha256": dataset_sha256,
        "model_info": {
            "extraction_model": settings.extraction_model,
            "extraction_digest": extraction_digest,
            "prompt_version": extractor.prompt_version,
            "schema_version": SCHEMA_VERSION,
        },
        "predictions": predictions_map,
        "metrics": metrics,
    }
