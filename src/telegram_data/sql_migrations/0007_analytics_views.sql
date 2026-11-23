-- Contrat unifié des vues analytiques de référence sur les révisions courantes acceptées (Gate 9).
-- Pas de BEGIN/COMMIT : le moteur de migrations possède la transaction et le verrou du lot.
-- Règles :
--   1. Seuls les événements canoniques actifs (status = 'ACTIVE') ayant une révision courante acceptée
--      (current_revision_id IS NOT NULL) alimentent les vues d’événements et de bilans de référence.
--   2. Les annonces contradictoires, les candidats en attente de revue (REVIEW_REQUIRED), les rejets (REJECTED)
--      et les événements archivés (MERGED, SPLIT_ARCHIVED) ne sont JAMAIS additionnés aux bilans courants.
--   3. Les identités personnelles (operator_id, annotator_id) et les textes bruts (raw_text, clean_text)
--      sont exclus par défaut des vues analytiques.

CREATE OR REPLACE VIEW analytics.dim_location AS
SELECT
    l.location_id,
    l.location_key,
    l.country,
    l.region,
    l.department,
    l.city,
    l.district,
    l.neighborhood,
    l.locality,
    l.location_precision,
    l.geo_ref_version,
    l.latitude,
    l.longitude,
    CASE WHEN l.geom IS NOT NULL THEN 4326 ELSE NULL END AS srid,
    CASE WHEN l.geom IS NOT NULL THEN ST_AsGeoJSON(l.geom)::jsonb ELSE NULL END AS geojson_geometry
FROM core.locations l
ORDER BY l.location_id;

CREATE OR REPLACE VIEW analytics.events_flat AS
SELECT
    e.event_id,
    e.canonical_event_uid::text AS canonical_event_uid,
    e.status,
    e.current_revision_id,
    e.current_revision_no,
    r.created_at AS current_revision_at,
    e.event_type,
    e.event_subtype,
    e.event_date,
    e.event_time,
    e.temporal_precision,
    e.location_id,
    l.country,
    l.region,
    l.department,
    l.city,
    l.district,
    l.neighborhood,
    l.locality,
    e.location_precision,
    l.geo_ref_version,
    l.latitude,
    l.longitude,
    CASE WHEN l.geom IS NOT NULL THEN 4326 ELSE NULL END AS srid,
    e.factual_summary,
    e.context_tags,
    e.weapon_raw,
    i.death_count,
    i.injured_count,
    i.missing_count,
    i.displaced_count,
    i.arrested_count,
    i.kidnapped_count,
    i.rescued_count,
    COALESCE(mc.active_mention_count, 0)::integer AS active_mention_count,
    e.created_by_run_id::text AS created_by_run_id,
    e.created_at,
    e.updated_at
FROM core.events e
JOIN core.event_revisions r
    ON r.event_id = e.event_id
   AND r.revision_id = e.current_revision_id
JOIN core.event_impacts i
    ON i.event_id = e.event_id
   AND i.revision_id = e.current_revision_id
LEFT JOIN core.locations l
    ON l.location_id = e.location_id
LEFT JOIN (
    SELECT ema.event_id, count(*)::integer AS active_mention_count
    FROM core.event_mention_assignments ema
    GROUP BY ema.event_id
) mc ON mc.event_id = e.event_id
WHERE e.status = 'ACTIVE'
ORDER BY e.event_id;

-- Alias de compatibilité contractuel mentionné dans le CDC technique §7 (facts_events = events_flat).
CREATE OR REPLACE VIEW analytics.facts_events AS
SELECT * FROM analytics.events_flat;

CREATE OR REPLACE VIEW analytics.facts_impacts AS
SELECT
    ef.event_id,
    ef.canonical_event_uid,
    ef.current_revision_id,
    ef.current_revision_no,
    ef.event_type,
    ef.event_subtype,
    ef.event_date,
    ef.temporal_precision,
    ef.region,
    ef.city,
    ef.neighborhood,
    ef.location_precision,
    ef.death_count,
    ef.injured_count,
    ef.missing_count,
    ef.displaced_count,
    ef.arrested_count,
    ef.kidnapped_count,
    ef.rescued_count
FROM analytics.events_flat ef
ORDER BY ef.event_id;

CREATE OR REPLACE VIEW analytics.event_mentions_flat AS
SELECT
    m.mention_id,
    ema.event_id AS current_event_id,
    e_curr.canonical_event_uid::text AS current_event_uid,
    e_curr.status AS current_event_status,
    m.event_id AS initial_event_id,
    (ema.event_id <> m.event_id) AS was_reassigned,
    ema.correction_id::text AS last_correction_id,
    m.candidate_id,
    c.ordinal AS candidate_ordinal,
    c.quality_status AS candidate_quality_status,
    c.quality_score::double precision AS candidate_quality_score,
    m.source_message_id,
    s.source_name,
    s.channel_id,
    s.message_id AS telegram_message_id,
    s.source_version,
    s.published_at,
    m.processing_run_id::text AS processing_run_id,
    ra.action AS initial_review_action,
    m.created_at AS mention_created_at
