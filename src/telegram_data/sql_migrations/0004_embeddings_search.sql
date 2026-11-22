-- Référentiel des espaces vectoriels, vecteurs versionnés de candidats et représentations d’événements canoniques (Gate 7).
-- Pas de BEGIN/COMMIT : le moteur de migrations possède la transaction et le verrou du lot.

CREATE TABLE staging.embedding_specs (
    embedding_spec_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    spec_hash char(64) NOT NULL UNIQUE CHECK (spec_hash ~ '^[a-f0-9]{64}$'),
    model_id text NOT NULL CHECK (btrim(model_id) <> ''),
    model_digest text NOT NULL CHECK (btrim(model_digest) <> ''),
    dimensions integer NOT NULL CHECK (dimensions > 0 AND dimensions <= 16000),
    metric text NOT NULL DEFAULT 'cosine' CHECK (metric IN ('cosine')),
    normalization text NOT NULL DEFAULT 'l2_unit' CHECK (normalization IN ('l2_unit')),
    signature_version text NOT NULL CHECK (btrim(signature_version) <> ''),
    truncation_policy text NOT NULL DEFAULT 'truncate_false' CHECK (truncation_policy IN ('truncate_false')),
    api_endpoint text NOT NULL DEFAULT '/api/embed' CHECK (btrim(api_endpoint) <> ''),
    provider_version text NOT NULL CHECK (btrim(provider_version) <> ''),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE staging.event_candidate_embeddings (
    candidate_embedding_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    candidate_id bigint NOT NULL REFERENCES staging.event_candidates(candidate_id) ON DELETE CASCADE,
    processing_run_id uuid NOT NULL REFERENCES audit.processing_runs(processing_run_id),
    embedding_spec_id bigint NOT NULL REFERENCES staging.embedding_specs(embedding_spec_id),
    signature_version text NOT NULL CHECK (btrim(signature_version) <> ''),
    signature_hash char(64) NOT NULL CHECK (signature_hash ~ '^[a-f0-9]{64}$'),
    signature_text text NOT NULL CHECK (btrim(signature_text) <> ''),
    dimensions integer NOT NULL CHECK (dimensions > 0 AND dimensions <= 16000),
    embedding vector NOT NULL,
    latency_ms integer NULL CHECK (latency_ms IS NULL OR latency_ms >= 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (candidate_id, embedding_spec_id, signature_hash),
    CHECK (vector_dims(embedding) = dimensions)
);

CREATE INDEX staging_event_candidate_embeddings_spec_idx
    ON staging.event_candidate_embeddings (embedding_spec_id, candidate_id);

CREATE TABLE core.locations (
    location_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    location_key char(64) NOT NULL UNIQUE CHECK (location_key ~ '^[a-f0-9]{64}$'),
    country text NULL,
    region text NULL,
    department text NULL,
    city text NULL,
    district text NULL,
    neighborhood text NULL,
    locality text NULL,
    location_precision text NOT NULL CHECK (
        location_precision IN (
            'NEIGHBORHOOD', 'CITY', 'REGION', 'COUNTRY',
            'UNRESOLVED_LOCALITY', 'AMBIGUOUS', 'UNKNOWN'
        )
    ),
    geo_ref_version text NOT NULL CHECK (btrim(geo_ref_version) <> ''),
    latitude double precision NULL,
    longitude double precision NULL,
    geom geometry(Point, 4326) NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((latitude IS NULL) = (longitude IS NULL)),
    CHECK ((geom IS NULL) = (latitude IS NULL))
);

CREATE TABLE core.events (
    event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    canonical_event_uid uuid NOT NULL UNIQUE,
    event_type text NOT NULL CHECK (btrim(event_type) <> ''),
    event_subtype text NULL,
    event_date date NULL,
    event_time time NULL,
    temporal_precision text NOT NULL CHECK (temporal_precision IN ('EXACT', 'DAY', 'APPROX', 'UNKNOWN')),
    location_id bigint NULL REFERENCES core.locations(location_id),
    country text NULL,
    region text NULL,
    city text NULL,
    neighborhood text NULL,
    locality text NULL,
    location_precision text NOT NULL CHECK (
        location_precision IN (
            'NEIGHBORHOOD', 'CITY', 'REGION', 'COUNTRY',
            'UNRESOLVED_LOCALITY', 'AMBIGUOUS', 'UNKNOWN'
        )
    ),
    factual_summary text NOT NULL CHECK (btrim(factual_summary) <> ''),
    context_tags jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(context_tags) = 'array'),
    weapon_raw text NULL,
    status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'MERGED', 'SPLIT_ARCHIVED')),
    current_revision_id bigint NULL CHECK (current_revision_id IS NULL OR current_revision_id > 0),
    current_revision_no integer NOT NULL DEFAULT 1 CHECK (current_revision_no >= 1),
    created_by_run_id uuid NOT NULL REFERENCES audit.processing_runs(processing_run_id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX core_events_search_filter_idx
    ON core.events (status, event_type, event_date, region, city);

CREATE TABLE core.event_embeddings (
    event_embedding_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id bigint NOT NULL REFERENCES core.events(event_id) ON DELETE CASCADE,
    revision_no integer NOT NULL CHECK (revision_no >= 1),
    embedding_spec_id bigint NOT NULL REFERENCES staging.embedding_specs(embedding_spec_id),
    signature_version text NOT NULL CHECK (btrim(signature_version) <> ''),
    signature_hash char(64) NOT NULL CHECK (signature_hash ~ '^[a-f0-9]{64}$'),
    signature_text text NOT NULL CHECK (btrim(signature_text) <> ''),
    dimensions integer NOT NULL CHECK (dimensions > 0 AND dimensions <= 16000),
    embedding vector NOT NULL,
    is_current boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (event_id, revision_no, embedding_spec_id, signature_hash),
    CHECK (vector_dims(embedding) = dimensions)
);

CREATE INDEX core_event_embeddings_current_spec_idx
    ON core.event_embeddings (embedding_spec_id, is_current, event_id);
