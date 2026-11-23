"""Mesures de rapprochement séparant propositions, automatisation et couverture."""

from collections import Counter
import json
import math
from pathlib import Path
import re

from telegram_data.jobs import canonical_sha256

LABELS = {"SAME_EVENT", "UPDATE", "DISTINCT_EVENT", "UNCERTAIN"}
DECISIONS = {"NEW_EVENT", "SAME_EVENT", "UPDATE_PROPOSED", "REVIEW_REQUIRED"}
EXPECTED = {"SAME_EVENT":"SAME_EVENT", "UPDATE":"UPDATE_PROPOSED", "DISTINCT_EVENT":"NEW_EVENT", "UNCERTAIN":"REVIEW_REQUIRED"}


class MatchingEvaluationError(ValueError):
    """Erreur contrôlée sans texte source ou contenu de fichier."""


def require(condition, message):
    if not condition:
        raise MatchingEvaluationError(message)


def read_json(path, *, max_bytes=8_388_608):
    try:
        with Path(path).open("rb") as stream:
            data = stream.read(max_bytes + 1)
        require(len(data) <= max_bytes, "Fichier d’évaluation trop volumineux.")
        def unique(pairs):
            result = {}
            for key, value in pairs:
                require(key not in result, "Clé JSON dupliquée.")
                result[key] = value
            return result
        return json.loads(data, object_pairs_hook=unique)
    except (OSError, ValueError, UnicodeError):
        raise MatchingEvaluationError("Fichier d’évaluation illisible ou JSON invalide.") from None


def _hash(value):
    return isinstance(value,str) and re.fullmatch(r"[a-f0-9]{64}",value) is not None


def validate_benchmark(benchmark):
    require(isinstance(benchmark,dict) and benchmark.get("schema_version") == "matching-benchmark-v1", "Contrat de benchmark inconnu.")
    scope = benchmark.get("scope")
    require(isinstance(scope,str) and scope in {"CALIBRATION","HOLDOUT"}, "Partition d’évaluation absente.")
    if scope == "HOLDOUT":
        require(benchmark.get("manifest_status") == benchmark.get("criteria_status") == "FROZEN",
                "Une évaluation finale exige un manifeste et des critères gelés.")
    provenance = benchmark.get("provenance")
    require(isinstance(provenance,dict) and all(_hash(provenance.get(key)) for key in
            ("matching_sha256","sources_sha256","groups_sha256")), "Provenance du benchmark incomplète.")
    pairs = benchmark.get("pairs")
    require(isinstance(pairs,list) and bool(pairs), "Benchmark sans paires.")
    identities, groups_by_message, splits_by_group = set(), {}, {}
    for pair in pairs:
        require(isinstance(pair,dict), "Référence de paire invalide.")
        identity = pair.get("pair_id")
        require(isinstance(identity,str) and bool(identity.strip()) and identity not in identities, "Identifiant de référence absent ou répété.")
        identities.add(identity)
        require(isinstance(pair.get("label"),str) and pair["label"] in LABELS and _hash(pair.get("reference_sha256")), "Label ou empreinte de référence invalide.")
        require(isinstance(pair.get("status"),str) and pair["status"] in {"VALIDATED","DRAFT"}, "Statut de référence invalide.")
        human = pair["status"] == "VALIDATED"
        require((human and pair.get("annotation_method") == "HUMAN_REVIEWED" and isinstance(pair.get("annotator_id"),str)
                 and bool(pair["annotator_id"].strip())) or (not human and pair.get("annotation_method") == "AI_PROPOSED"
                 and pair.get("annotator_id") is None), "Une référence validée doit être attribuée à sa revue humaine.")
        require(scope != "HOLDOUT" or human, "Le jeu final contient une référence non validée.")
        group, split, messages = pair.get("group_id"), pair.get("split"), pair.get("source_message_ids")
        require(isinstance(group,str) and bool(group.strip()) and split == scope, "Groupe ou partition incohérent.")
        require(isinstance(messages,list) and len(messages) == 2 and all(type(x) is int for x in messages)
                and messages[0] != messages[1], "Identités de sources invalides.")
        require(splits_by_group.setdefault(group,split) == split, "Un groupe traverse plusieurs partitions.")
        for message_id in messages:
            require(groups_by_message.setdefault(message_id,group) == group, "Une source appartient à plusieurs groupes.")
    return pairs


def _ratio(numerator, denominator):
    return round(numerator / denominator, 6) if denominator else None


