"""Propositions de rapprochement : la politique pilote impose une revue humaine."""

from dataclasses import asdict, fields
from datetime import time
import json
import math

from telegram_data.embeddings import EmbeddingRepository, EmbeddingSpecRecord, build_candidate_signature
from telegram_data.extraction import IMPACT_FIELDS
from telegram_data.jobs import canonical_sha256, match_input_fingerprint, embed_input_fingerprint

POLICY_ID = "v1-review-first-001"


class MatchingError(ValueError):
    """Erreur technique affichable sans données sources ou secret SQL."""


def blocking_reasons(candidate: dict, neighbor: dict) -> list[str]:
    blocked = []
    for key in ("event_type", "event_subtype"):
        if candidate.get(key) and neighbor.get(key) and candidate[key] != neighbor[key]:
            blocked.append(key.upper() + "_CONFLICT")
    if candidate.get("temporal_precision") in {"EXACT", "DAY"} and neighbor.get("temporal_precision") in {"EXACT", "DAY"}:
        if candidate.get("event_date") and neighbor.get("event_date") and candidate["event_date"] != neighbor["event_date"]:
            blocked.append("DATE_CONFLICT")
    if candidate.get("temporal_precision") == neighbor.get("temporal_precision") == "EXACT" and \
            candidate.get("event_time") and neighbor.get("event_time") and \
            time.fromisoformat(candidate["event_time"]) != time.fromisoformat(neighbor["event_time"]):
        blocked.append("TIME_CONFLICT")
    location = candidate.get("location") or {}
    for key in ("country", "region", "city", "neighborhood"):
        if location.get(key) and neighbor.get(key) and location[key] != neighbor[key]:
            blocked.append(key.upper() + "_CONFLICT")
    return blocked


def propose_match(candidate: dict, neighbors: list[dict], *, signature_hash: str) -> dict:
    scored = [{**neighbor, "blockers": blocking_reasons(candidate, neighbor)} for neighbor in neighbors]
    compatible = [neighbor for neighbor in scored if not neighbor["blockers"]]
    location = candidate.get("location") or {}
    precise = (candidate.get("event_date") and candidate.get("temporal_precision") in {"EXACT", "DAY"}
               and location.get("city") and location.get("location_precision") in {"CITY", "NEIGHBORHOOD"})
    target = None
    if not precise:
        decision, reason = "REVIEW_REQUIRED", "MISSING_DATE_OR_LOCATION"
    elif not compatible:
        decision, reason = "NEW_EVENT", "NEW_EVENT_REQUIRES_CONFIRMATION"
    elif len(compatible) != 1:
        decision, reason = "REVIEW_REQUIRED", "AMBIGUOUS_NEIGHBORS"
    else:
        neighbor = compatible[0]
        target = neighbor["event_id"]
        if neighbor.get("signature_hash") != signature_hash or not neighbor.get("current_revision_id"):
            decision, reason = "REVIEW_REQUIRED", "SEMANTIC_IDENTITY_UNCONFIRMED"
        else:
            old = neighbor.get("impact") or {}
            changed = any((candidate.get("impact") or {}).get(key) is not None and
                          (candidate.get("impact") or {})[key] != old.get(key) for key in IMPACT_FIELDS)
            decision = "UPDATE_PROPOSED" if changed else "SAME_EVENT"
            reason = "IMPACT_UPDATE_REQUIRES_REVIEW" if changed else "SIGNATURE_EQUALITY_REQUIRES_REVIEW"
    return {"policy_id": POLICY_ID, "decision": decision, "requires_review": True,
            "target_event_id": target, "reason_code": reason, "neighbors": scored,
            "normalized_sha256": canonical_sha256(candidate)}


