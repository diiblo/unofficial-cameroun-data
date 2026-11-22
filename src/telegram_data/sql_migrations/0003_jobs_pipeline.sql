-- File durable de jobs, exécutions versionnées, candidats, dossiers de revue et erreurs (Gate 4).
-- Pas de BEGIN/COMMIT : le moteur de migrations possède la transaction et le verrou du lot.

CREATE TABLE audit.processing_runs (
    processing_run_id uuid PRIMARY KEY,
    run_fingerprint char(64) NOT NULL UNIQUE CHECK (run_fingerprint ~ '^[a-f0-9]{64}$'),
    application_version text NOT NULL CHECK (btrim(application_version) <> ''),
    extraction_model text NOT NULL CHECK (btrim(extraction_model) <> ''),
    embedding_model text NOT NULL CHECK (btrim(embedding_model) <> ''),
    prompt_version text NOT NULL CHECK (btrim(prompt_version) <> ''),
    schema_version text NOT NULL CHECK (btrim(schema_version) <> ''),
    taxonomy_version text NOT NULL CHECK (btrim(taxonomy_version) <> ''),
    geo_ref_version text NOT NULL CHECK (btrim(geo_ref_version) <> ''),
    matching_policy_id text NOT NULL CHECK (btrim(matching_policy_id) <> ''),
    status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'COMPLETED', 'ABORTED')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE pipeline.processing_jobs (
    job_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_key char(64) NOT NULL UNIQUE CHECK (job_key ~ '^[a-f0-9]{64}$'),
    stage text NOT NULL CHECK (stage IN ('EXTRACT', 'VALIDATE', 'EMBED', 'MATCH', 'APPLY')),
    entity_type text NOT NULL CHECK (entity_type IN ('SOURCE_MESSAGE', 'EVENT_CANDIDATE')),
    entity_id bigint NOT NULL CHECK (entity_id > 0),
    source_message_id bigint NOT NULL REFERENCES raw.source_messages(source_message_id),
    candidate_id bigint NULL CHECK (candidate_id IS NULL OR candidate_id > 0),
    processing_run_id uuid NOT NULL REFERENCES audit.processing_runs(processing_run_id),
    input_fingerprint char(64) NOT NULL CHECK (input_fingerprint ~ '^[a-f0-9]{64}$'),
    status text NOT NULL DEFAULT 'PENDING' CHECK (
        status IN ('PENDING', 'CLAIMED', 'RETRY_WAIT', 'SUCCEEDED', 'BLOCKED', 'FAILED')
    ),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    max_attempts integer NOT NULL DEFAULT 3 CHECK (max_attempts >= 1),
    available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    worker_id text NULL CHECK (worker_id IS NULL OR btrim(worker_id) <> ''),
    lease_token uuid NULL,
    lease_expires_at timestamptz NULL,
    last_error_code text NULL CHECK (last_error_code IS NULL OR btrim(last_error_code) <> ''),
    last_error text NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    completed_at timestamptz NULL,
    UNIQUE (stage, entity_type, entity_id, processing_run_id, input_fingerprint),
    CHECK (
        (stage = 'EXTRACT' AND entity_type = 'SOURCE_MESSAGE'
         AND candidate_id IS NULL AND entity_id = source_message_id)
        OR
        (stage IN ('VALIDATE', 'EMBED', 'MATCH', 'APPLY') AND entity_type = 'EVENT_CANDIDATE'
         AND candidate_id IS NOT NULL AND entity_id = candidate_id)
    ),
    CHECK (
        (status = 'CLAIMED' AND lease_token IS NOT NULL AND lease_expires_at IS NOT NULL AND worker_id IS NOT NULL)
        OR
        (status <> 'CLAIMED' AND lease_token IS NULL AND lease_expires_at IS NULL AND worker_id IS NULL)
    ),
    CHECK ((status = 'SUCCEEDED') = (completed_at IS NOT NULL))
);

CREATE INDEX pipeline_processing_jobs_claim_idx
    ON pipeline.processing_jobs (stage, status, available_at, lease_expires_at, job_id);

CREATE TABLE pipeline.stage_artifacts (
    artifact_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id bigint NOT NULL UNIQUE REFERENCES pipeline.processing_jobs(job_id) ON DELETE CASCADE,
    stage text NOT NULL CHECK (stage IN ('EXTRACT', 'VALIDATE', 'EMBED', 'MATCH', 'APPLY')),
    entity_type text NOT NULL CHECK (entity_type IN ('SOURCE_MESSAGE', 'EVENT_CANDIDATE')),
    entity_id bigint NOT NULL CHECK (entity_id > 0),
    source_message_id bigint NOT NULL REFERENCES raw.source_messages(source_message_id),
    candidate_id bigint NULL CHECK (candidate_id IS NULL OR candidate_id > 0),
    processing_run_id uuid NOT NULL REFERENCES audit.processing_runs(processing_run_id),
    input_fingerprint char(64) NOT NULL CHECK (input_fingerprint ~ '^[a-f0-9]{64}$'),
    artifact_version text NOT NULL CHECK (btrim(artifact_version) <> ''),
    artifact_sha256 char(64) NOT NULL CHECK (artifact_sha256 ~ '^[a-f0-9]{64}$'),
    artifact_payload jsonb NOT NULL CHECK (jsonb_typeof(artifact_payload) = 'object'),
    quality_status text NULL CHECK (
        quality_status IS NULL OR quality_status IN ('AUTO_VALIDATED', 'REVIEW_REQUIRED', 'HUMAN_VALIDATED', 'REJECTED')
    ),
    review_status text NULL CHECK (
        review_status IS NULL OR review_status IN ('OPEN', 'RESOLVED', 'CANCELLED')
    ),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (stage, entity_type, entity_id, processing_run_id, input_fingerprint)
);

