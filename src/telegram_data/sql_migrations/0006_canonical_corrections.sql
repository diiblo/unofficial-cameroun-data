-- Corrections humaines : conserver les mentions initiales et versionner leur affectation.
CREATE TABLE audit.canonical_corrections (
    correction_id uuid PRIMARY KEY,
    operation text NOT NULL CHECK (operation IN ('CORRECT_EVENT','MERGE_EVENTS','SPLIT_EVENT','REASSIGN_MENTIONS')),
    operator_id text NOT NULL CHECK (btrim(operator_id) <> ''),
    reason text NOT NULL CHECK (btrim(reason) <> ''),
    plan_json jsonb NOT NULL CHECK (jsonb_typeof(plan_json) = 'object'),
    result_json jsonb NOT NULL CHECK (jsonb_typeof(result_json) = 'object'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER canonical_corrections_immutable BEFORE UPDATE OR DELETE ON audit.canonical_corrections
    FOR EACH ROW EXECUTE FUNCTION audit.reject_history_change();

ALTER TABLE core.event_revisions ALTER COLUMN action_id DROP NOT NULL;
ALTER TABLE core.event_revisions ADD COLUMN correction_id uuid NULL
    REFERENCES audit.canonical_corrections(correction_id) DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE core.event_revisions ADD CONSTRAINT event_revision_one_author
    CHECK ((action_id IS NOT NULL) <> (correction_id IS NOT NULL));

CREATE TABLE core.event_mention_assignments (
    mention_id bigint PRIMARY KEY REFERENCES core.event_mentions(mention_id),
    event_id bigint NOT NULL REFERENCES core.events(event_id),
    correction_id uuid NULL REFERENCES audit.canonical_corrections(correction_id) DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX event_mention_assignments_event_idx ON core.event_mention_assignments(event_id);
INSERT INTO core.event_mention_assignments (mention_id,event_id)
    SELECT mention_id,event_id FROM core.event_mentions;

CREATE FUNCTION core.initialize_mention_assignment() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO core.event_mention_assignments (mention_id,event_id) VALUES (NEW.mention_id,NEW.event_id);
    RETURN NEW;
END;
$$;
CREATE TRIGGER event_mention_assignment_initial AFTER INSERT ON core.event_mentions
    FOR EACH ROW EXECUTE FUNCTION core.initialize_mention_assignment();

CREATE TABLE audit.mention_reassignments (
    reassignment_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    mention_id bigint NOT NULL REFERENCES core.event_mentions(mention_id),
    from_event_id bigint NOT NULL REFERENCES core.events(event_id),
    to_event_id bigint NOT NULL REFERENCES core.events(event_id),
    correction_id uuid NOT NULL REFERENCES audit.canonical_corrections(correction_id) DEFERRABLE INITIALLY DEFERRED,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (correction_id,mention_id),
    CHECK (from_event_id <> to_event_id)
);
CREATE TRIGGER mention_reassignments_immutable BEFORE UPDATE OR DELETE ON audit.mention_reassignments
    FOR EACH ROW EXECUTE FUNCTION audit.reject_history_change();

CREATE TABLE audit.correction_events (
    correction_id uuid NOT NULL REFERENCES audit.canonical_corrections(correction_id) DEFERRABLE INITIALLY DEFERRED,
    event_id bigint NOT NULL REFERENCES core.events(event_id),
    PRIMARY KEY (correction_id,event_id)
);
CREATE TRIGGER correction_events_immutable BEFORE UPDATE OR DELETE ON audit.correction_events
    FOR EACH ROW EXECUTE FUNCTION audit.reject_history_change();