def process_next_match_job(settings, queue, run_spec, *, worker_id="match-worker-1", now=None) -> dict | None:
    worker_id = worker_id.strip() if isinstance(worker_id,str) else ""
    if run_spec.matching_policy_id != POLICY_ID:
        raise MatchingError("Politique de rapprochement non prise en charge.")
    claim = queue.claim_next_job(worker_id=worker_id, stages=("MATCH",),
                                 processing_run_id=str(run_spec.processing_run_id), now=now)
    if claim is None:
        return None
    import psycopg
    from psycopg.rows import dict_row
    from telegram_data.embeddings import EmbeddingError
    try:
        if str(run_spec.processing_run_id) != claim.processing_run_id:
            raise MatchingError("Le run configuré ne correspond pas au job réservé.")
        with psycopg.connect(settings.database_url, connect_timeout=5, row_factory=dict_row) as connection:
            candidate = connection.execute("SELECT normalized_json,quality_status FROM staging.event_candidates WHERE candidate_id=%s",
                                           (claim.candidate_id,)).fetchone()
            if not candidate or not candidate["normalized_json"] or candidate["quality_status"] == "REJECTED":
                raise MatchingError("Candidat normalisé absent ou rejeté.")
            if connection.execute("SELECT 1 FROM core.event_mentions WHERE candidate_id=%s", (claim.candidate_id,)).fetchone():
                raise MatchingError("Candidat déjà appliqué ; conserver la décision humaine existante.")
            artifacts = connection.execute(
                "SELECT a.artifact_sha256,a.artifact_payload,j.input_fingerprint AS embed_input "
                "FROM pipeline.stage_artifacts a JOIN pipeline.processing_jobs j USING(job_id) WHERE a.stage='EMBED' "
                "AND a.candidate_id=%s AND a.processing_run_id=%s", (claim.candidate_id, claim.processing_run_id)).fetchall()
            matching = [row for row in artifacts
                        if match_input_fingerprint(row["artifact_sha256"], run_spec) == claim.input_fingerprint]
            if len(matching) != 1:
                raise MatchingError("Artefact EMBED correspondant au job introuvable.")
            metadata = matching[0]["artifact_payload"]
            if type(metadata.get("candidate_embedding_id")) is not int or metadata["candidate_embedding_id"] < 1:
                raise MatchingError("Identifiant d’embedding invalide dans l’artefact EMBED.")
            embedded = connection.execute(
                "SELECT ce.signature_hash AS candidate_signature_hash,ce.embedding::text AS vector,s.* "
                "FROM staging.event_candidate_embeddings ce JOIN staging.embedding_specs s USING(embedding_spec_id) "
                "WHERE ce.candidate_embedding_id=%s AND ce.candidate_id=%s AND ce.processing_run_id=%s",
                (metadata["candidate_embedding_id"], claim.candidate_id, claim.processing_run_id)).fetchone()
            if embedded is None:
                raise MatchingError("Embedding du candidat introuvable.")
        normalized = candidate["normalized_json"]
        spec = EmbeddingSpecRecord(**{field.name: embedded[field.name] for field in fields(EmbeddingSpecRecord)})
        if matching[0]["embed_input"] != embed_input_fingerprint(canonical_sha256(normalized), run_spec,
                                                               signature_version=spec.signature_version):
            raise MatchingError("Le candidat ne correspond plus à l’entrée validée de l’étape EMBED.")
        signature = build_candidate_signature(normalized, signature_version=spec.signature_version)
        if signature.signature_hash != embedded["candidate_signature_hash"]:
            raise MatchingError("Le candidat a changé depuis la vectorisation.")
        neighbors = [asdict(neighbor) for neighbor in EmbeddingRepository(settings).search_canonical_neighbors(
            candidate_normalized_json=normalized, query_vector=json.loads(embedded["vector"]), spec=spec)]
        if neighbors:
            with psycopg.connect(settings.database_url, connect_timeout=5, row_factory=dict_row) as connection:
                rows = connection.execute(
                    "SELECT e.event_id,e.current_revision_id,e.current_revision_no,e.country,e.event_time, "
                    "r.after_json FROM core.events e LEFT JOIN core.event_revisions r ON r.revision_id=e.current_revision_id "
                    "WHERE e.event_id=ANY(%s)", ([row["event_id"] for row in neighbors],)).fetchall()
            snapshots = {row["event_id"]: row for row in rows}
            for neighbor in neighbors:
                current = snapshots[neighbor["event_id"]]
                neighbor.update(current_revision_id=current["current_revision_id"],
                                current_revision_no=current["current_revision_no"], country=current["country"],
                                event_time=current["event_time"].isoformat() if current["event_time"] else None,
                                impact=(current["after_json"] or {}).get("impact"))
        if any(not math.isfinite(neighbor["cosine_distance"]) for neighbor in neighbors):
            raise MatchingError("Distance vectorielle invalide.")
        proposal = propose_match(normalized, neighbors, signature_hash=signature.signature_hash)
        proposal["candidate_embedding_id"] = metadata["candidate_embedding_id"]
        proposal["embedding_spec_id"] = spec.embedding_spec_id
        location = normalized.get("location") or {}
        standard = (normalized.get("event_date") and normalized.get("temporal_precision") in {"EXACT","DAY"}
                    and location.get("region") and location.get("location_precision") in {"CITY","NEIGHBORHOOD","REGION"})
        proposal["search_parameters"] = {"top_k":5,"effective_limit":5 if standard else 10,"temporal_window_days":7,
                                         "recall_mode":"STANDARD" if standard else "EXPANDED_UNKNOWN_DATE_OR_LOCATION"}
    except (MatchingError, EmbeddingError, psycopg.Error) as error:
        # Les erreurs SQL ne doivent jamais exposer de requête ou de valeur.
        detail = str(error) if isinstance(error, MatchingError) else "Lecture du candidat ou recherche des voisins impossible."
        return queue.fail_job(job_id=claim.job_id, worker_id=worker_id, lease_token=claim.lease_token,
                              error_code="MATCH_INPUT_ERROR", error_detail=detail,
                              retryable=isinstance(error, psycopg.OperationalError), now=now)
    return queue.complete_match_job(job_id=claim.job_id, worker_id=worker_id, lease_token=claim.lease_token,
                                    run_spec=run_spec, decision=proposal["decision"], match_payload=proposal,
                                    requires_human_review=True, review_reason_code=proposal["reason_code"],
                                    review_reason_detail="Proposition à confirmer ; aucune fusion automatique au pilote.",
                                    now=now)