FROM core.event_mentions m
JOIN core.event_mention_assignments ema
    ON ema.mention_id = m.mention_id
JOIN core.events e_curr
    ON e_curr.event_id = ema.event_id
JOIN staging.event_candidates c
    ON c.candidate_id = m.candidate_id
JOIN raw.source_messages s
    ON s.source_message_id = m.source_message_id
JOIN audit.review_actions ra
    ON ra.action_id = m.action_id
ORDER BY m.mention_id;

-- Sans operator_id ni texte brut source par défaut (conformité CDC technique §9.3 / §11 et Spécification données §11).
CREATE OR REPLACE VIEW analytics.review_overview AS
SELECT
    rc.review_case_id,
    rc.candidate_id,
    rc.source_message_id,
    s.source_name,
    s.channel_id,
    s.message_id AS telegram_message_id,
    s.source_version,
    rc.processing_run_id::text AS processing_run_id,
    rc.stage_origin,
    rc.reason_code,
    rc.status AS review_status,
    rc.case_version,
    c.quality_status AS candidate_quality_status,
    c.quality_score::double precision AS candidate_quality_score,
    md.decision AS proposed_match_decision,
    md.matching_policy_id,
    la.action AS last_review_action,
    la.event_id AS decided_event_id,
    la.created_at AS last_action_at,
    rc.created_at AS opened_at,
    rc.updated_at
FROM staging.review_cases rc
JOIN staging.event_candidates c
    ON c.candidate_id = rc.candidate_id
JOIN raw.source_messages s
    ON s.source_message_id = rc.source_message_id
LEFT JOIN LATERAL (
    SELECT d.decision, d.matching_policy_id
    FROM audit.match_decisions d
    WHERE d.candidate_id = rc.candidate_id
      AND d.processing_run_id = rc.processing_run_id
    ORDER BY d.match_decision_id DESC
    LIMIT 1
) md ON true
LEFT JOIN LATERAL (
    SELECT a.action, a.event_id, a.created_at
    FROM audit.review_actions a
    WHERE a.review_case_id = rc.review_case_id
    ORDER BY a.case_version DESC
    LIMIT 1
) la ON true
ORDER BY rc.review_case_id;

CREATE OR REPLACE VIEW analytics.run_metadata AS
SELECT
    pr.processing_run_id::text AS processing_run_id,
    pr.run_fingerprint,
    pr.application_version,
    pr.extraction_model,
    pr.embedding_model,
    pr.prompt_version,
    pr.schema_version,
    pr.taxonomy_version,
    pr.geo_ref_version,
    pr.matching_policy_id,
    pr.status AS run_status,
    pr.created_at,
    pr.updated_at
FROM audit.processing_runs pr
ORDER BY pr.created_at, pr.processing_run_id;

CREATE OR REPLACE VIEW analytics.volume_reconciliation AS
SELECT
    (SELECT count(*)::bigint FROM raw.source_messages) AS total_source_versions,
    (SELECT count(*)::bigint FROM raw.source_messages WHERE message_type = 'message') AS regular_message_versions,
    (SELECT count(*)::bigint FROM raw.source_messages WHERE message_type = 'service') AS service_message_versions,
    (SELECT count(*)::bigint FROM staging.extraction_runs) AS extraction_runs_count,
    (SELECT count(*)::bigint FROM staging.extraction_runs WHERE candidate_count = 0) AS zero_event_extractions,
    (SELECT count(*)::bigint FROM staging.event_candidates) AS total_candidates,
    (SELECT count(*)::bigint FROM staging.event_candidates WHERE quality_status = 'AUTO_VALIDATED') AS auto_validated_candidates,
    (SELECT count(*)::bigint FROM staging.event_candidates WHERE quality_status = 'REVIEW_REQUIRED') AS review_required_candidates,
    (SELECT count(*)::bigint FROM staging.event_candidates WHERE quality_status = 'HUMAN_VALIDATED') AS human_validated_candidates,
    (SELECT count(*)::bigint FROM staging.event_candidates WHERE quality_status = 'REJECTED') AS rejected_candidates,
    (SELECT count(*)::bigint FROM staging.review_cases WHERE status = 'OPEN') AS open_review_cases,
    (SELECT count(*)::bigint FROM staging.review_cases WHERE status = 'RESOLVED') AS resolved_review_cases,
    (SELECT count(*)::bigint FROM core.event_mentions) AS total_mentions,
    (SELECT count(*)::bigint FROM core.event_mention_assignments ema JOIN core.events e ON e.event_id = ema.event_id WHERE e.status = 'ACTIVE') AS active_assigned_mentions,
    (SELECT count(*)::bigint FROM core.events WHERE status = 'ACTIVE') AS active_canonical_events,
    (SELECT count(*)::bigint FROM core.events WHERE status = 'MERGED') AS merged_canonical_events,
    (SELECT count(*)::bigint FROM core.events WHERE status = 'SPLIT_ARCHIVED') AS split_archived_canonical_events;
