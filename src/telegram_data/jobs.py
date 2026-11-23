"""File durable PostgreSQL, réservations à bail temporaire, artefacts d’étapes et reprise (Gate 4)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from math import ceil
import re
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from telegram_data import __version__
from telegram_data.settings import Settings


STAGES = ("EXTRACT", "VALIDATE", "EMBED", "MATCH", "APPLY")
JOB_STATUSES = ("PENDING", "CLAIMED", "RETRY_WAIT", "SUCCEEDED", "BLOCKED", "FAILED")
QUALITY_STATUSES = ("AUTO_VALIDATED", "REVIEW_REQUIRED", "HUMAN_VALIDATED", "REJECTED")
REVIEW_STATUSES = ("OPEN", "RESOLVED", "CANCELLED")
MATCH_DECISIONS = ("NEW_EVENT", "SAME_EVENT", "UPDATE_PROPOSED", "REVIEW_REQUIRED")

APPLY_CLAIM_LOCK = int.from_bytes(b"TGRAMAPP", "big")


class JobError(ValueError):
    """Erreur d’orchestration ou de file durable affichable sans secret SQL."""


class LeaseExpiredError(JobError):
    """Écriture refusée : réservation absente, expirée ou reprise par un autre worker."""


@dataclass(frozen=True)
class ProcessingRunSpec:
    extraction_model: str
    embedding_model: str
    prompt_version: str = "extract-v1"
    schema_version: str = "event-candidate-v1"
    taxonomy_version: str = "v3"
    geo_ref_version: str = "geo-v1"
    matching_policy_id: str = "v1-review-first-001"
    application_version: str = __version__

    def __post_init__(self) -> None:
        for field_name in (
            "extraction_model", "embedding_model", "prompt_version",
            "schema_version", "taxonomy_version", "geo_ref_version",
            "matching_policy_id", "application_version",
        ):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise JobError(f"Spécification de run invalide : {field_name} vide.")

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        prompt_version: str = "extract-v1",
        schema_version: str = "event-candidate-v1",
        taxonomy_version: str = "v3",
        geo_ref_version: str = "geo-v1",
        matching_policy_id: str = "v1-review-first-001",
    ) -> ProcessingRunSpec:
        return cls(
            extraction_model=settings.extraction_model,
            embedding_model=settings.embedding_model,
            prompt_version=prompt_version,
            schema_version=schema_version,
            taxonomy_version=taxonomy_version,
            geo_ref_version=geo_ref_version,
            matching_policy_id=matching_policy_id,
        )

    def to_canonical_dict(self) -> dict[str, str]:
        return {
            "application_version": self.application_version,
            "embedding_model": self.embedding_model,
            "extraction_model": self.extraction_model,
            "geo_ref_version": self.geo_ref_version,
            "matching_policy_id": self.matching_policy_id,
            "prompt_version": self.prompt_version,
            "schema_version": self.schema_version,
            "taxonomy_version": self.taxonomy_version,
        }

    @property
    def run_fingerprint(self) -> str:
        return canonical_sha256(self.to_canonical_dict())

    @property
    def processing_run_id(self) -> UUID:
        return uuid5(NAMESPACE_URL, f"telegram-data:run:{self.run_fingerprint}")


@dataclass(frozen=True)
class ClaimedJob:
    job_id: int
    job_key: str
    stage: str
    entity_type: str
    entity_id: int
    source_message_id: int
    candidate_id: int | None
    processing_run_id: str
    input_fingerprint: str
    attempts: int
    max_attempts: int
    worker_id: str
    lease_token: str
    lease_expires_at: datetime


def canonical_json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def canonical_sha256(value: object) -> str:
    return sha256(canonical_json_bytes(value)).hexdigest()


def compute_job_key(
    stage: str,
    entity_type: str,
    entity_id: int,
    processing_run_id: UUID | str,
    input_fingerprint: str,
) -> str:
    if stage not in STAGES:
        raise JobError(f"Étape inconnue : {stage}")
    if entity_type not in {"SOURCE_MESSAGE", "EVENT_CANDIDATE"}:
        raise JobError(f"Type d’entité inconnu : {entity_type}")
    if type(entity_id) is not int or entity_id <= 0:
        raise JobError("entity_id doit être un entier strictement positif.")
    if not isinstance(input_fingerprint, str) or not re.fullmatch(r"[a-f0-9]{64}", input_fingerprint):
        raise JobError("input_fingerprint doit être une empreinte SHA-256 hexadécimale.")
    return canonical_sha256({
        "entity_id": entity_id,
        "entity_type": entity_type,
        "input_fingerprint": input_fingerprint,
        "processing_run_id": str(processing_run_id),
        "stage": stage,
    })


def extract_input_fingerprint(source_revision_hash: str, run_spec: ProcessingRunSpec) -> str:
    return canonical_sha256({
        "extraction_model": run_spec.extraction_model,
        "prompt_version": run_spec.prompt_version,
        "schema_version": run_spec.schema_version,
        "source_revision_hash": source_revision_hash,
        "stage": "EXTRACT",
    })


def validate_input_fingerprint(extraction_sha256: str, run_spec: ProcessingRunSpec) -> str:
    return canonical_sha256({
        "extraction_sha256": extraction_sha256,
        "geo_ref_version": run_spec.geo_ref_version,
        "stage": "VALIDATE",
        "taxonomy_version": run_spec.taxonomy_version,
    })


def embed_input_fingerprint(
    normalized_sha256: str,
    run_spec: ProcessingRunSpec,
    signature_version: str = "sig-v1",
) -> str:
    return canonical_sha256({
        "embedding_model": run_spec.embedding_model,
        "normalized_sha256": normalized_sha256,
        "signature_version": signature_version,
        "stage": "EMBED",
    })


def match_input_fingerprint(embed_artifact_sha256: str, run_spec: ProcessingRunSpec) -> str:
    return canonical_sha256({
        "embed_artifact_sha256": embed_artifact_sha256,
        "matching_policy_id": run_spec.matching_policy_id,
        "stage": "MATCH",
    })


def apply_input_fingerprint(match_artifact_sha256: str, run_spec: ProcessingRunSpec) -> str:
    return canonical_sha256({
        "match_artifact_sha256": match_artifact_sha256,
        "matching_policy_id": run_spec.matching_policy_id,
        "stage": "APPLY",
    })


def ensure_utc(instant: datetime | None) -> datetime:
    if instant is None:
        return datetime.now(timezone.utc)
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise JobError("Les horodatages de file durable doivent comporter un fuseau explicite (UTC).")
    return instant.astimezone(timezone.utc)


class JobQueue:
    """Orchestrateur transactionnel de la file durable PostgreSQL (Gate 4)."""

    def __init__(self, settings: Settings, *, timeout: float = 5.0):
        if settings.database_url is None:
            raise JobError("DATABASE_URL nécessaire pour la file de jobs.")
        self.settings = settings
        self.timeout = timeout

    def _connect(self):
        import psycopg
        return psycopg.connect(
            self.settings.database_url,
            connect_timeout=ceil(self.timeout),
            autocommit=True,
        )

    @staticmethod
    def _require_tables(connection) -> None:
        row = connection.execute(
            "SELECT to_regclass('audit.processing_runs'), "
            "to_regclass('pipeline.processing_jobs'), "
            "to_regclass('pipeline.stage_artifacts'), "
            "to_regclass('staging.extraction_runs'), "
            "to_regclass('staging.event_candidates'), "
            "to_regclass('staging.review_cases'), "
            "to_regclass('audit.pipeline_errors')"
        ).fetchone()
        if not row or any(item is None for item in row):
            raise JobError("Tables du Gate 4 absentes ; appliquer les migrations (telegram-data migrate apply).")

    def ensure_processing_run(self, spec: ProcessingRunSpec) -> str:
        import psycopg
        try:
            with self._connect() as connection:
                self._require_tables(connection)
                with connection.transaction():
                    row = connection.execute(
                        "INSERT INTO audit.processing_runs ("
                        "processing_run_id, run_fingerprint, application_version, "
                        "extraction_model, embedding_model, prompt_version, "
                        "schema_version, taxonomy_version, geo_ref_version, matching_policy_id"
                        ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                        "ON CONFLICT (run_fingerprint) DO UPDATE "
                        "SET updated_at = clock_timestamp() "
                        "RETURNING processing_run_id",
                        (
                            str(spec.processing_run_id),
                            spec.run_fingerprint,
                            spec.application_version,
                            spec.extraction_model,
                            spec.embedding_model,
                            spec.prompt_version,
                            spec.schema_version,
                            spec.taxonomy_version,
                            spec.geo_ref_version,
                            spec.matching_policy_id,
                        ),
                    ).fetchone()
                    return str(row[0])
        except psycopg.Error as error:
            raise self._wrap_pg_error(error) from None

    def enqueue_extract_jobs(
        self,
        spec: ProcessingRunSpec,
        *,
        source_name: str | None = None,
        max_attempts: int = 3,
        now: datetime | None = None,
    ) -> dict[str, int | str]:
        if type(max_attempts) is not int or max_attempts < 1:
            raise JobError("max_attempts doit être un entier supérieur ou égal à 1.")
        current_time = ensure_utc(now)
        import psycopg
        try:
            with self._connect() as connection:
                self._require_tables(connection)
                with connection.transaction():
                    run_id = str(spec.processing_run_id)
                    connection.execute(
                        "INSERT INTO audit.processing_runs ("
                        "processing_run_id, run_fingerprint, application_version, "
                        "extraction_model, embedding_model, prompt_version, "
                        "schema_version, taxonomy_version, geo_ref_version, matching_policy_id"
                        ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                        "ON CONFLICT (run_fingerprint) DO NOTHING",
                        (
                            run_id,
                            spec.run_fingerprint,
                            spec.application_version,
                            spec.extraction_model,
                            spec.embedding_model,
                            spec.prompt_version,
                            spec.schema_version,
                            spec.taxonomy_version,
                            spec.geo_ref_version,
                            spec.matching_policy_id,
                        ),
                    )
                    if source_name is not None:
                        sources = connection.execute(
                            "SELECT source_message_id, source_revision_hash "
                            "FROM raw.source_messages WHERE source_name = %s "
                            "ORDER BY source_message_id",
                            (source_name,),
                        ).fetchall()
                    else:
                        sources = connection.execute(
                            "SELECT source_message_id, source_revision_hash "
                            "FROM raw.source_messages ORDER BY source_message_id"
                        ).fetchall()

                    enqueued = 0
                    existing = 0
                    for source_message_id, source_revision_hash in sources:
                        fp = extract_input_fingerprint(source_revision_hash, spec)
                        jkey = compute_job_key("EXTRACT", "SOURCE_MESSAGE", source_message_id, run_id, fp)
                        inserted = connection.execute(
                            "INSERT INTO pipeline.processing_jobs ("
                            "job_key, stage, entity_type, entity_id, source_message_id, "
                            "candidate_id, processing_run_id, input_fingerprint, "
                            "status, max_attempts, available_at, created_at, updated_at"
                            ") VALUES (%s, 'EXTRACT', 'SOURCE_MESSAGE', %s, %s, NULL, %s, %s, 'PENDING', %s, %s, %s, %s) "
                            "ON CONFLICT (job_key) DO NOTHING RETURNING job_id",
                            (jkey, source_message_id, source_message_id, run_id, fp,
                             max_attempts, current_time, current_time, current_time),
                        ).fetchone()
                        if inserted is not None:
                            enqueued += 1
                        else:
                            existing += 1
                    return {
                        "processing_run_id": run_id,
                        "run_fingerprint": spec.run_fingerprint,
                        "total_sources": len(sources),
                        "enqueued_jobs": enqueued,
                        "existing_jobs": existing,
                    }
        except psycopg.Error as error:
            raise self._wrap_pg_error(error) from None

    def claim_next_job(
        self,
        *,
        worker_id: str,
        stages: tuple[str, ...] = STAGES,
        processing_run_id: str | None = None,
        lease_seconds: float = 60.0,
        now: datetime | None = None,
    ) -> ClaimedJob | None:
        cleaned_worker = worker_id.strip() if isinstance(worker_id, str) else ""
        if not cleaned_worker:
            raise JobError("worker_id ne peut pas être vide.")
        if not stages or any(stage not in STAGES for stage in stages):
            raise JobError("Liste d’étapes invalide pour la réservation.")
        if lease_seconds <= 0 or lease_seconds > 3600:
            raise JobError("lease_seconds doit être compris entre 0 exclu et 3600 inclus.")

        current_time = ensure_utc(now)
        expires_at = current_time + timedelta(seconds=lease_seconds)

        import psycopg
        try:
            with self._connect() as connection:
                self._require_tables(connection)
                with connection.transaction():
                    connection.execute("SET LOCAL lock_timeout = '5000ms'")
                    connection.execute("SET LOCAL statement_timeout = '30000ms'")

                    # 1. Basculer en FAILED les réservations expirées ayant déjà atteint max_attempts
                    expired_exhausted = connection.execute(
                        "SELECT job_id, processing_run_id, stage, attempts, worker_id "
                        "FROM pipeline.processing_jobs "
                        "WHERE status = 'CLAIMED' AND lease_expires_at <= %s AND attempts >= max_attempts "
                        "FOR UPDATE SKIP LOCKED",
                        (current_time,),
                    ).fetchall()
                    for job_id, run_id, stage, attempts, old_worker in expired_exhausted:
                        connection.execute(
                            "UPDATE pipeline.processing_jobs "
                            "SET status = 'FAILED', worker_id = NULL, lease_token = NULL, "
                            "lease_expires_at = NULL, last_error_code = 'LEASE_EXPIRED_MAX_ATTEMPTS', "
                            "last_error = 'Bail expiré après épuisement des tentatives autorisées.', "
                            "updated_at = %s WHERE job_id = %s",
                            (current_time, job_id),
                        )
                        connection.execute(
                            "INSERT INTO audit.pipeline_errors "
                            "(job_id, processing_run_id, stage, attempt_no, worker_id, error_code, error_detail, is_retryable, recorded_at) "
                            "VALUES (%s, %s, %s, %s, %s, 'LEASE_EXPIRED_MAX_ATTEMPTS', "
                            "'Bail expiré après épuisement des tentatives autorisées.', false, %s)",
                            (job_id, run_id, stage, attempts, old_worker or "unknown", current_time),
                        )

                    # 2. Sérialisation pilote de APPLY : un seul job APPLY actif à la fois
                    allowed_stages = list(stages)
                    if "APPLY" in allowed_stages:
                        connection.execute("SELECT pg_advisory_xact_lock(%s)", (APPLY_CLAIM_LOCK,))
                        active_apply = connection.execute(
                            "SELECT 1 FROM pipeline.processing_jobs "
                            "WHERE stage = 'APPLY' AND status = 'CLAIMED' AND lease_expires_at > %s LIMIT 1",
                            (current_time,),
                        ).fetchone()
                        if active_apply is not None:
                            allowed_stages = [s for s in allowed_stages if s != "APPLY"]
                            if not allowed_stages:
                                return None

                    row = connection.execute(
                        "SELECT job_id, job_key, stage, entity_type, entity_id, "
                        "source_message_id, candidate_id, processing_run_id, input_fingerprint, "
                        "attempts, max_attempts "
                        "FROM pipeline.processing_jobs "
                        "WHERE stage = ANY(%s) AND (%s::uuid IS NULL OR processing_run_id=%s::uuid) "
                        "AND attempts < max_attempts AND ("
                        "  (status IN ('PENDING', 'RETRY_WAIT') AND available_at <= %s) "
                        "  OR (status = 'CLAIMED' AND lease_expires_at <= %s)"
                        ") "
                        "ORDER BY job_id ASC "
                        "FOR UPDATE SKIP LOCKED LIMIT 1",
                        (allowed_stages, processing_run_id, processing_run_id, current_time, current_time),
                    ).fetchone()
                    if row is None:
                        return None

                    new_token = str(uuid4())
                    new_attempts = int(row[9]) + 1
                    connection.execute(
                        "UPDATE pipeline.processing_jobs "
                        "SET status = 'CLAIMED', attempts = %s, worker_id = %s, "
                        "lease_token = %s, lease_expires_at = %s, updated_at = %s "
                        "WHERE job_id = %s",
                        (new_attempts, cleaned_worker, new_token, expires_at, current_time, row[0]),
                    )
                    return ClaimedJob(
                        job_id=int(row[0]),
                        job_key=str(row[1]),
                        stage=str(row[2]),
                        entity_type=str(row[3]),
                        entity_id=int(row[4]),
                        source_message_id=int(row[5]),
                        candidate_id=int(row[6]) if row[6] is not None else None,
                        processing_run_id=str(row[7]),
                        input_fingerprint=str(row[8]),
                        attempts=new_attempts,
                        max_attempts=int(row[10]),
                        worker_id=cleaned_worker,
                        lease_token=new_token,
                        lease_expires_at=expires_at,
                    )
        except psycopg.Error as error:
            raise self._wrap_pg_error(error) from None

    @staticmethod
    def _verify_active_lease(connection, job_id: int, worker_id: str,
                             lease_token: str, current_time: datetime) -> tuple:
        try:
            UUID(str(lease_token))
        except ValueError:
            raise LeaseExpiredError("Format de lease_token invalide ; écriture refusée.") from None
        row = connection.execute(
            "SELECT job_id, stage, entity_type, entity_id, source_message_id, candidate_id, "
            "processing_run_id, input_fingerprint, status, attempts, max_attempts, "
            "worker_id, lease_token::text, lease_expires_at "
            "FROM pipeline.processing_jobs WHERE job_id = %s FOR UPDATE",
            (job_id,),
        ).fetchone()
        if row is None:
            raise JobError(f"Job introuvable : {job_id}")
        status, db_worker, db_token, expires_at = row[8], row[11], row[12], row[13]
        if (
            status != "CLAIMED"
            or db_worker != worker_id
            or db_token != str(lease_token)
            or expires_at is None
            or expires_at <= current_time
        ):
            raise LeaseExpiredError(
                "Jeton de réservation expiré, absent ou repris par un autre worker ; écriture refusée."
            )
        return row

    def complete_extract_job(
        self,
        *,
        job_id: int,
        worker_id: str,
        lease_token: str,
        run_spec: ProcessingRunSpec,
        candidates: list[dict],
        raw_output: dict,
        model_digest: str | None = None,
        latency_ms: int | None = None,
        artifact_version: str = "extract-artifact-v1",
        now: datetime | None = None,
    ) -> dict:
        if not isinstance(candidates, list) or any(not isinstance(c, dict) for c in candidates):
            raise JobError("candidates doit être une liste d’objets JSON.")
        if not isinstance(raw_output, dict):
            raise JobError("raw_output doit être un objet JSON.")
        current_time = ensure_utc(now)

        import psycopg
        try:
            with self._connect() as connection:
                self._require_tables(connection)
                with connection.transaction():
                    row = self._verify_active_lease(connection, job_id, worker_id, lease_token, current_time)
                    stage, source_message_id, run_id, input_fp, attempts, max_attempts = (
                        row[1], int(row[4]), str(row[6]), str(row[7]), int(row[9]), int(row[10])
                    )
                    if stage != "EXTRACT":
                        raise JobError(f"complete_extract_job appelé sur une étape {stage}.")

                    run_row = connection.execute(
                        "INSERT INTO staging.extraction_runs ("
                        "job_id, source_message_id, processing_run_id, input_fingerprint, "
                        "model_id, model_digest, prompt_version, schema_version, "
                        "attempt_no, candidate_count, raw_output, latency_ms, created_at"
                        ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s) "
                        "RETURNING extraction_run_id",
                        (
                            job_id, source_message_id, run_id, input_fp,
                            run_spec.extraction_model, model_digest,
                            run_spec.prompt_version, run_spec.schema_version,
                            attempts, len(candidates),
                            json.dumps(raw_output, ensure_ascii=False),
                            latency_ms, current_time,
                        ),
                    ).fetchone()
                    extraction_run_id = int(run_row[0])

                    created_candidates: list[int] = []
                    enqueued_validate_jobs: list[int] = []
                    for ordinal, candidate_payload in enumerate(candidates, start=1):
                        ext_sha = canonical_sha256(candidate_payload)
                        cand_row = connection.execute(
                            "INSERT INTO staging.event_candidates ("
                            "extraction_run_id, source_message_id, processing_run_id, "
                            "ordinal, extraction_json, extraction_sha256, created_at, updated_at"
                            ") VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, %s) "
                            "RETURNING candidate_id",
                            (
                                extraction_run_id, source_message_id, run_id,
                                ordinal, json.dumps(candidate_payload, ensure_ascii=False),
                                ext_sha, current_time, current_time,
                            ),
                        ).fetchone()
                        candidate_id = int(cand_row[0])
                        created_candidates.append(candidate_id)

                        val_fp = validate_input_fingerprint(ext_sha, run_spec)
                        val_key = compute_job_key("VALIDATE", "EVENT_CANDIDATE", candidate_id, run_id, val_fp)
                        val_job = connection.execute(
                            "INSERT INTO pipeline.processing_jobs ("
                            "job_key, stage, entity_type, entity_id, source_message_id, "
                            "candidate_id, processing_run_id, input_fingerprint, "
                            "status, max_attempts, available_at, created_at, updated_at"
                            ") VALUES (%s, 'VALIDATE', 'EVENT_CANDIDATE', %s, %s, %s, %s, %s, "
                            "'PENDING', %s, %s, %s, %s) "
                            "ON CONFLICT (job_key) DO NOTHING RETURNING job_id",
                            (
                                val_key, candidate_id, source_message_id, candidate_id,
                                run_id, val_fp, max_attempts,
                                current_time, current_time, current_time,
                            ),
                        ).fetchone()
                        if val_job is not None:
                            enqueued_validate_jobs.append(int(val_job[0]))

                    artifact_payload = {
                        "candidate_count": len(candidates),
                        "candidate_ids": created_candidates,
                        "extraction_run_id": extraction_run_id,
                        "raw_output": raw_output,
                    }
                    self._record_artifact_and_succeed(
                        connection,
                        job_id=job_id,
                        stage="EXTRACT",
                        entity_type="SOURCE_MESSAGE",
                        entity_id=source_message_id,
                        source_message_id=source_message_id,
                        candidate_id=None,
                        processing_run_id=run_id,
                        input_fingerprint=input_fp,
                        artifact_version=artifact_version,
                        artifact_payload=artifact_payload,
                        quality_status=None,
                        review_status=None,
                        current_time=current_time,
                    )
                    return {
                        "job_id": job_id,
                        "status": "SUCCEEDED",
                        "extraction_run_id": extraction_run_id,
                        "candidate_ids": created_candidates,
                        "validate_job_ids": enqueued_validate_jobs,
                    }
        except psycopg.Error as error:
            raise self._wrap_pg_error(error) from None

    def complete_validate_job(
        self,
        *,
        job_id: int,
        worker_id: str,
        lease_token: str,
        run_spec: ProcessingRunSpec,
        normalized_json: dict,
        quality_status: str,
        quality_score: float | None = None,
        review_reason_code: str | None = None,
        review_reason_detail: str | None = None,
        signature_version: str = "sig-v1",
        artifact_version: str = "validate-artifact-v1",
        now: datetime | None = None,
    ) -> dict:
        if quality_status not in QUALITY_STATUSES:
            raise JobError(f"quality_status invalide : {quality_status}")
        if not isinstance(normalized_json, dict):
            raise JobError("normalized_json doit être un objet JSON.")
        if quality_status == "REVIEW_REQUIRED" and (not review_reason_code or not review_reason_detail):
            raise JobError("Un candidat REVIEW_REQUIRED doit préciser review_reason_code et review_reason_detail.")
        current_time = ensure_utc(now)

        import psycopg
        try:
            with self._connect() as connection:
                self._require_tables(connection)
                with connection.transaction():
                    row = self._verify_active_lease(connection, job_id, worker_id, lease_token, current_time)
                    stage, source_message_id, candidate_id, run_id, input_fp, max_attempts = (
                        row[1], int(row[4]), int(row[5]), str(row[6]), str(row[7]), int(row[10])
                    )
                    if stage != "VALIDATE":
                        raise JobError(f"complete_validate_job appelé sur une étape {stage}.")

                    connection.execute(
                        "UPDATE staging.event_candidates "
                        "SET normalized_json = %s::jsonb, quality_status = %s, "
                        "quality_score = %s, updated_at = %s "
                        "WHERE candidate_id = %s",
                        (
                            json.dumps(normalized_json, ensure_ascii=False),
                            quality_status,
                            quality_score,
                            current_time,
                            candidate_id,
                        ),
                    )

                    review_status = None
                    review_case_id = None
                    if quality_status == "REVIEW_REQUIRED":
                        review_status = "OPEN"
                        rc_row = connection.execute(
                            "INSERT INTO staging.review_cases ("
                            "candidate_id, source_message_id, processing_run_id, "
                            "stage_origin, reason_code, reason_detail, status, created_at, updated_at"
                            ") VALUES (%s, %s, %s, 'VALIDATE', %s, %s, 'OPEN', %s, %s) "
                            "ON CONFLICT (candidate_id) DO UPDATE "
                            "SET reason_code = EXCLUDED.reason_code, "
                            "reason_detail = EXCLUDED.reason_detail, "
                            "case_version = staging.review_cases.case_version + 1, "
                            "updated_at = EXCLUDED.updated_at "
                            "RETURNING review_case_id",
                            (
                                candidate_id, source_message_id, run_id,
                                review_reason_code, review_reason_detail,
                                current_time, current_time,
                            ),
                        ).fetchone()
                        review_case_id = int(rc_row[0])

                    embed_job_id = None
                    if quality_status != "REJECTED":
                        norm_sha = canonical_sha256(normalized_json)
                        emb_fp = embed_input_fingerprint(norm_sha, run_spec, signature_version=signature_version)
                        emb_key = compute_job_key("EMBED", "EVENT_CANDIDATE", candidate_id, run_id, emb_fp)
                        emb_row = connection.execute(
                            "INSERT INTO pipeline.processing_jobs ("
                            "job_key, stage, entity_type, entity_id, source_message_id, "
                            "candidate_id, processing_run_id, input_fingerprint, "
                            "status, max_attempts, available_at, created_at, updated_at"
                            ") VALUES (%s, 'EMBED', 'EVENT_CANDIDATE', %s, %s, %s, %s, %s, "
                            "'PENDING', %s, %s, %s, %s) "
                            "ON CONFLICT (job_key) DO NOTHING RETURNING job_id",
                            (
                                emb_key, candidate_id, source_message_id, candidate_id,
                                run_id, emb_fp, max_attempts,
                                current_time, current_time, current_time,
                            ),
                        ).fetchone()
                        if emb_row is not None:
                            embed_job_id = int(emb_row[0])

                    artifact_payload = {
                        "candidate_id": candidate_id,
                        "embed_job_id": embed_job_id,
                        "normalized_json": normalized_json,
                        "quality_score": quality_score,
                        "quality_status": quality_status,
                        "review_case_id": review_case_id,
                    }
                    self._record_artifact_and_succeed(
                        connection,
                        job_id=job_id,
                        stage="VALIDATE",
                        entity_type="EVENT_CANDIDATE",
                        entity_id=candidate_id,
                        source_message_id=source_message_id,
                        candidate_id=candidate_id,
                        processing_run_id=run_id,
                        input_fingerprint=input_fp,
                        artifact_version=artifact_version,
                        artifact_payload=artifact_payload,
                        quality_status=quality_status,
                        review_status=review_status,
                        current_time=current_time,
                    )
                    return {
                        "job_id": job_id,
                        "status": "SUCCEEDED",
                        "quality_status": quality_status,
                        "review_status": review_status,
                        "review_case_id": review_case_id,
                        "embed_job_id": embed_job_id,
                    }
        except psycopg.Error as error:
            raise self._wrap_pg_error(error) from None

    def complete_embed_job(
        self,
        *,
        job_id: int,
        worker_id: str,
        lease_token: str,
        run_spec: ProcessingRunSpec,
        embedding_metadata: dict,
        artifact_version: str = "embed-artifact-v1",
        now: datetime | None = None,
    ) -> dict:
        if not isinstance(embedding_metadata, dict):
            raise JobError("embedding_metadata doit être un objet JSON.")
        current_time = ensure_utc(now)

        import psycopg
        try:
            with self._connect() as connection:
                self._require_tables(connection)
                with connection.transaction():
                    row = self._verify_active_lease(connection, job_id, worker_id, lease_token, current_time)
                    stage, source_message_id, candidate_id, run_id, input_fp, max_attempts = (
                        row[1], int(row[4]), int(row[5]), str(row[6]), str(row[7]), int(row[10])
                    )
                    if stage != "EMBED":
                        raise JobError(f"complete_embed_job appelé sur une étape {stage}.")

                    artifact_sha = canonical_sha256(embedding_metadata)
                    match_fp = match_input_fingerprint(artifact_sha, run_spec)
                    match_key = compute_job_key("MATCH", "EVENT_CANDIDATE", candidate_id, run_id, match_fp)
                    match_row = connection.execute(
                        "INSERT INTO pipeline.processing_jobs ("
                        "job_key, stage, entity_type, entity_id, source_message_id, "
                        "candidate_id, processing_run_id, input_fingerprint, "
                        "status, max_attempts, available_at, created_at, updated_at"
                        ") VALUES (%s, 'MATCH', 'EVENT_CANDIDATE', %s, %s, %s, %s, %s, "
                        "'PENDING', %s, %s, %s, %s) "
                        "ON CONFLICT (job_key) DO NOTHING RETURNING job_id",
                        (
                            match_key, candidate_id, source_message_id, candidate_id,
                            run_id, match_fp, max_attempts,
                            current_time, current_time, current_time,
                        ),
                    ).fetchone()
                    match_job_id = int(match_row[0]) if match_row is not None else None

                    self._record_artifact_and_succeed(
                        connection,
                        job_id=job_id,
                        stage="EMBED",
                        entity_type="EVENT_CANDIDATE",
                        entity_id=candidate_id,
                        source_message_id=source_message_id,
                        candidate_id=candidate_id,
                        processing_run_id=run_id,
                        input_fingerprint=input_fp,
                        artifact_version=artifact_version,
                        artifact_payload=embedding_metadata,
                        quality_status=None,
                        review_status=None,
                        current_time=current_time,
                    )
                    return {
                        "job_id": job_id,
                        "status": "SUCCEEDED",
                        "match_job_id": match_job_id,
                    }
        except psycopg.Error as error:
            raise self._wrap_pg_error(error) from None

    def complete_match_job(
        self,
        *,
        job_id: int,
        worker_id: str,
        lease_token: str,
        run_spec: ProcessingRunSpec,
        decision: str,
        match_payload: dict,
        requires_human_review: bool = False,
        review_reason_code: str | None = None,
        review_reason_detail: str | None = None,
        artifact_version: str = "match-artifact-v1",
        now: datetime | None = None,
    ) -> dict:
        if decision not in MATCH_DECISIONS:
            raise JobError(f"Décision de matching invalide : {decision}")
        if not isinstance(match_payload, dict):
            raise JobError("match_payload doit être un objet JSON.")
        current_time = ensure_utc(now)

        import psycopg
        try:
            with self._connect() as connection:
                self._require_tables(connection)
                with connection.transaction():
                    row = self._verify_active_lease(connection, job_id, worker_id, lease_token, current_time)
                    stage, source_message_id, candidate_id, run_id, input_fp, max_attempts = (
                        row[1], int(row[4]), int(row[5]), str(row[6]), str(row[7]), int(row[10])
                    )
                    if stage != "MATCH":
                        raise JobError(f"complete_match_job appelé sur une étape {stage}.")

                    cand_row = connection.execute(
                        "SELECT quality_status, normalized_json FROM staging.event_candidates WHERE candidate_id = %s FOR UPDATE",
                        (candidate_id,),
                    ).fetchone()
                    current_quality = str(cand_row[0])
                    if connection.execute("SELECT 1 FROM core.event_mentions WHERE candidate_id=%s", (candidate_id,)).fetchone():
                        raise JobError("Candidat déjà appliqué ; nouvelle revue de rapprochement refusée.")
                    if current_quality == "REJECTED" or run_id != str(run_spec.processing_run_id):
                        raise JobError("Candidat rejeté ou run de rapprochement incompatible.")
                    if match_payload.get("normalized_sha256") is not None and \
                            canonical_sha256(cand_row[1]) != match_payload["normalized_sha256"]:
                        raise JobError("Le candidat a changé pendant le rapprochement.")

                    requires_review = (
                        requires_human_review
                        or decision in {"REVIEW_REQUIRED", "UPDATE_PROPOSED"}
                        or current_quality == "REVIEW_REQUIRED"
                    )
                    review_status = None
                    review_case_id = None
                    if requires_review:
                        current_quality = "REVIEW_REQUIRED"
                        review_status = "OPEN"
                        r_code = review_reason_code or "MATCH_REVIEW_REQUIRED"
                        r_detail = review_reason_detail or "Décision de rapprochement orientée en revue humaine."
                        connection.execute(
                            "UPDATE staging.event_candidates "
                            "SET quality_status = 'REVIEW_REQUIRED', updated_at = %s "
                            "WHERE candidate_id = %s",
                            (current_time, candidate_id),
                        )
                        rc_row = connection.execute(
                            "INSERT INTO staging.review_cases ("
                            "candidate_id, source_message_id, processing_run_id, "
                            "stage_origin, reason_code, reason_detail, status, created_at, updated_at"
                            ") VALUES (%s, %s, %s, 'MATCH', %s, %s, 'OPEN', %s, %s) "
                            "ON CONFLICT (candidate_id) DO UPDATE "
                            "SET stage_origin = 'MATCH', "
                            "reason_code = EXCLUDED.reason_code, "
                            "reason_detail = EXCLUDED.reason_detail, "
                            "status = 'OPEN', "
                            "case_version = staging.review_cases.case_version + 1, "
                            "updated_at = EXCLUDED.updated_at "
                            "RETURNING review_case_id",
                            (
                                candidate_id, source_message_id, run_id,
                                r_code, r_detail, current_time, current_time,
                            ),
                        ).fetchone()
                        review_case_id = int(rc_row[0])

                    full_payload = {
                        **match_payload,
                        "candidate_id": candidate_id,
                        "decision": decision,
                        "requires_review": requires_review,
                        "review_case_id": review_case_id,
                    }
                    connection.execute(
                        "INSERT INTO audit.match_decisions "
                        "(job_id,candidate_id,processing_run_id,matching_policy_id,decision,proposal_json) "
                        "VALUES (%s,%s,%s,%s,%s,%s::jsonb)",
                        (job_id,candidate_id,run_id,run_spec.matching_policy_id,decision,
                         json.dumps(full_payload, ensure_ascii=False)),
                    )
                    artifact_sha = canonical_sha256(full_payload)
                    apply_fp = apply_input_fingerprint(artifact_sha, run_spec)
                    apply_key = compute_job_key("APPLY", "EVENT_CANDIDATE", candidate_id, run_id, apply_fp)
                    apply_initial_status = "BLOCKED" if requires_review else "PENDING"
                    apply_row = connection.execute(
                        "INSERT INTO pipeline.processing_jobs ("
                        "job_key, stage, entity_type, entity_id, source_message_id, "
                        "candidate_id, processing_run_id, input_fingerprint, "
                        "status, max_attempts, available_at, created_at, updated_at"
                        ") VALUES (%s, 'APPLY', 'EVENT_CANDIDATE', %s, %s, %s, %s, %s, "
                        "%s, %s, %s, %s, %s) "
                        "ON CONFLICT (job_key) DO NOTHING RETURNING job_id",
                        (
                            apply_key, candidate_id, source_message_id, candidate_id,
                            run_id, apply_fp, apply_initial_status, max_attempts,
                            current_time, current_time, current_time,
                        ),
                    ).fetchone()
                    apply_job_id = int(apply_row[0]) if apply_row is not None else None

                    self._record_artifact_and_succeed(
                        connection,
                        job_id=job_id,
                        stage="MATCH",
                        entity_type="EVENT_CANDIDATE",
                        entity_id=candidate_id,
                        source_message_id=source_message_id,
                        candidate_id=candidate_id,
                        processing_run_id=run_id,
                        input_fingerprint=input_fp,
                        artifact_version=artifact_version,
                        artifact_payload=full_payload,
                        quality_status=current_quality,
                        review_status=review_status,
                        current_time=current_time,
                    )
                    return {
                        "job_id": job_id,
                        "status": "SUCCEEDED",
                        "decision": decision,
                        "quality_status": current_quality,
                        "review_status": review_status,
                        "review_case_id": review_case_id,
                        "apply_job_id": apply_job_id,
                        "apply_job_status": apply_initial_status,
                    }
        except psycopg.Error as error:
            raise self._wrap_pg_error(error) from None

    def complete_apply_job(
        self,
        *,
        job_id: int,
        worker_id: str,
        lease_token: str,
        apply_payload: dict,
        artifact_version: str = "apply-artifact-v1",
        now: datetime | None = None,
    ) -> dict:
        if not isinstance(apply_payload, dict):
            raise JobError("apply_payload doit être un objet JSON.")
        current_time = ensure_utc(now)

        import psycopg
        try:
            with self._connect() as connection:
                self._require_tables(connection)
                with connection.transaction():
                    row = self._verify_active_lease(connection, job_id, worker_id, lease_token, current_time)
                    stage, source_message_id, candidate_id, run_id, input_fp = (
                        row[1], int(row[4]), int(row[5]), str(row[6]), str(row[7])
                    )
                    if stage != "APPLY":
                        raise JobError(f"complete_apply_job appelé sur une étape {stage}.")

                    self._record_artifact_and_succeed(
                        connection,
                        job_id=job_id,
                        stage="APPLY",
                        entity_type="EVENT_CANDIDATE",
                        entity_id=candidate_id,
                        source_message_id=source_message_id,
                        candidate_id=candidate_id,
                        processing_run_id=run_id,
                        input_fingerprint=input_fp,
                        artifact_version=artifact_version,
                        artifact_payload=apply_payload,
                        quality_status=None,
                        review_status=None,
                        current_time=current_time,
                    )
                    return {"job_id": job_id, "status": "SUCCEEDED"}
        except psycopg.Error as error:
            raise self._wrap_pg_error(error) from None

    def block_job_for_review(
        self,
        *,
        job_id: int,
        worker_id: str,
        lease_token: str,
        reason_code: str,
        reason_detail: str,
        now: datetime | None = None,
    ) -> dict:
        if not reason_code.strip() or not reason_detail.strip():
            raise JobError("reason_code et reason_detail sont obligatoires pour bloquer un job en revue.")
        current_time = ensure_utc(now)

        import psycopg
        try:
            with self._connect() as connection:
                self._require_tables(connection)
                with connection.transaction():
                    row = self._verify_active_lease(connection, job_id, worker_id, lease_token, current_time)
                    stage, source_message_id, candidate_id, run_id = (
                        row[1], int(row[4]), row[5], str(row[6])
                    )
                    if candidate_id is None or stage not in {"VALIDATE", "MATCH", "APPLY"}:
                        raise JobError("Seules les étapes portant sur un candidat peuvent ouvrir un dossier de revue.")

                    connection.execute(
                        "UPDATE staging.event_candidates "
                        "SET quality_status = 'REVIEW_REQUIRED', updated_at = %s "
                        "WHERE candidate_id = %s",
                        (current_time, int(candidate_id)),
                    )
                    rc_row = connection.execute(
                        "INSERT INTO staging.review_cases ("
                        "candidate_id, source_message_id, processing_run_id, "
                        "stage_origin, reason_code, reason_detail, status, created_at, updated_at"
                        ") VALUES (%s, %s, %s, %s, %s, %s, 'OPEN', %s, %s) "
                        "ON CONFLICT (candidate_id) DO UPDATE "
                        "SET stage_origin = EXCLUDED.stage_origin, "
                        "reason_code = EXCLUDED.reason_code, "
                        "reason_detail = EXCLUDED.reason_detail, "
                        "status = 'OPEN', "
                        "case_version = staging.review_cases.case_version + 1, "
                        "updated_at = EXCLUDED.updated_at "
                        "RETURNING review_case_id",
                        (
                            int(candidate_id), source_message_id, run_id,
                            stage, reason_code.strip(), reason_detail.strip(),
                            current_time, current_time,
                        ),
                    ).fetchone()
                    connection.execute(
                        "UPDATE pipeline.processing_jobs "
                        "SET status = 'BLOCKED', worker_id = NULL, lease_token = NULL, "
                        "lease_expires_at = NULL, updated_at = %s "
                        "WHERE job_id = %s",
                        (current_time, job_id),
                    )
                    return {
                        "job_id": job_id,
                        "status": "BLOCKED",
                        "quality_status": "REVIEW_REQUIRED",
                        "review_status": "OPEN",
                        "review_case_id": int(rc_row[0]),
                    }
        except psycopg.Error as error:
            raise self._wrap_pg_error(error) from None

    def fail_job(
        self,
        *,
        job_id: int,
        worker_id: str,
        lease_token: str,
        error_code: str,
        error_detail: str,
        retryable: bool = True,
        retry_delay_seconds: float = 10.0,
        now: datetime | None = None,
    ) -> dict:
        cleaned_code = error_code.strip() if isinstance(error_code, str) else ""
        cleaned_detail = error_detail.strip() if isinstance(error_detail, str) else ""
        if not cleaned_code or not cleaned_detail:
            raise JobError("error_code et error_detail sont obligatoires.")
        if retry_delay_seconds < 0:
            raise JobError("retry_delay_seconds doit être positif ou nul.")
        current_time = ensure_utc(now)

        import psycopg
        try:
            with self._connect() as connection:
                self._require_tables(connection)
                with connection.transaction():
                    row = self._verify_active_lease(connection, job_id, worker_id, lease_token, current_time)
                    stage, run_id, attempts, max_attempts = (
                        str(row[1]), str(row[6]), int(row[9]), int(row[10])
                    )
                    can_retry = bool(retryable) and attempts < max_attempts
                    next_status = "RETRY_WAIT" if can_retry else "FAILED"
                    next_available = (
                        current_time + timedelta(seconds=retry_delay_seconds)
                        if can_retry
                        else current_time
                    )

                    connection.execute(
                        "INSERT INTO audit.pipeline_errors ("
                        "job_id, processing_run_id, stage, attempt_no, worker_id, "
                        "error_code, error_detail, is_retryable, recorded_at"
                        ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        (
                            job_id, run_id, stage, attempts, worker_id,
                            cleaned_code, cleaned_detail[:500], bool(retryable), current_time,
                        ),
                    )
                    connection.execute(
                        "UPDATE pipeline.processing_jobs "
                        "SET status = %s, available_at = %s, worker_id = NULL, "
                        "lease_token = NULL, lease_expires_at = NULL, "
                        "last_error_code = %s, last_error = %s, updated_at = %s "
                        "WHERE job_id = %s",
                        (
                            next_status, next_available,
                            cleaned_code, cleaned_detail[:500],
                            current_time, job_id,
                        ),
                    )
                    return {
                        "job_id": job_id,
                        "status": next_status,
                        "attempts": attempts,
                        "max_attempts": max_attempts,
                        "available_at": next_available.isoformat(),
                    }
        except psycopg.Error as error:
            raise self._wrap_pg_error(error) from None

    def queue_status(self, *, now: datetime | None = None) -> dict:
        current_time = ensure_utc(now)
        import psycopg
        try:
            with self._connect() as connection:
                self._require_tables(connection)
                with connection.transaction():
                    connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                    job_rows = connection.execute(
                        "SELECT stage, status, count(*) FROM pipeline.processing_jobs "
                        "GROUP BY stage, status ORDER BY stage, status"
                    ).fetchall()
                    stale_leases = connection.execute(
                        "SELECT count(*) FROM pipeline.processing_jobs "
                        "WHERE status = 'CLAIMED' AND lease_expires_at <= %s",
                        (current_time,),
                    ).fetchone()[0]
                    run_count = connection.execute(
                        "SELECT count(*) FROM audit.processing_runs"
                    ).fetchone()[0]
                    candidate_rows = connection.execute(
                        "SELECT quality_status, count(*) FROM staging.event_candidates "
                        "GROUP BY quality_status ORDER BY quality_status"
                    ).fetchall()
                    review_rows = connection.execute(
                        "SELECT status, count(*) FROM staging.review_cases "
                        "GROUP BY status ORDER BY status"
                    ).fetchall()
                    error_count = connection.execute(
                        "SELECT count(*) FROM audit.pipeline_errors"
                    ).fetchone()[0]

                    by_stage: dict[str, dict[str, int]] = {stage: {} for stage in STAGES}
                    for stage, status, count in job_rows:
                        by_stage[str(stage)][str(status)] = int(count)
                    return {
                        "status": "OK",
                        "processing_runs": int(run_count),
                        "jobs_by_stage": by_stage,
                        "stale_lease_count": int(stale_leases),
                        "candidates_by_quality": {str(k): int(v) for k, v in candidate_rows},
                        "review_cases_by_status": {str(k): int(v) for k, v in review_rows},
                        "pipeline_error_count": int(error_count),
                    }
        except psycopg.Error as error:
            raise self._wrap_pg_error(error) from None

    @staticmethod
    def _record_artifact_and_succeed(
        connection,
        *,
        job_id: int,
        stage: str,
        entity_type: str,
        entity_id: int,
        source_message_id: int,
        candidate_id: int | None,
        processing_run_id: str,
        input_fingerprint: str,
        artifact_version: str,
        artifact_payload: dict,
        quality_status: str | None,
        review_status: str | None,
        current_time: datetime,
    ) -> None:
        artifact_sha = canonical_sha256(artifact_payload)
        connection.execute(
            "INSERT INTO pipeline.stage_artifacts ("
            "job_id, stage, entity_type, entity_id, source_message_id, candidate_id, "
            "processing_run_id, input_fingerprint, artifact_version, artifact_sha256, "
            "artifact_payload, quality_status, review_status, created_at"
            ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s)",
            (
                job_id, stage, entity_type, entity_id, source_message_id, candidate_id,
                processing_run_id, input_fingerprint, artifact_version, artifact_sha,
                json.dumps(artifact_payload, ensure_ascii=False),
                quality_status, review_status, current_time,
            ),
        )
        connection.execute(
            "UPDATE pipeline.processing_jobs "
            "SET status = 'SUCCEEDED', worker_id = NULL, lease_token = NULL, "
            "lease_expires_at = NULL, updated_at = %s, completed_at = %s "
            "WHERE job_id = %s",
            (current_time, current_time, job_id),
        )

    @staticmethod
    def _wrap_pg_error(error) -> JobError:
        code = error.sqlstate if getattr(error, "sqlstate", None) and re.fullmatch(r"[A-Z0-9]{5}", error.sqlstate) else "inconnu"
        return JobError(f"Échec PostgreSQL dans la file de jobs (SQLSTATE {code}).")