CREATE TABLE staging.extraction_runs (
    extraction_run_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id bigint NOT NULL UNIQUE REFERENCES pipeline.processing_jobs(job_id) ON DELETE CASCADE,
    source_message_id bigint NOT NULL REFERENCES raw.source_messages(source_message_id),
    processing_run_id uuid NOT NULL REFERENCES audit.processing_runs(processing_run_id),
    input_fingerprint char(64) NOT NULL CHECK (input_fingerprint ~ '^[a-f0-9]{64}$'),
    model_id text NOT NULL CHECK (btrim(model_id) <> ''),
    model_digest text NULL,
    prompt_version text NOT NULL CHECK (btrim(prompt_version) <> ''),
    schema_version text NOT NULL CHECK (btrim(schema_version) <> ''),
    attempt_no integer NOT NULL CHECK (attempt_no >= 1),
    candidate_count integer NOT NULL CHECK (candidate_count >= 0),
    raw_output jsonb NOT NULL CHECK (jsonb_typeof(raw_output) = 'object'),
    latency_ms integer NULL CHECK (latency_ms IS NULL OR latency_ms >= 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (source_message_id, processing_run_id, input_fingerprint)
);

CREATE TABLE staging.event_candidates (
    candidate_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    extraction_run_id bigint NOT NULL REFERENCES staging.extraction_runs(extraction_run_id) ON DELETE CASCADE,
    source_message_id bigint NOT NULL REFERENCES raw.source_messages(source_message_id),
    processing_run_id uuid NOT NULL REFERENCES audit.processing_runs(processing_run_id),
    ordinal integer NOT NULL CHECK (ordinal >= 1),
    extraction_json jsonb NOT NULL CHECK (jsonb_typeof(extraction_json) = 'object'),
    extraction_sha256 char(64) NOT NULL CHECK (extraction_sha256 ~ '^[a-f0-9]{64}$'),
    normalized_json jsonb NULL CHECK (normalized_json IS NULL OR jsonb_typeof(normalized_json) = 'object'),
    quality_status text NOT NULL DEFAULT 'REVIEW_REQUIRED' CHECK (
        quality_status IN ('AUTO_VALIDATED', 'REVIEW_REQUIRED', 'HUMAN_VALIDATED', 'REJECTED')
    ),
    quality_score numeric(5,4) NULL CHECK (quality_score IS NULL OR (quality_score >= 0 AND quality_score <= 1)),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (extraction_run_id, ordinal)
);

ALTER TABLE pipeline.processing_jobs
    ADD CONSTRAINT pipeline_processing_jobs_candidate_fk
    FOREIGN KEY (candidate_id) REFERENCES staging.event_candidates(candidate_id);

ALTER TABLE pipeline.stage_artifacts
    ADD CONSTRAINT pipeline_stage_artifacts_candidate_fk
    FOREIGN KEY (candidate_id) REFERENCES staging.event_candidates(candidate_id);

CREATE TABLE staging.review_cases (
    review_case_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    candidate_id bigint NOT NULL UNIQUE REFERENCES staging.event_candidates(candidate_id),
    source_message_id bigint NOT NULL REFERENCES raw.source_messages(source_message_id),
    processing_run_id uuid NOT NULL REFERENCES audit.processing_runs(processing_run_id),
    stage_origin text NOT NULL CHECK (stage_origin IN ('VALIDATE', 'MATCH', 'APPLY')),
    reason_code text NOT NULL CHECK (btrim(reason_code) <> ''),
    reason_detail text NOT NULL CHECK (btrim(reason_detail) <> ''),
    status text NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'RESOLVED', 'CANCELLED')),
    case_version integer NOT NULL DEFAULT 1 CHECK (case_version >= 1),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE audit.pipeline_errors (
    error_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id bigint NOT NULL REFERENCES pipeline.processing_jobs(job_id) ON DELETE CASCADE,
    processing_run_id uuid NOT NULL REFERENCES audit.processing_runs(processing_run_id),
    stage text NOT NULL CHECK (stage IN ('EXTRACT', 'VALIDATE', 'EMBED', 'MATCH', 'APPLY')),
    attempt_no integer NOT NULL CHECK (attempt_no >= 1),
    worker_id text NOT NULL CHECK (btrim(worker_id) <> ''),
    error_code text NOT NULL CHECK (btrim(error_code) <> ''),
    error_detail text NOT NULL CHECK (btrim(error_detail) <> ''),
    is_retryable boolean NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
