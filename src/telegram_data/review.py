"""Revue humaine et application atomique des mentions, observations et bilans acceptés."""

from contextlib import contextmanager
from copy import deepcopy
import json
from uuid import uuid4

from telegram_data.extraction import IMPACT_FIELDS
from telegram_data.jobs import JobQueue, canonical_sha256, ensure_utc

ACTIONS = ("CREATE_EVENT", "LINK_EXISTING", "ACCEPT_UPDATE", "REJECT_CANDIDATE", "DEFER")


class ReviewError(ValueError):
    """Erreur de revue sans requête SQL ou secret."""


class ReviewConflict(ReviewError):
    """La version du dossier, du candidat ou de l’événement a changé."""


class ReviewRepository:
    def __init__(self, settings, *, timeout=5):
        if not settings.database_url:
            raise ReviewError("DATABASE_URL nécessaire à la revue.")
        self.settings, self.timeout = settings, timeout

    @contextmanager
    def transaction(self, *, readonly=False):
        import psycopg
        from psycopg.rows import dict_row
        from math import ceil
        try:
            with psycopg.connect(self.settings.database_url, connect_timeout=ceil(self.timeout),
                                 autocommit=True, row_factory=dict_row) as connection:
                with connection.transaction():
                    if readonly:
                        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                    connection.execute("SET LOCAL lock_timeout='5000ms'")
                    connection.execute("SET LOCAL statement_timeout='30000ms'")
                    yield connection
        except psycopg.Error:
            raise ReviewError("Opération PostgreSQL de revue impossible ; transaction annulée.") from None

    def list_cases(self, *, limit=50):
        if type(limit) is not int or not 1 <= limit <= 200:
            raise ReviewError("La limite doit être comprise entre 1 et 200.")
        with self.transaction(readonly=True) as connection:
            return connection.execute(
                "SELECT review_case_id,case_version,candidate_id,stage_origin,reason_code,created_at "
                "FROM staging.review_cases WHERE status='OPEN' ORDER BY review_case_id LIMIT %s", (limit,)).fetchall()

    @staticmethod
    def _proposal(connection, candidate_id, run_id):
        row = connection.execute("SELECT proposal_json FROM audit.match_decisions WHERE candidate_id=%s "
                                 "AND processing_run_id=%s ORDER BY match_decision_id DESC LIMIT 1",
                                 (candidate_id, run_id)).fetchone()
        return row["proposal_json"] if row else None

    def show_case(self, case_id):
        with self.transaction(readonly=True) as connection:
            case = connection.execute(
                "SELECT rc.*,ec.normalized_json,ec.quality_status,s.clean_text,s.source_version,s.clean_text_hash "
                "FROM staging.review_cases rc JOIN staging.event_candidates ec USING(candidate_id) "
                "JOIN raw.source_messages s ON s.source_message_id=rc.source_message_id WHERE review_case_id=%s",
                (case_id,)).fetchone()
            if not case:
                raise ReviewError("Dossier de revue introuvable.")
            case["proposal"] = self._proposal(connection, case["candidate_id"], case["processing_run_id"])
            case["actions"] = connection.execute("SELECT * FROM audit.review_actions WHERE review_case_id=%s "
                                                  "ORDER BY case_version", (case_id,)).fetchall()
            return case

    def show_event(self, event_id):
        with self.transaction(readonly=True) as connection:
            event = connection.execute("SELECT e.*,r.after_json FROM core.events e LEFT JOIN core.event_revisions r "
                                       "ON r.revision_id=e.current_revision_id WHERE e.event_id=%s", (event_id,)).fetchone()
            if not event:
                raise ReviewError("Événement introuvable.")
            event["revisions"] = connection.execute("SELECT r.*,coalesce(a.operator_id,c.operator_id) AS operator_id, "
                "coalesce(a.reason,c.reason) AS reason FROM core.event_revisions r "
                "LEFT JOIN audit.review_actions a USING(action_id) "
                "LEFT JOIN audit.canonical_corrections c USING(correction_id) WHERE r.event_id=%s ORDER BY revision_no", (event_id,)).fetchall()
            event["observations"] = connection.execute("SELECT o.*,m.candidate_id,m.source_message_id FROM core.event_observations o "
                "JOIN core.event_mentions m USING(mention_id) JOIN core.event_mention_assignments x USING(mention_id) "
                "WHERE x.event_id=%s ORDER BY observation_id", (event_id,)).fetchall()
            event["mentions"] = connection.execute("SELECT m.*,x.event_id AS current_event_id,x.correction_id "
                "FROM core.event_mentions m JOIN core.event_mention_assignments x USING(mention_id) "
                "WHERE x.event_id=%s OR m.event_id=%s OR EXISTS (SELECT 1 FROM audit.mention_reassignments h "
                "WHERE h.mention_id=m.mention_id AND (h.from_event_id=%s OR h.to_event_id=%s)) ORDER BY m.mention_id",
                (event_id,event_id,event_id,event_id)).fetchall()
            event["historical_observations"] = connection.execute("SELECT o.*,m.candidate_id,m.source_message_id, "
                "x.event_id AS current_event_id FROM core.event_observations o JOIN core.event_mentions m USING(mention_id) "
                "JOIN core.event_mention_assignments x USING(mention_id) WHERE x.event_id<>%s AND "
                "(m.event_id=%s OR EXISTS (SELECT 1 FROM audit.mention_reassignments h WHERE h.mention_id=m.mention_id "
                "AND (h.from_event_id=%s OR h.to_event_id=%s))) ORDER BY o.observation_id",
                (event_id,event_id,event_id,event_id)).fetchall()
            event["corrections"] = connection.execute("SELECT c.* FROM audit.canonical_corrections c "
                "JOIN audit.correction_events x USING(correction_id) WHERE x.event_id=%s ORDER BY c.created_at,c.correction_id",
                (event_id,)).fetchall()
            event["reassignments"] = connection.execute("SELECT * FROM audit.mention_reassignments "
                "WHERE from_event_id=%s OR to_event_id=%s ORDER BY reassignment_id", (event_id,event_id)).fetchall()
            return event

    @staticmethod
    def _check_snapshot(connection, case, candidate, proposal):
        normalized = candidate["normalized_json"]
        if not proposal or not isinstance(normalized,dict) or candidate["quality_status"] == "REJECTED":
            raise ReviewError("Un candidat validé et une proposition MATCH sont nécessaires.")
        if type(proposal.get("candidate_embedding_id")) is not int or proposal["candidate_embedding_id"] < 1:
            raise ReviewError("La proposition ne référence pas un embedding valide.")
        if not normalized.get("evidence") or not normalized.get("event_type") or not normalized.get("factual_summary"):
            raise ReviewError("Candidat sans fait étayé.")
        if canonical_sha256(normalized) != proposal.get("normalized_sha256"):
            raise ReviewConflict("Le candidat a changé depuis la proposition MATCH.")
        source = connection.execute("SELECT clean_text,clean_text_hash FROM raw.source_messages WHERE source_message_id=%s",
                                     (case["source_message_id"],)).fetchone()
        if normalized.get("clean_text_hash") != source["clean_text_hash"]:
            raise ReviewConflict("L’empreinte du texte source ne correspond plus au candidat.")
        if not isinstance(normalized["evidence"],list) or any(not isinstance(item,dict) for item in normalized["evidence"]):
            raise ReviewError("Liste de preuves invalide.")
        for evidence in normalized["evidence"]:
            start, end = evidence.get("start_offset"), evidence.get("end_offset")
            if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(source["clean_text"]) or \
                    source["clean_text"][start:end] != evidence.get("quote"):
                raise ReviewError("Preuve ou offsets du candidat invalides.")
        if not isinstance(normalized.get("impact"),dict):
            raise ReviewError("Impacts structurés absents.")
        for value in normalized["impact"].values():
            if value is not None and (type(value) is not int or value < 0):
                raise ReviewError("Impact humain invalide.")
        return normalized

    @staticmethod
    def _location_id(connection, payload):
        location = payload.get("location") or {}
        lat, lon = location.get("latitude"), location.get("longitude")
        return connection.execute(
            "INSERT INTO core.locations (location_key,country,region,department,city,district,neighborhood,locality, "
            "location_precision,geo_ref_version,latitude,longitude,geom) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, "
            "CASE WHEN %s::double precision IS NULL THEN NULL ELSE ST_SetSRID(ST_MakePoint(%s,%s),4326) END) "
            "ON CONFLICT(location_key) DO UPDATE SET location_key=EXCLUDED.location_key RETURNING location_id",
            (canonical_sha256({key:location.get(key) for key in ("city","country","department","district","geo_ref_version",
              "latitude","location_precision","locality","longitude","neighborhood","region")}),
             location.get("country"),location.get("region"),location.get("department"),
             location.get("city"),location.get("district"),location.get("neighborhood"),location.get("locality"),
             location.get("location_precision","UNKNOWN"),location.get("geo_ref_version","geo-v1"),lat,lon,lat,lon,lat)).fetchone()["location_id"]

    @staticmethod
    def _create_event(connection, candidate, payload):
        location = payload.get("location") or {}
        location_id = ReviewRepository._location_id(connection, payload)
        return connection.execute(
            "INSERT INTO core.events (canonical_event_uid,event_type,event_subtype,event_date,event_time,temporal_precision, "
            "location_id,country,region,city,neighborhood,locality,location_precision,factual_summary,context_tags,weapon_raw,created_by_run_id) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s) RETURNING event_id",
            (str(uuid4()),payload["event_type"],payload.get("event_subtype"),payload.get("event_date"),payload.get("event_time"),
             payload.get("temporal_precision","UNKNOWN"),location_id,location.get("country"),location.get("region"),
             location.get("city"),location.get("neighborhood"),location.get("locality"),location.get("location_precision","UNKNOWN"),
             payload["factual_summary"],json.dumps(payload.get("context_tags",[])),payload.get("weapon_raw"),candidate["processing_run_id"])
        ).fetchone()["event_id"]

    @staticmethod
    def _revision(connection, event_id, revision_no, before, after, action_id=None, *, correction_id=None):
        row = connection.execute("INSERT INTO core.event_revisions (event_id,revision_no,before_json,after_json,action_id,correction_id) "
            "VALUES (%s,%s,%s::jsonb,%s::jsonb,%s,%s) RETURNING revision_id",
            (event_id,revision_no,json.dumps(before) if before is not None else None,json.dumps(after),action_id,correction_id)).fetchone()
        revision_id = row["revision_id"]
        connection.execute("UPDATE core.events SET current_revision_id=%s,current_revision_no=%s,updated_at=clock_timestamp() "
                           "WHERE event_id=%s", (revision_id,revision_no,event_id))
        columns = ",".join(IMPACT_FIELDS)  # Noms constants du contrat, aucune interpolation de données.
        assignments = ",".join(f"{key}=EXCLUDED.{key}" for key in IMPACT_FIELDS)
        connection.execute(f"INSERT INTO core.event_impacts (event_id,revision_id,{columns}) "
            f"VALUES (%s,%s,{','.join(['%s'] * len(IMPACT_FIELDS))}) ON CONFLICT(event_id) "
            f"DO UPDATE SET revision_id=EXCLUDED.revision_id,{assignments}",
            (event_id,revision_id,*[(after.get("impact") or {}).get(key) for key in IMPACT_FIELDS]))

    @staticmethod
    def _mention(connection, event_id, candidate, payload, action_id):
        mention = connection.execute("INSERT INTO core.event_mentions "
            "(event_id,candidate_id,source_message_id,processing_run_id,action_id) VALUES (%s,%s,%s,%s,%s) RETURNING mention_id",
            (event_id,candidate["candidate_id"],candidate["source_message_id"],candidate["processing_run_id"],action_id)).fetchone()
        observations = [(key,payload.get(key)) for key in ("event_type","event_subtype","event_date","event_time","factual_summary","context_tags","weapon_raw")]
        observations += [(f"{group}.{key}",value) for group in ("impact","location") for key,value in (payload.get(group) or {}).items()]
        for field, value in observations:
            connection.execute("INSERT INTO core.event_observations (mention_id,field,value_json,evidence) "
                               "VALUES (%s,%s,%s::jsonb,%s::jsonb)",
                               (mention["mention_id"],field,json.dumps(value),json.dumps(payload.get("evidence",[]))))
        return mention["mention_id"]

    @staticmethod
    def _embeddings(connection, event_id, revision_no, *, candidate_embedding_id=None):
        if candidate_embedding_id is not None:
            connection.execute("INSERT INTO core.event_embeddings "
                "(event_id,revision_no,embedding_spec_id,signature_version,signature_hash,signature_text,dimensions,embedding) "
                "SELECT %s,%s,embedding_spec_id,signature_version,signature_hash,signature_text,dimensions,embedding "
                "FROM staging.event_candidate_embeddings WHERE candidate_embedding_id=%s",
                (event_id,revision_no,candidate_embedding_id))
        else:
            connection.execute("INSERT INTO core.event_embeddings "
                "(event_id,revision_no,embedding_spec_id,signature_version,signature_hash,signature_text,dimensions,embedding,is_current) "
                "SELECT event_id,%s,embedding_spec_id,signature_version,signature_hash,signature_text,dimensions,embedding,true "
                "FROM core.event_embeddings WHERE event_id=%s AND is_current", (revision_no,event_id))
            connection.execute("UPDATE core.event_embeddings SET is_current=false WHERE event_id=%s AND revision_no<>%s "
                               "AND is_current", (event_id,revision_no))

    def decide(self, case_id, *, action, operator_id, reason, expected_version, event_id=None, expected_event_revision=None):
        if action not in ACTIONS or not isinstance(operator_id,str) or not operator_id.strip() or \
                not isinstance(reason,str) or not reason.strip():
            raise ReviewError("Action, identité d’opérateur et motif non vides sont obligatoires.")
        if type(expected_version) is not int or expected_version < 1:
            raise ReviewError("Version positive du dossier obligatoire.")
        linking = action in {"LINK_EXISTING","ACCEPT_UPDATE"}
        if linking and (type(event_id) is not int or event_id < 1 or type(expected_event_revision) is not int or expected_event_revision < 1):
            raise ReviewError("Événement cible et révision attendue obligatoires pour un rattachement ou une mise à jour.")
        if not linking and (event_id is not None or expected_event_revision is not None):
            raise ReviewError("Cette action ne prend pas d’événement cible.")
        with self.transaction() as connection:
            reference = connection.execute("SELECT candidate_id FROM staging.review_cases WHERE review_case_id=%s", (case_id,)).fetchone()
            if not reference:
                raise ReviewError("Dossier introuvable.")
            candidate = connection.execute("SELECT * FROM staging.event_candidates WHERE candidate_id=%s FOR UPDATE",
                                           (reference["candidate_id"],)).fetchone()
            case = connection.execute("SELECT * FROM staging.review_cases WHERE review_case_id=%s FOR UPDATE", (case_id,)).fetchone()
            if case["status"] != "OPEN" or case["case_version"] != expected_version:
                raise ReviewConflict("Dossier déjà décidé ou version obsolète ; consulter à nouveau.")
            if action != "DEFER" and connection.execute("SELECT 1 FROM core.event_mentions WHERE candidate_id=%s",
                                                        (candidate["candidate_id"],)).fetchone():
                raise ReviewConflict("Ce candidat possède déjà une décision appliquée ; correction dédiée nécessaire.")
            proposal = self._proposal(connection, candidate["candidate_id"], candidate["processing_run_id"])
            action_id = str(uuid4())
            if action not in {"REJECT_CANDIDATE","DEFER"}:
                payload = self._check_snapshot(connection, case, candidate, proposal)
                if action == "CREATE_EVENT":
                    event_id = self._create_event(connection, candidate, payload)
                    state = {key:deepcopy(value) for key,value in payload.items() if key not in {"evidence","clean_text_hash"}}
                    state["impact_sources"] = {key:candidate["candidate_id"] for key in IMPACT_FIELDS
                                               if (payload.get("impact") or {}).get(key) is not None}
                    self._revision(connection,event_id,1,None,state,action_id)
                    embedded = connection.execute("SELECT candidate_id FROM staging.event_candidate_embeddings "
                        "WHERE candidate_embedding_id=%s", (proposal["candidate_embedding_id"],)).fetchone()
                    if not embedded or embedded["candidate_id"] != candidate["candidate_id"]:
                        raise ReviewError("Embedding de la proposition invalide.")
                    self._embeddings(connection,event_id,1,candidate_embedding_id=proposal["candidate_embedding_id"])
                else:
                    event = connection.execute("SELECT * FROM core.events WHERE event_id=%s FOR UPDATE", (event_id,)).fetchone()
                    if not event or event["status"] != "ACTIVE" or event["current_revision_no"] != expected_event_revision or not event["current_revision_id"]:
                        raise ReviewConflict("Événement modifié, archivé ou sans révision acceptée ; consulter à nouveau.")
                    mention_id = self._mention(connection,event_id,candidate,payload,action_id)
                    if action == "ACCEPT_UPDATE":
                        before = connection.execute("SELECT after_json FROM core.event_revisions WHERE revision_id=%s",
                                                    (event["current_revision_id"],)).fetchone()["after_json"]
                        after = deepcopy(before)
                        for key in IMPACT_FIELDS:
                            value = (payload.get("impact") or {}).get(key)
                            if value is not None:
                                after.setdefault("impact",{})[key] = value
                                after.setdefault("impact_sources",{})[key] = candidate["candidate_id"]
                                after.setdefault("impact_source_mentions",{})[key] = mention_id
                        if after.get("impact") == before.get("impact"):
                            raise ReviewError("Aucun changement chiffré à accepter ; utiliser LINK_EXISTING.")
                        revision = event["current_revision_no"] + 1
                        self._revision(connection,event_id,revision,before,after,action_id)
                        self._embeddings(connection,event_id,revision)
                if action == "CREATE_EVENT":
                    self._mention(connection,event_id,candidate,payload,action_id)
            connection.execute("INSERT INTO audit.review_actions "
                "(action_id,review_case_id,case_version,candidate_id,action,operator_id,reason,event_id,expected_event_revision,processing_run_id) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (action_id,case_id,expected_version,candidate["candidate_id"],action,operator_id.strip(),reason.strip(),event_id,
                 expected_event_revision,candidate["processing_run_id"]))
            if action != "DEFER":
                connection.execute("UPDATE staging.event_candidates SET quality_status=%s,updated_at=clock_timestamp() WHERE candidate_id=%s",
                    ("REJECTED" if action == "REJECT_CANDIDATE" else "HUMAN_VALIDATED",candidate["candidate_id"]))
                self._finish_apply(connection,candidate,action,event_id,action_id)
                if action == "REJECT_CANDIDATE":
                    connection.execute("UPDATE pipeline.processing_jobs SET status='BLOCKED',worker_id=NULL,lease_token=NULL, "
                        "lease_expires_at=NULL,updated_at=clock_timestamp() WHERE candidate_id=%s "
                        "AND status IN ('PENDING','RETRY_WAIT','CLAIMED')", (candidate["candidate_id"],))
            connection.execute("UPDATE staging.review_cases SET status=%s,case_version=case_version+1,updated_at=clock_timestamp() "
                "WHERE review_case_id=%s", ("OPEN" if action == "DEFER" else "RESOLVED",case_id))
            return {"status":"DEFERRED" if action == "DEFER" else "APPLIED", "action_id":action_id,
                    "review_case_id":case_id,"case_version":expected_version+1,"action":action,"event_id":event_id}

    @staticmethod
    def _finish_apply(connection, candidate, action, event_id, action_id):
        row = connection.execute("SELECT * FROM pipeline.processing_jobs WHERE candidate_id=%s AND processing_run_id=%s "
            "AND stage='APPLY' ORDER BY job_id DESC LIMIT 1 FOR UPDATE",
            (candidate["candidate_id"],candidate["processing_run_id"])).fetchone()
        if row is None and action != "REJECT_CANDIDATE":
            raise ReviewConflict("Job APPLY manquant.")
        if row:
            if row["status"] != "BLOCKED":
                raise ReviewConflict("Le job APPLY n’est plus en attente de revue.")
            JobQueue._record_artifact_and_succeed(connection,job_id=row["job_id"],stage="APPLY",entity_type="EVENT_CANDIDATE",
                entity_id=candidate["candidate_id"],source_message_id=candidate["source_message_id"],candidate_id=candidate["candidate_id"],
                processing_run_id=str(candidate["processing_run_id"]),input_fingerprint=row["input_fingerprint"],
                artifact_version="human-apply-v1",artifact_payload={"action_id":action_id,"action":action,"event_id":event_id},
                quality_status="REJECTED" if action=="REJECT_CANDIDATE" else "HUMAN_VALIDATED",review_status="RESOLVED",
                current_time=ensure_utc(None))