def evaluate_matching_predictions(benchmark, predictions):
    pairs = validate_benchmark(benchmark)
    require(isinstance(predictions,dict) and predictions.get("schema_version") == "matching-predictions-v1", "Contrat de prédictions inconnu.")
    require(predictions.get("benchmark_sha256") == canonical_sha256(benchmark), "Prédictions d’un autre benchmark.")
    require(isinstance(predictions.get("policy_id"),str) and bool(predictions["policy_id"].strip()), "Politique de prédiction absente.")
    require(isinstance(predictions.get("mode"),str) and predictions["mode"] in {"PAIRWISE_SINGLE_NEIGHBOR","PIPELINE"}, "Mode de mesure inconnu.")
    records = predictions.get("records")
    require(isinstance(records,list), "Prédictions non listées.")
    references = {pair["pair_id"]:pair for pair in pairs if pair["status"] == "VALIDATED"}
    found, latencies = {}, []
    for record in records:
        require(isinstance(record,dict), "Prédiction invalide.")
        identity = record.get("pair_id")
        require(isinstance(identity,str) and identity in references and identity not in found, "Prédiction inconnue, répétée ou portant sur un brouillon.")
        require(record.get("reference_sha256") == references[identity]["reference_sha256"], "Référence modifiée depuis la prédiction.")
        status = record.get("status")
        require(isinstance(status,str) and status in {"SUCCEEDED","FAILED"}, "Statut de prédiction invalide.")
        if status == "SUCCEEDED":
            decision, review = record.get("decision"), record.get("requires_review")
            require(isinstance(decision,str) and decision in DECISIONS and type(review) is bool, "Décision ou orientation de revue invalide.")
            require(decision != "REVIEW_REQUIRED" or review, "Une abstention exige une revue.")
            require(record.get("target") is None or (isinstance(record["target"],str) and record["target"] in {"left","other"}), "Cible de proposition invalide.")
            require(decision not in {"SAME_EVENT","UPDATE_PROPOSED"} or record.get("target") is not None, "Rapprochement sans cible.")
            require(decision != "NEW_EVENT" or record.get("target") is None, "Fait nouveau avec une cible de rattachement.")
        else:
            require(isinstance(record.get("error_code"),str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}",record["error_code"])
                    and "decision" not in record, "Échec technique incohérent.")
        latency = record.get("latency_ms")
        require(latency is None or (type(latency) in {int,float} and math.isfinite(latency) and latency >= 0), "Latence invalide.")
        if latency is not None:
            latencies.append(latency)
        found[identity] = record
    counts, confusion = Counter(), Counter()
    for identity, reference in references.items():
        label, record = reference["label"], found.get(identity)
        decisive = label != "UNCERTAIN"
        counts["decisive"] += decisive
        counts["uncertain"] += not decisive
        counts["expected_updates"] += label == "UPDATE"
        outcome = "MISSING" if record is None else "ERROR" if record["status"] == "FAILED" else record["decision"]
        confusion[(label,outcome)] += 1
        if outcome in {"MISSING","ERROR"}:
            counts[outcome.lower()] += 1
            continue
        counts["succeeded"] += 1
        counts["review"] += record["requires_review"]
        counts["abstained"] += outcome == "REVIEW_REQUIRED"
        association = outcome in {"SAME_EVENT","UPDATE_PROPOSED"}
        correct_target = record.get("target") == "left"
        correct = outcome == EXPECTED[label] and (not association or correct_target)
        counts["correct_decisive"] += decisive and correct
        counts["correct_uncertain"] += not decisive and outcome == "REVIEW_REQUIRED"
        counts["proposal_associations"] += decisive and association
        valid_link = label in {"SAME_EVENT","UPDATE"} and correct_target
        counts["correct_associations"] += decisive and association and valid_link
        counts["false_proposed_associations"] += decisive and association and not valid_link
        counts["update_proposals"] += decisive and outcome == "UPDATE_PROPOSED"
        counts["correct_updates"] += label == "UPDATE" and outcome == "UPDATE_PROPOSED" and correct_target
        auto = not record["requires_review"]
        counts["automatic_associations"] += decisive and association and auto
        counts["correct_automatic_associations"] += decisive and association and auto and valid_link
        counts["false_automatic_associations"] += decisive and association and auto and not valid_link
        counts["automatic_unresolved"] += not decisive and auto
        counts["automatic_actions"] += auto
    latencies.sort()
    def percentile(p):
        return latencies[max(0,math.ceil(len(latencies)*p)-1)] if latencies else None
    return {"schema_version":"matching-metrics-v1", "status":"CALIBRATION_DIAGNOSTIC" if benchmark["scope"] == "CALIBRATION" else "FINAL_METRICS",
            "scope":benchmark["scope"], "gate_passed":None, "mode":predictions["mode"], "policy_id":predictions["policy_id"],
            "benchmark_sha256":canonical_sha256(benchmark), "predictions_sha256":canonical_sha256(predictions),
            "coverage":{"total_pairs":len(pairs),"validated_pairs":len(references),"excluded_drafts":len(pairs)-len(references),
                        "decisive_pairs":counts["decisive"],"uncertain_pairs":counts["uncertain"],"successful_predictions":counts["succeeded"],
                        "missing_predictions":counts["missing"],"technical_failures":counts["error"],
                        "prediction_coverage":_ratio(counts["succeeded"],len(references))},
            "proposals":{"decision_accuracy":_ratio(counts["correct_decisive"],counts["decisive"]),
                         "association_count":counts["proposal_associations"],"association_precision":_ratio(counts["correct_associations"],counts["proposal_associations"]),
                         "false_associations":counts["false_proposed_associations"],"update_count":counts["update_proposals"],
                         "update_precision":_ratio(counts["correct_updates"],counts["update_proposals"]),
                         "update_recall":_ratio(counts["correct_updates"],counts["expected_updates"]),"abstentions":counts["abstained"]},
            "automation":{"action_count":counts["automatic_actions"],"association_count":counts["automatic_associations"],
                          "precision":_ratio(counts["correct_automatic_associations"],counts["automatic_associations"]),
                          "false_fusions":counts["false_automatic_associations"],
                          "false_fusion_rate":_ratio(counts["false_automatic_associations"],counts["automatic_associations"]),
                          "unresolved_automatic_actions":counts["automatic_unresolved"]},
            "review":{"oriented_cases":counts["review"],"orientation_rate":_ratio(counts["review"],counts["succeeded"]),
                      "denominator":"SUCCESSFUL_PAIR_PREDICTIONS", "uncertain_routed":counts["correct_uncertain"]},
            "accepted_impacts":{"status":"NOT_MEASURED","accuracy":None},
            "latency_ms":{"count":len(latencies),"p50":percentile(.5),"p95":percentile(.95),"max":max(latencies) if latencies else None},
            "confusion":[{"label":label,"outcome":outcome,"count":count} for (label,outcome),count in sorted(confusion.items())]}
