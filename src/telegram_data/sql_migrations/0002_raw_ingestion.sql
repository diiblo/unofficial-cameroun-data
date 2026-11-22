-- Tables d’ingestion RAW, journal d’import et anomalies de format (Gate 3).
-- Pas de BEGIN/COMMIT : le moteur possède la transaction et le verrou du lot.

CREATE TABLE raw.ingestion_log (
    ingestion_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_name text NOT NULL CHECK (btrim(source_name) <> ''),
    source_file_name text NOT NULL CHECK (btrim(source_file_name) <> ''),
    source_file_sha256 char(64) NOT NULL CHECK (source_file_sha256 ~ '^[a-f0-9]{64}$'),
    channel_id text NULL CHECK (channel_id IS NULL OR btrim(channel_id) <> ''),
    channel_name text NULL,
    channel_type text NULL,
    root_metadata jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(root_metadata) = 'object'),
    status text NOT NULL CHECK (status IN ('RUNNING', 'COMPLETED', 'COMPLETED_WITH_ANOMALIES', 'FAILED')),
    total_records integer NOT NULL DEFAULT 0 CHECK (total_records >= 0),
    inserted_versions integer NOT NULL DEFAULT 0 CHECK (inserted_versions >= 0),
    reused_versions integer NOT NULL DEFAULT 0 CHECK (reused_versions >= 0),
    anomaly_count integer NOT NULL DEFAULT 0 CHECK (anomaly_count >= 0),
    last_message_id bigint NULL CHECK (last_message_id IS NULL OR last_message_id > 0),
    error_summary text NULL,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz NULL,
    CHECK (total_records = inserted_versions + reused_versions + anomaly_count)
);

CREATE TABLE raw.ingestion_anomalies (
    anomaly_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ingestion_id bigint NOT NULL REFERENCES raw.ingestion_log(ingestion_id) ON DELETE CASCADE,
    record_index integer NOT NULL CHECK (record_index >= 0),
    message_id bigint NULL,
    anomaly_code text NOT NULL CHECK (btrim(anomaly_code) <> ''),
    detail text NOT NULL CHECK (btrim(detail) <> ''),
    raw_payload jsonb NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (ingestion_id, record_index)
);

CREATE TABLE raw.source_messages (
    source_message_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_name text NOT NULL CHECK (btrim(source_name) <> ''),
    channel_id text NOT NULL CHECK (btrim(channel_id) <> ''),
    message_id bigint NOT NULL CHECK (message_id > 0),
    source_version integer NOT NULL CHECK (source_version >= 1),
    source_revision_hash char(64) NOT NULL CHECK (source_revision_hash ~ '^[a-f0-9]{64}$'),
    payload_sha256 char(64) NOT NULL CHECK (payload_sha256 ~ '^[a-f0-9]{64}$'),
    message_type text NOT NULL CHECK (message_type IN ('message', 'service')),
    service_action text NULL CHECK (service_action IS NULL OR btrim(service_action) <> ''),
    published_at timestamptz NOT NULL,
    published_date_raw text NOT NULL CHECK (btrim(published_date_raw) <> ''),
    edited_at timestamptz NULL,
    edited_date_raw text NULL,
    text_format text NOT NULL CHECK (text_format IN ('string', 'list')),
    has_media boolean NOT NULL DEFAULT false,
    raw_payload jsonb NOT NULL CHECK (jsonb_typeof(raw_payload) = 'object'),
    latest_payload jsonb NOT NULL CHECK (jsonb_typeof(latest_payload) = 'object'),
    raw_text text NOT NULL,
    clean_text text NOT NULL,
    clean_text_hash char(64) NOT NULL CHECK (clean_text_hash ~ '^[a-f0-9]{64}$'),
    first_ingestion_id bigint NOT NULL REFERENCES raw.ingestion_log(ingestion_id),
    last_seen_ingestion_id bigint NOT NULL REFERENCES raw.ingestion_log(ingestion_id),
    ingested_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_seen_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (source_name, channel_id, message_id, source_version),
    UNIQUE (source_name, channel_id, message_id, source_revision_hash),
    CHECK ((message_type = 'service') = (service_action IS NOT NULL))
);

CREATE INDEX raw_source_messages_lookup_idx
    ON raw.source_messages (source_name, channel_id, message_id, source_version DESC);

CREATE OR REPLACE FUNCTION raw.protect_immutable_source_messages()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Les versions sources RAW sont immuables et ne peuvent pas être supprimées.'
            USING ERRCODE = '55000';
    END IF;
    IF NEW.source_message_id IS DISTINCT FROM OLD.source_message_id
       OR NEW.source_name IS DISTINCT FROM OLD.source_name
       OR NEW.channel_id IS DISTINCT FROM OLD.channel_id
       OR NEW.message_id IS DISTINCT FROM OLD.message_id
       OR NEW.source_version IS DISTINCT FROM OLD.source_version
       OR NEW.source_revision_hash IS DISTINCT FROM OLD.source_revision_hash
       OR NEW.payload_sha256 IS DISTINCT FROM OLD.payload_sha256
       OR NEW.message_type IS DISTINCT FROM OLD.message_type
       OR NEW.service_action IS DISTINCT FROM OLD.service_action
       OR NEW.published_at IS DISTINCT FROM OLD.published_at
       OR NEW.published_date_raw IS DISTINCT FROM OLD.published_date_raw
       OR NEW.edited_at IS DISTINCT FROM OLD.edited_at
       OR NEW.edited_date_raw IS DISTINCT FROM OLD.edited_date_raw
       OR NEW.text_format IS DISTINCT FROM OLD.text_format
       OR NEW.has_media IS DISTINCT FROM OLD.has_media
       OR NEW.raw_payload IS DISTINCT FROM OLD.raw_payload
       OR NEW.raw_text IS DISTINCT FROM OLD.raw_text
       OR NEW.clean_text IS DISTINCT FROM OLD.clean_text
       OR NEW.clean_text_hash IS DISTINCT FROM OLD.clean_text_hash
       OR NEW.first_ingestion_id IS DISTINCT FROM OLD.first_ingestion_id
       OR NEW.ingested_at IS DISTINCT FROM OLD.ingested_at THEN
        RAISE EXCEPTION 'Les colonnes d’identité, de texte et de payload initial RAW sont immuables.'
            USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER raw_source_messages_immutable_trg
    BEFORE UPDATE OR DELETE ON raw.source_messages
    FOR EACH ROW
    EXECUTE FUNCTION raw.protect_immutable_source_messages();
