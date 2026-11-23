-- Propositions séparées des décisions humaines et des révisions acceptées.
CREATE TABLE audit.match_decisions (
    match_decision_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id bigint NOT NULL UNIQUE REFERENCES pipeline.processing_jobs(job_id),
    candidate_id bigint NOT NULL REFERENCES staging.event_candidates(candidate_id),
    processing_run_id uuid NOT NULL REFERENCES audit.processing_runs(processing_run_id),
    matching_policy_id text NOT NULL,
    decision text NOT NULL CHECK (decision IN ('NEW_EVENT','SAME_EVENT','UPDATE_PROPOSED','REVIEW_REQUIRED')),
    proposal_json jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE audit.review_actions (
    action_id uuid PRIMARY KEY,
    review_case_id bigint NOT NULL REFERENCES staging.review_cases(review_case_id),
    case_version integer NOT NULL CHECK (case_version > 0),
    candidate_id bigint NOT NULL REFERENCES staging.event_candidates(candidate_id),
    action text NOT NULL CHECK (action IN ('CREATE_EVENT','LINK_EXISTING','ACCEPT_UPDATE','REJECT_CANDIDATE','DEFER')),
    operator_id text NOT NULL CHECK (btrim(operator_id) <> ''),
    reason text NOT NULL CHECK (btrim(reason) <> ''),
    event_id bigint NULL REFERENCES core.events(event_id),
    expected_event_revision integer NULL,
    processing_run_id uuid NOT NULL REFERENCES audit.processing_runs(processing_run_id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (review_case_id, case_version)
);

CREATE TABLE core.event_mentions (
    mention_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id bigint NOT NULL REFERENCES core.events(event_id),
    candidate_id bigint NOT NULL UNIQUE REFERENCES staging.event_candidates(candidate_id),
    source_message_id bigint NOT NULL REFERENCES raw.source_messages(source_message_id),
    processing_run_id uuid NOT NULL REFERENCES audit.processing_runs(processing_run_id),
    action_id uuid NOT NULL REFERENCES audit.review_actions(action_id) DEFERRABLE INITIALLY DEFERRED,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE core.event_observations (
    observation_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    mention_id bigint NOT NULL REFERENCES core.event_mentions(mention_id),
    field text NOT NULL,
    value_json jsonb NOT NULL,
    evidence jsonb NOT NULL CHECK (jsonb_typeof(evidence) = 'array'),
    UNIQUE (mention_id, field)
);

CREATE TABLE core.event_revisions (
    revision_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id bigint NOT NULL REFERENCES core.events(event_id),
    revision_no integer NOT NULL CHECK (revision_no > 0),
    before_json jsonb NULL,
    after_json jsonb NOT NULL CHECK (jsonb_typeof(after_json) = 'object'),
    action_id uuid NOT NULL REFERENCES audit.review_actions(action_id) DEFERRABLE INITIALLY DEFERRED,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (event_id, revision_no),
    UNIQUE (event_id, revision_id)
);

ALTER TABLE core.events ADD CONSTRAINT core_event_current_revision_fk
    FOREIGN KEY (event_id, current_revision_id) REFERENCES core.event_revisions(event_id, revision_id)
    DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE core.event_impacts (
    event_id bigint PRIMARY KEY REFERENCES core.events(event_id),
    revision_id bigint NOT NULL,
    death_count integer NULL CHECK (death_count >= 0),
    injured_count integer NULL CHECK (injured_count >= 0),
    missing_count integer NULL CHECK (missing_count >= 0),
    displaced_count integer NULL CHECK (displaced_count >= 0),
    arrested_count integer NULL CHECK (arrested_count >= 0),
    kidnapped_count integer NULL CHECK (kidnapped_count >= 0),
    rescued_count integer NULL CHECK (rescued_count >= 0),
    FOREIGN KEY (event_id, revision_id) REFERENCES core.event_revisions(event_id, revision_id)
);

CREATE OR REPLACE FUNCTION audit.reject_history_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Historique immuable : ajouter une décision ou une révision.' USING ERRCODE='55000';
END;
$$;
CREATE TRIGGER review_actions_immutable BEFORE UPDATE OR DELETE ON audit.review_actions
    FOR EACH ROW EXECUTE FUNCTION audit.reject_history_change();
CREATE TRIGGER match_decisions_immutable BEFORE UPDATE OR DELETE ON audit.match_decisions
    FOR EACH ROW EXECUTE FUNCTION audit.reject_history_change();
CREATE TRIGGER event_mentions_immutable BEFORE UPDATE OR DELETE ON core.event_mentions
    FOR EACH ROW EXECUTE FUNCTION audit.reject_history_change();
CREATE TRIGGER event_observations_immutable BEFORE UPDATE OR DELETE ON core.event_observations
    FOR EACH ROW EXECUTE FUNCTION audit.reject_history_change();
CREATE TRIGGER event_revisions_immutable BEFORE UPDATE OR DELETE ON core.event_revisions
    FOR EACH ROW EXECUTE FUNCTION audit.reject_history_change();
