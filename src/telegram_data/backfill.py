"""Précontrôle avant traitement complet, réconciliation des volumes, quasi-doublons et rapport qualité (Gate 10)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
from math import ceil
from pathlib import Path
import re

from telegram_data import __version__
from telegram_data.analytics import AnalyticsRepository
from telegram_data.embeddings import EmbeddingRepository, OllamaEmbeddingProvider, process_next_embed_job
from telegram_data.extraction import IMPACT_FIELDS, OllamaExtractionProvider, process_next_extract_job
from telegram_data.jobs import JobQueue, ProcessingRunSpec, canonical_sha256
from telegram_data.matching import process_next_match_job
from telegram_data.settings import Settings
from telegram_data.validation import process_next_validate_job
from telegram_data.worker import worker_check


BACKFILL_REPORT_VERSION = "backfill-quality-report-v1"
BACKFILL_RUN_VERSION = "backfill-run-v1"
REQUIRED_GATES_BEFORE_FULL_BACKFILL = ("gate1", "gate5", "gate7", "gate8")
BACKFILL_EXECUTION_STAGES = ("EXTRACT", "VALIDATE", "EMBED", "MATCH")


class BackfillError(ValueError):
    """Erreur de précontrôle, de réconciliation des volumes ou d’audit qualité du Gate 10."""


@dataclass(frozen=True)
class NearDuplicatePair:
    left_event_id: int
    right_event_id: int
    event_type: str
    event_subtype: str | None
    left_date: str | None
    right_date: str | None
    region: str | None
    city: str | None
    embedding_spec_id: int
    cosine_similarity: float
    cosine_distance: float

    def to_dict(self) -> dict[str, object]:
        return {
            "left_event_id": self.left_event_id,
            "right_event_id": self.right_event_id,
            "event_type": self.event_type,
            "event_subtype": self.event_subtype,
            "left_date": self.left_date,
            "right_date": self.right_date,
            "region": self.region,
            "city": self.city,
            "embedding_spec_id": self.embedding_spec_id,
            "cosine_similarity": self.cosine_similarity,
            "cosine_distance": self.cosine_distance,
        }


def check_backfill_prerequisites(
    settings: Settings,
    *,
    gate_attestation_path: Path | None = None,
    timeout: float = 5.0,
) -> dict[str, object]:
    """Vérifie que les services, migrations et validations métier (Gates 1, 5, 7, 8) autorisent le traitement intégral.

    Conformément au plan de progression et au CDC technique §8.10 / §15 :
    - Tant que le manifeste d’attestation des Gates 1, 5, 7 et 8 n’est pas fourni et marqué `FROZEN` / `VALIDATED`,
      le traitement intégral (`full_backfill_authorized`) reste explicitement bloqué (`BLOCKED_BY_PENDING_GATES`).
    """
    preflight = worker_check(settings, timeout=timeout)
    technical_ready = (
        preflight.get("status") == "READY"
        and settings.operator_id is not None
        and bool(settings.operator_id.strip())
    )

    gate_states: dict[str, str] = {g: "PENDING_VALIDATION" for g in REQUIRED_GATES_BEFORE_FULL_BACKFILL}
    attestation_status = "MISSING"

    if gate_attestation_path is not None:
        try:
            raw = Path(gate_attestation_path).read_bytes()
            if len(raw) > 262_144:
                raise BackfillError("Manifeste d’attestation des Gates trop volumineux.")
            payload = json.loads(raw)
            if not isinstance(payload, dict) or payload.get("schema_version") != "gate-attestation-v1":
                raise BackfillError("Contrat d’attestation des Gates invalide (schema_version attendu : gate-attestation-v1).")
            gates_obj = payload.get("gates")
            if not isinstance(gates_obj, dict):
                raise BackfillError("Section 'gates' absente du manifeste d’attestation.")
            for g in REQUIRED_GATES_BEFORE_FULL_BACKFILL:
                entry = gates_obj.get(g)
                if (
                    isinstance(entry, dict)
                    and entry.get("status") == "VALIDATED"
                    and isinstance(entry.get("approved_by"), str)
                    and entry["approved_by"].strip()
                    and isinstance(entry.get("evidence_sha256"), str)
                    and re.fullmatch(r"[a-f0-9]{64}", entry["evidence_sha256"])
                ):
                    gate_states[g] = "VALIDATED"
            attestation_status = "VALIDATED" if all(v == "VALIDATED" for v in gate_states.values()) else "INCOMPLETE"
        except (OSError, ValueError, UnicodeError) as error:
            if isinstance(error, BackfillError):
                raise
            raise BackfillError("Manifeste d’attestation des Gates illisible ou JSON invalide.") from None

    all_gates_validated = all(state == "VALIDATED" for state in gate_states.values())
    authorized = bool(technical_ready and all_gates_validated)

    blocking_reasons: list[str] = []
    if preflight.get("status") != "READY":
        blocking_reasons.append("SERVICES_OR_MIGRATIONS_NOT_READY")
    if not settings.operator_id or not settings.operator_id.strip():
        blocking_reasons.append("OPERATOR_ID_MISSING")
    for g, st in gate_states.items():
        if st != "VALIDATED":
            blocking_reasons.append(f"{g.upper()}_NOT_VALIDATED")

    return {
        "status": "AUTHORIZED" if authorized else "BLOCKED_BY_PREREQUISITES",
        "full_backfill_authorized": authorized,
        "technical_ready": technical_ready,
        "operator_configured": bool(settings.operator_id and settings.operator_id.strip()),
        "attestation_status": attestation_status,
        "required_gates": gate_states,
        "blocking_reasons": blocking_reasons,
        "worker_preflight": preflight,
    }


class BackfillAuditRepository:
    """Audit de bout en bout des volumes, détection des quasi-doublons résiduels et reconstruction des bilans (Gate 10)."""

    def __init__(self, settings: Settings, *, timeout: float = 5.0):
        if settings.database_url is None:
            raise BackfillError("DATABASE_URL nécessaire pour l’audit du Gate 10.")
        self.settings = settings
        self.timeout = timeout

    def _connect(self):
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(
            self.settings.database_url,
            connect_timeout=ceil(self.timeout),
            autocommit=True,
            row_factory=dict_row,
        )

    def reconcile_pipeline_volumes(self) -> dict[str, object]:
        """Vérifie les équations comptables strictes entre sources RAW, candidats, revues, mentions et événements."""
        snapshot = AnalyticsRepository(self.settings, timeout=self.timeout).fetch_snapshot()
        vols = snapshot["volumes"]

        invariants: dict[str, bool] = {
            "source_versions_partition": (
                vols["total_source_versions"]
                == vols["regular_message_versions"] + vols["service_message_versions"]
            ),
            "candidates_quality_partition": (
                vols["total_candidates"]
                == vols["auto_validated_candidates"]
                + vols["review_required_candidates"]
                + vols["human_validated_candidates"]
                + vols["rejected_candidates"]
            ),
            "mentions_bounded_by_human_validated_candidates": (
                vols["total_mentions"] == vols["human_validated_candidates"]
            ),
            "active_mentions_bounded_by_total_mentions": (
                vols["active_assigned_mentions"] <= vols["total_mentions"]
            ),
            "active_events_have_at_least_one_active_mention": (
                vols["active_canonical_events"] <= vols["active_assigned_mentions"]
            ),
        }

        failed = [name for name, ok in invariants.items() if not ok]
        return {
            "status": "RECONCILED" if not failed else "INVARIANT_VIOLATION",
            "volumes": vols,
            "invariants": invariants,
            "failed_invariants": failed,
        }

    def detect_residual_near_duplicates(
        self,
        *,
        similarity_threshold: float = 0.88,
        temporal_window_days: int = 7,
        limit: int = 100,
    ) -> list[NearDuplicatePair]:
        """Recherche les paires d’événements canoniques actifs proches dans le même espace vectoriel (Gate 10)."""
        if not math.isfinite(similarity_threshold) or not 0.0 < similarity_threshold <= 1.0:
            raise BackfillError("similarity_threshold doit être compris entre 0 exclu et 1 inclus.")
        if type(limit) is not int or not 1 <= limit <= 500:
            raise BackfillError("limit doit être compris entre 1 et 500.")
        max_distance = 1.0 - similarity_threshold

        import psycopg
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    "SELECT "
                    "e1.event_id AS left_event_id, "
                    "e2.event_id AS right_event_id, "
                    "e1.event_type, "
                    "e1.event_subtype, "
                    "e1.event_date AS left_date, "
                    "e2.event_date AS right_date, "
                    "COALESCE(e1.region, e2.region) AS region, "
                    "COALESCE(e1.city, e2.city) AS city, "
                    "ee1.embedding_spec_id, "
                    "(ee1.embedding <=> ee2.embedding) AS cosine_distance "
                    "FROM core.event_embeddings ee1 "
                    "JOIN core.event_embeddings ee2 "
                    "  ON ee1.embedding_spec_id = ee2.embedding_spec_id "
                    " AND ee1.event_id < ee2.event_id "
                    " AND ee1.is_current = true "
                    " AND ee2.is_current = true "
                    "JOIN core.events e1 ON e1.event_id = ee1.event_id "
                    "JOIN core.events e2 ON e2.event_id = ee2.event_id "
                    "WHERE e1.status = 'ACTIVE' "
                    "  AND e2.status = 'ACTIVE' "
                    "  AND e1.event_type = e2.event_type "
                    "  AND (e1.region IS NULL OR e2.region IS NULL OR e1.region = e2.region) "
                    "  AND (e1.event_date IS NULL OR e2.event_date IS NULL "
                    "       OR abs(e1.event_date - e2.event_date) <= %s) "
                    "  AND (ee1.embedding <=> ee2.embedding) <= %s "
                    "ORDER BY (ee1.embedding <=> ee2.embedding) ASC, e1.event_id ASC, e2.event_id ASC "
                    "LIMIT %s",
                    (temporal_window_days, max_distance, limit),
                ).fetchall()
        except psycopg.Error:
            raise BackfillError("Recherche PostgreSQL des quasi-doublons résiduels impossible.") from None

        pairs: list[NearDuplicatePair] = []
        for row in rows:
            dist = float(row["cosine_distance"])
            sim = round(max(-1.0, min(1.0, 1.0 - dist)), 6)
            pairs.append(
                NearDuplicatePair(
                    left_event_id=int(row["left_event_id"]),
                    right_event_id=int(row["right_event_id"]),
                    event_type=str(row["event_type"]),
                    event_subtype=str(row["event_subtype"]) if row["event_subtype"] is not None else None,
                    left_date=row["left_date"].isoformat() if row["left_date"] is not None else None,
                    right_date=row["right_date"].isoformat() if row["right_date"] is not None else None,
                    region=str(row["region"]) if row["region"] is not None else None,
                    city=str(row["city"]) if row["city"] is not None else None,
                    embedding_spec_id=int(row["embedding_spec_id"]),
                    cosine_similarity=sim,
                    cosine_distance=round(dist, 6),
                )
            )
        return pairs

    def verify_impact_reconstruction(self) -> dict[str, object]:
        """Vérifie que chaque bilan courant dans core.event_impacts correspond exactement à current_revision_id et à ses preuves."""
        import psycopg
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    "SELECT "
                    "e.event_id, e.status, e.current_revision_id, e.current_revision_no, "
                    "r.revision_no AS rev_table_no, r.after_json, "
                    "i.revision_id AS impact_revision_id, "
                    "i.death_count, i.injured_count, i.missing_count, i.displaced_count, "
                    "i.arrested_count, i.kidnapped_count, i.rescued_count "
                    "FROM core.events e "
                    "JOIN core.event_revisions r ON r.event_id = e.event_id AND r.revision_id = e.current_revision_id "
                    "JOIN core.event_impacts i ON i.event_id = e.event_id "
                    "WHERE e.status = 'ACTIVE' "
                    "ORDER BY e.event_id"
                ).fetchall()
        except psycopg.Error:
            raise BackfillError("Vérification PostgreSQL de la reconstruction des bilans impossible.") from None

        discrepancies: list[dict[str, object]] = []
        for row in rows:
            event_id = int(row["event_id"])
            if row["current_revision_id"] != row["impact_revision_id"] or row["current_revision_no"] != row["rev_table_no"]:
                discrepancies.append({
                    "event_id": event_id,
                    "issue": "REVISION_POINTER_MISMATCH",
                })
                continue
            after_impacts = (row["after_json"] or {}).get("impact") or {}
            impact_sources = (row["after_json"] or {}).get("impact_sources") or {}
            for field in IMPACT_FIELDS:
                table_val = row[field]
                rev_val = after_impacts.get(field)
                if table_val != rev_val:
                    discrepancies.append({
                        "event_id": event_id,
                        "field": field,
                        "issue": "IMPACT_VALUE_MISMATCH",
                    })
                if table_val is not None and field not in impact_sources:
                    discrepancies.append({
                        "event_id": event_id,
                        "field": field,
                        "issue": "MISSING_IMPACT_PROVENANCE_SOURCE",
                    })

        return {
            "status": "VERIFIED" if not discrepancies else "DISCREPANCY_FOUND",
            "checked_active_events": len(rows),
            "discrepancy_count": len(discrepancies),
            "discrepancies": discrepancies,
        }

    def build_quality_report(
        self,
        *,
        similarity_threshold: float = 0.88,
        gate_attestation_path: Path | None = None,
    ) -> dict[str, object]:
        """Publie le rapport qualité consolidé du Gate 10 (volumes, file de jobs, revues, bilans et quasi-doublons)."""
        prereqs = check_backfill_prerequisites(
            self.settings,
            gate_attestation_path=gate_attestation_path,
            timeout=self.timeout,
        )
        queue_state = JobQueue(self.settings, timeout=self.timeout).queue_status()
        volume_audit = self.reconcile_pipeline_volumes()
        impact_audit = self.verify_impact_reconstruction()
        near_duplicates = [
            pair.to_dict()
            for pair in self.detect_residual_near_duplicates(similarity_threshold=similarity_threshold)
        ]

        import psycopg
        try:
            with self._connect() as connection:
                review_breakdown = connection.execute(
                    "SELECT stage_origin, reason_code, status, count(*)::integer AS case_count "
                    "FROM staging.review_cases "
                    "GROUP BY stage_origin, reason_code, status "
                    "ORDER BY stage_origin, reason_code, status"
                ).fetchall()
                decision_breakdown = connection.execute(
                    "SELECT decision, count(*)::integer AS decision_count "
                    "FROM audit.match_decisions "
                    "GROUP BY decision ORDER BY decision"
                ).fetchall()
        except psycopg.Error:
            raise BackfillError("Lecture PostgreSQL de l’inventaire des revues impossible.") from None

        overall_ok = (
            volume_audit["status"] == "RECONCILED"
            and impact_audit["status"] == "VERIFIED"
            and queue_state["stale_lease_count"] == 0
        )

        report = {
            "report_version": BACKFILL_REPORT_VERSION,
            "application_version": __version__,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "status": "OK" if overall_ok else "ATTENTION_REQUIRED",
            "backfill_prerequisites": prereqs,
            "volume_reconciliation": volume_audit,
            "impact_reconstruction": impact_audit,
            "queue_status": queue_state,
            "review_inventory": [
                {
                    "stage_origin": str(r["stage_origin"]),
                    "reason_code": str(r["reason_code"]),
                    "status": str(r["status"]),
                    "count": int(r["case_count"]),
                }
                for r in review_breakdown
            ],
            "match_decisions_summary": {
                str(r["decision"]): int(r["decision_count"]) for r in decision_breakdown
            },
            "near_duplicates": {
                "similarity_threshold": similarity_threshold,
                "count": len(near_duplicates),
                "pairs": near_duplicates,
            },
        }
        report["report_sha256"] = canonical_sha256(report)
        return report


def run_backfill_pipeline(
    settings: Settings,
    *,
    gate_attestation_path: Path | None = None,
    source_name: str | None = None,
    max_jobs: int | None = None,
    stages: tuple[str, ...] | None = None,
    worker_id: str = "backfill-worker-1",
    timeout: float = 5.0,
    llm_timeout: float = 180.0,
    now: datetime | None = None,
) -> dict[str, object]:
    """Enchaîne EXTRACT → VALIDATE → EMBED → MATCH (ou un sous-ensemble --stages) après validation des prérequis."""
    cleaned_worker = worker_id.strip() if isinstance(worker_id, str) else ""
    if not cleaned_worker:
        raise BackfillError("worker_id ne peut pas être vide.")
    if max_jobs is not None and (type(max_jobs) is not int or max_jobs <= 0):
        raise BackfillError("max_jobs doit être un entier strictement positif.")
    if source_name is not None and (not isinstance(source_name, str) or not source_name.strip()):
        raise BackfillError("source_name ne peut pas être vide.")
    if stages is None:
        active_stages = BACKFILL_EXECUTION_STAGES
    else:
        normalized: list[str] = []
        for raw_stage in stages:
            st_name = raw_stage.strip().upper() if isinstance(raw_stage, str) else ""
            if st_name not in BACKFILL_EXECUTION_STAGES:
                raise BackfillError(f"Étape backfill inconnue : {raw_stage!r}.")
            if st_name not in normalized:
                normalized.append(st_name)
        if not normalized:
            raise BackfillError("stages doit contenir au moins une étape valide.")
        active_stages = tuple(normalized)

    prereqs = check_backfill_prerequisites(
        settings,
        gate_attestation_path=gate_attestation_path,
        timeout=timeout,
    )
    if not prereqs["full_backfill_authorized"]:
        return {
            "run_version": BACKFILL_RUN_VERSION,
            "status": "BLOCKED_BY_PREREQUISITES",
            "full_backfill_authorized": False,
            "worker_id": cleaned_worker,
            "processed_jobs": 0,
            "backfill_prerequisites": prereqs,
        }

    queue = JobQueue(settings, timeout=timeout)
    run_spec = ProcessingRunSpec.from_settings(settings)
    enqueue_summary = (
        queue.enqueue_extract_jobs(
            run_spec,
            source_name=source_name.strip() if source_name else None,
            now=now,
        )
        if "EXTRACT" in active_stages
        else None
    )

    extraction_provider = OllamaExtractionProvider(settings, timeout=llm_timeout)
    embedding_provider = OllamaEmbeddingProvider(settings, timeout=llm_timeout)
    embedding_repo = EmbeddingRepository(settings, timeout=timeout)
    # Marge de 120 s au-delà du timeout LLM pour que complete_job/fail_job écrive avant expiration du bail
    llm_lease_seconds = min(3600.0, max(180.0, float(llm_timeout) + 120.0))

    stage_counts: dict[str, dict[str, int]] = {
        stage: {"SUCCEEDED": 0, "RETRY_WAIT": 0, "FAILED": 0, "BLOCKED": 0}
        for stage in BACKFILL_EXECUTION_STAGES
    }
    processed_jobs = 0

    def _step(stage: str) -> dict | None:
        if stage == "EXTRACT":
            return process_next_extract_job(
                settings, queue, run_spec, extraction_provider,
                worker_id=cleaned_worker, lease_seconds=llm_lease_seconds, now=now,
            )
        if stage == "VALIDATE":
            return process_next_validate_job(
                settings, queue, run_spec,
                worker_id=cleaned_worker, now=now,
            )
        if stage == "EMBED":
            return process_next_embed_job(
                settings, queue, embedding_provider, embedding_repo, run_spec,
                worker_id=cleaned_worker, lease_seconds=llm_lease_seconds, now=now,
            )
        return process_next_match_job(
            settings, queue, run_spec,
            worker_id=cleaned_worker, now=now,
        )

    limit_reached = False
    while True:
        if max_jobs is not None and processed_jobs >= max_jobs:
            limit_reached = True
            break
        progressed = False
        for stage in active_stages:
            result = _step(stage)
            if result is not None:
                progressed = True
                processed_jobs += 1
                st = str(result.get("status", "SUCCEEDED"))
                stage_counts[stage][st] = stage_counts[stage].get(st, 0) + 1
                break
        if not progressed:
            break

    queue_after = queue.queue_status(now=now)
    failed_count = sum(stage_counts[s].get("FAILED", 0) for s in BACKFILL_EXECUTION_STAGES)
    retry_wait_count = sum(stage_counts[s].get("RETRY_WAIT", 0) for s in BACKFILL_EXECUTION_STAGES)

    if failed_count > 0 or retry_wait_count > 0:
        status = "COMPLETED_WITH_ERRORS"
    elif limit_reached:
        status = "PARTIAL_MAX_JOBS_REACHED"
    else:
        status = "COMPLETED"

    return {
        "run_version": BACKFILL_RUN_VERSION,
        "status": status,
        "full_backfill_authorized": True,
        "worker_id": cleaned_worker,
        "processing_run_id": str(run_spec.processing_run_id),
        "run_fingerprint": run_spec.run_fingerprint,
        "source_name": source_name.strip() if source_name else None,
        "stages": list(active_stages),
        "max_jobs": max_jobs,
        "processed_jobs": processed_jobs,
        "enqueue_summary": enqueue_summary,
        "stage_counts": stage_counts,
        "backfill_prerequisites": prereqs,
        "queue_status": queue_after,
    }
