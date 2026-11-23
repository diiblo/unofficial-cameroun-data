"""Corrections canoniques explicites, sourcées et atomiques, sans appel de modèle."""

from copy import deepcopy
import json
from pathlib import Path
from uuid import uuid4

from telegram_data.embeddings import build_candidate_signature
from telegram_data.extraction import IMPACT_FIELDS
from telegram_data.review import ReviewConflict, ReviewError, ReviewRepository

OPERATIONS = {"CORRECT_EVENT", "MERGE_EVENTS", "SPLIT_EVENT", "REASSIGN_MENTIONS"}


def read_correction_plan(path):
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ReviewError("Clé JSON répétée dans le plan de correction.")
            result[key] = value
        return result
    try:
        with Path(path).open("rb") as stream:
            content = stream.read(65537)
        if len(content) > 65536:
            raise ReviewError("Plan de correction limité à 64 Kio.")
        plan = json.loads(content, object_pairs_hook=unique_object)
    except (OSError, ValueError, UnicodeError):
        raise ReviewError("Plan de correction illisible ou JSON invalide.") from None
    validate_plan(plan)
    return plan


def _positive(value):
    return type(value) is int and value > 0


def validate_plan(plan):
    """Refuser les plans ambigus avant toute connexion ou écriture."""
    if not isinstance(plan, dict) or set(plan) != {"operation", "events", "outputs"}:
        raise ReviewError("Plan attendu : operation, events et outputs uniquement.")
    operation, events, outputs = plan["operation"], plan["events"], plan["outputs"]
    if not isinstance(operation, str) or operation not in OPERATIONS:
        raise ReviewError("Opération de correction inconnue.")
    if not isinstance(events, list) or not 1 <= len(events) <= 50 or not isinstance(outputs, list) or not 1 <= len(outputs) <= 50:
        raise ReviewError("Entre 1 et 50 événements et sorties sont nécessaires.")
    for event in events:
        if not isinstance(event, dict) or set(event) != {"event_id", "expected_revision"} or \
                not _positive(event["event_id"]) or not _positive(event["expected_revision"]):
            raise ReviewError("Chaque événement exige son identifiant et sa révision positive attendue.")
    event_ids = [event["event_id"] for event in events]
    if len(set(event_ids)) != len(event_ids):
        raise ReviewError("Événement répété dans le plan.")
    all_mentions, output_ids = [], []
    for output in outputs:
        if not isinstance(output, dict) or set(output) != {"event_id", "mention_ids", "identity_mention_id", "impacts"}:
            raise ReviewError("Sortie attendue : event_id, mention_ids, identity_mention_id et impacts.")
        target, mentions, impacts = output["event_id"], output["mention_ids"], output["impacts"]
        if target is not None and (not _positive(target) or target not in event_ids):
            raise ReviewError("Une sortie existante doit appartenir aux événements du plan.")
        if not isinstance(mentions, list) or not mentions or len(mentions) > 1000 or any(not _positive(x) for x in mentions):
            raise ReviewError("Chaque sortie exige une liste non vide d’identifiants de mentions.")
        if not _positive(output["identity_mention_id"]) or output["identity_mention_id"] not in mentions:
            raise ReviewError("La source d’identité doit appartenir à la sortie.")
        if not isinstance(impacts, dict) or set(impacts) != set(IMPACT_FIELDS):
            raise ReviewError("Choisir explicitement les sept impacts, y compris les inconnues null.")
        for source in impacts.values():
            if source is not None and (not isinstance(source, dict) or set(source) != {"source_mention_id"} or
                                      not _positive(source["source_mention_id"]) or source["source_mention_id"] not in mentions):
                raise ReviewError("Chaque impact exige null ou une source_mention_id de sa sortie.")
        all_mentions.extend(mentions)
        if target is not None:
            output_ids.append(target)
    if len(all_mentions) != len(set(all_mentions)) or len(output_ids) != len(set(output_ids)):
        raise ReviewError("Une mention ou un événement de sortie apparaît plusieurs fois.")
    if operation == "CORRECT_EVENT" and not (len(events) == len(outputs) == 1 and output_ids == event_ids):
        raise ReviewError("CORRECT_EVENT conserve un seul événement et toutes ses mentions.")
    if operation == "MERGE_EVENTS" and not (len(events) >= 2 and len(outputs) == 1 and len(output_ids) == 1):
        raise ReviewError("MERGE_EVENTS exige plusieurs événements et un survivant existant.")
    if operation == "SPLIT_EVENT" and not (len(events) == 1 and len(outputs) >= 2 and not output_ids):
        raise ReviewError("SPLIT_EVENT crée au moins deux nouveaux événements.")
    if operation == "REASSIGN_MENTIONS" and not (len(events) >= 2 and len(outputs) == len(events) and set(output_ids) == set(event_ids)):
        raise ReviewError("REASSIGN_MENTIONS conserve chaque événement avec une répartition complète des mentions.")


class CorrectionRepository(ReviewRepository):
    def _source(self, connection, mention):
        candidate = connection.execute("SELECT * FROM staging.event_candidates WHERE candidate_id=%s",
                                       (mention["candidate_id"],)).fetchone()
        if candidate["quality_status"] != "HUMAN_VALIDATED":
            raise ReviewConflict("La source de correction doit conserver sa validation humaine.")
        proposal = self._proposal(connection, candidate["candidate_id"], candidate["processing_run_id"])
        payload = self._check_snapshot(connection, mention, candidate, proposal)
        embedding = connection.execute(
            "SELECT ce.* FROM staging.event_candidate_embeddings ce WHERE candidate_embedding_id=%s "
            "AND candidate_id=%s AND processing_run_id=%s",
            (proposal["candidate_embedding_id"], candidate["candidate_id"], candidate["processing_run_id"])).fetchone()
        if not embedding or build_candidate_signature(payload, signature_version=embedding["signature_version"]).signature_hash != embedding["signature_hash"]:
            raise ReviewConflict("La représentation de la source ne correspond plus à son identité.")
        return {"candidate": candidate, "payload": payload, "embedding_id": embedding["candidate_embedding_id"]}

    @staticmethod
    def _state(output, sources):
        source = sources[output["identity_mention_id"]]
        state = {key: deepcopy(value) for key, value in source["payload"].items() if key not in {"evidence", "clean_text_hash"}}
        state.update(status="ACTIVE", identity_source_mention_id=output["identity_mention_id"],
                     impact={}, impact_sources={}, impact_source_mentions={})
        for field, choice in output["impacts"].items():
            if choice is None:
                state["impact"][field] = None
                continue
            mention_id = choice["source_mention_id"]
            selected = sources[mention_id]
            value = selected["payload"]["impact"].get(field)
            evidence = selected["payload"]["evidence"]
            if value is None or not any(item.get("field") == "impact." + field for item in evidence):
                raise ReviewError("Un impact choisi doit être chiffré et étayé dans sa source.")
            state["impact"][field] = value
            state["impact_sources"][field] = selected["candidate"]["candidate_id"]
            state["impact_source_mentions"][field] = mention_id
        return state

    @staticmethod
    def _update_identity(connection, event_id, state):
        location = state.get("location") or {}
        location_id = ReviewRepository._location_id(connection, state)
        connection.execute(
            "UPDATE core.events SET event_type=%s,event_subtype=%s,event_date=%s,event_time=%s,temporal_precision=%s, "
            "location_id=%s,country=%s,region=%s,city=%s,neighborhood=%s,locality=%s,location_precision=%s, "
            "factual_summary=%s,context_tags=%s::jsonb,weapon_raw=%s WHERE event_id=%s",
            (state["event_type"],state.get("event_subtype"),state.get("event_date"),state.get("event_time"),
             state.get("temporal_precision","UNKNOWN"),location_id,location.get("country"),location.get("region"),
             location.get("city"),location.get("neighborhood"),location.get("locality"),location.get("location_precision","UNKNOWN"),
             state["factual_summary"],json.dumps(state.get("context_tags",[])),state.get("weapon_raw"),event_id))

    def correct(self, plan, *, operator_id=None, reason=None, apply=False):
        validate_plan(plan)
        if type(apply) is not bool:
            raise ReviewError("Le choix d’application doit être booléen.")
        if apply and (not isinstance(operator_id,str) or not operator_id.strip() or not isinstance(reason,str) or not reason.strip()):
            raise ReviewError("Identité d’opérateur et motif obligatoires pour appliquer une correction.")
        expected = {item["event_id"]:item["expected_revision"] for item in plan["events"]}
        requested = {mention_id for output in plan["outputs"] for mention_id in output["mention_ids"]}
        with self.transaction() as connection:
            # Même ordre que la revue : candidats avant événements. Toutes les corrections
            # ordonnent leurs verrous par identifiant pour les opérations multi-événements.
            connection.execute("SELECT candidate_id FROM staging.event_candidates WHERE candidate_id IN "
                "(SELECT m.candidate_id FROM core.event_mentions m JOIN core.event_mention_assignments x USING(mention_id) "
                "WHERE x.event_id=ANY(%s)) ORDER BY candidate_id FOR UPDATE", (list(expected),)).fetchall()
            events = connection.execute("SELECT e.*,r.after_json FROM core.events e LEFT JOIN core.event_revisions r "
                "ON r.revision_id=e.current_revision_id WHERE e.event_id=ANY(%s) ORDER BY e.event_id FOR UPDATE OF e",
                (list(expected),)).fetchall()
            if len(events) != len(expected) or any(event["status"] != "ACTIVE" or not event["current_revision_id"] or
                event["current_revision_no"] != expected[event["event_id"]] for event in events):
                raise ReviewConflict("Événement absent, archivé ou révision obsolète ; préparer de nouveau le plan.")
            mentions = connection.execute("SELECT m.*,x.event_id AS assigned_event_id FROM core.event_mentions m "
                "JOIN core.event_mention_assignments x USING(mention_id) WHERE x.event_id=ANY(%s) "
                "ORDER BY m.mention_id FOR UPDATE OF x", (list(expected),)).fetchall()
            if {mention["mention_id"] for mention in mentions} != requested:
                raise ReviewConflict("La répartition doit couvrir exactement les mentions actuellement affectées aux événements.")
            sources = {mention["mention_id"]: self._source(connection, mention) for mention in mentions}
            before = {event["event_id"]:event["after_json"] for event in events}
            prepared = [{"event_id": output["event_id"], "mention_ids": output["mention_ids"],
                         "state": self._state(output, sources)} for output in plan["outputs"]]
            if plan["operation"] == "REASSIGN_MENTIONS" and all(
                    next(output["event_id"] for output in prepared if mention["mention_id"] in output["mention_ids"])
                    == mention["assigned_event_id"] for mention in mentions):
                raise ReviewError("Aucune mention ne change d’affectation.")
            report = {"status":"PREVIEW", "operation":plan["operation"], "before":before, "outputs":prepared,
                      "archived_event_ids":sorted(set(expected) - {x["event_id"] for x in prepared})}
            if not apply:
                return report
            correction_id = str(uuid4())
            for output in prepared:
                source = sources[output["state"]["identity_source_mention_id"]]
                target = output["event_id"]
                if target is None:
                    target = self._create_event(connection, source["candidate"], output["state"])
                    output["event_id"] = target
                    revision_no = 1
                else:
                    self._update_identity(connection, target, output["state"])
                    revision_no = expected[target] + 1
                self._revision(connection,target,revision_no,before.get(target),output["state"],correction_id=correction_id)
                connection.execute("UPDATE core.event_embeddings SET is_current=false WHERE event_id=%s AND is_current", (target,))
                self._embeddings(connection,target,revision_no,candidate_embedding_id=source["embedding_id"])
            destinations = {mention_id:output["event_id"] for output in prepared for mention_id in output["mention_ids"]}
            for mention in mentions:
                old, new = mention["assigned_event_id"], destinations[mention["mention_id"]]
                if old != new:
                    connection.execute("INSERT INTO audit.mention_reassignments (mention_id,from_event_id,to_event_id,correction_id) "
                        "VALUES (%s,%s,%s,%s)", (mention["mention_id"],old,new,correction_id))
                    connection.execute("UPDATE core.event_mention_assignments SET event_id=%s,correction_id=%s WHERE mention_id=%s",
                                       (new,correction_id,mention["mention_id"]))
            for archived in report["archived_event_ids"]:
                status = "MERGED" if plan["operation"] == "MERGE_EVENTS" else "SPLIT_ARCHIVED"
                state = {**deepcopy(before[archived]), "status":status,
                         "successor_event_ids":[output["event_id"] for output in prepared]}
                self._revision(connection,archived,expected[archived]+1,before[archived],state,correction_id=correction_id)
                connection.execute("UPDATE core.events SET status=%s WHERE event_id=%s", (status,archived))
                connection.execute("UPDATE core.event_embeddings SET is_current=false WHERE event_id=%s AND is_current", (archived,))
            report.update(status="APPLIED", correction_id=correction_id)
            connection.execute("INSERT INTO audit.canonical_corrections "
                "(correction_id,operation,operator_id,reason,plan_json,result_json) VALUES (%s,%s,%s,%s,%s::jsonb,%s::jsonb)",
                (correction_id,plan["operation"],operator_id.strip(),reason.strip(),json.dumps(plan),json.dumps(report)))
            for event_id in sorted(set(expected) | {x["event_id"] for x in prepared}):
                connection.execute("INSERT INTO audit.correction_events (correction_id,event_id) VALUES (%s,%s)",
                                   (correction_id,event_id))
            return report
