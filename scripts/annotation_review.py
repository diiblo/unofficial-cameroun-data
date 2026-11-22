#!/usr/bin/env python3
"""Contrôle technique et dossier local de revue des annotations du Gate 1.

Ne classe pas les messages, ne modifie pas les annotations et ne prononce
aucune validation humaine. Le rapport contient les textes sources privés.
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
TAXONOMY = json.loads((ROOT / "taxonomy/v3.json").read_text(encoding="utf-8"))
REVIEW_LABELS = json.loads((ROOT / "taxonomy/review_labels_v1.json").read_text(encoding="utf-8"))["labels"]
IMPACT_FIELDS = {"death_count", "injured_count", "missing_count", "displaced_count",
                 "arrested_count", "kidnapped_count", "rescued_count"}
LOCATION_FIELDS = {"country_raw", "region_raw", "city_raw", "district_raw",
                   "neighborhood_raw", "locality_raw"}
EVENT_FIELDS = {"event_type", "event_subtype", "event_date_raw", "event_time_raw",
                "location", "impact", "context_tags", "weapon_raw", "factual_summary", "evidence"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_event(event: dict, text: str, context: str):
    require(isinstance(event, dict) and set(event) == EVENT_FIELDS,
            f"{context}: champs d’événement incorrects")
    event_type = event["event_type"]
    require(isinstance(event_type, str) and event_type in TAXONOMY["event_types"],
            f"{context}: type hors taxonomie")
    subtype = event["event_subtype"]
    require(subtype is None or (isinstance(subtype, str)
            and subtype in TAXONOMY["event_types"][event_type]), f"{context}: sous-type incompatible")
    critical = {"event_type"}
    if subtype is not None:
        critical.add("event_subtype")
    for field in ("event_date_raw", "event_time_raw", "weapon_raw"):
        value = event[field]
        require(value is None or (isinstance(value, str) and value.strip()),
                f"{context}: {field} doit être texte ou null")
        if value is not None:
            critical.add(field)
    for object_name, expected in (("location", LOCATION_FIELDS), ("impact", IMPACT_FIELDS)):
        values = event[object_name]
        require(isinstance(values, dict) and set(values) == expected,
                f"{context}: champs {object_name} incorrects")
        for key, value in values.items():
            if object_name == "impact":
                valid = value is None or (type(value) is int and value >= 0)
            else:
                valid = value is None or (isinstance(value, str) and bool(value.strip()))
            require(valid, f"{context}: valeur {object_name}.{key} invalide")
            if value is not None:
                critical.add(f"{object_name}.{key}")
    tags = event["context_tags"]
    require(isinstance(tags, list) and all(isinstance(tag, str)
            and tag in TAXONOMY["context_tags"] for tag in tags), f"{context}: tags invalides")
    if tags:
        critical.add("context_tags")
    require(isinstance(event["factual_summary"], str) and bool(event["factual_summary"].strip()),
            f"{context}: résumé absent")
    allowed = EVENT_FIELDS - {"location", "impact", "evidence"}
    allowed |= {f"location.{key}" for key in LOCATION_FIELDS}
    allowed |= {f"impact.{key}" for key in IMPACT_FIELDS}
    evidence = event["evidence"]
    require(isinstance(evidence, list), f"{context}: preuves non listées")
    supported = set()
    for proof in evidence:
        require(isinstance(proof, dict) and set(proof) == {"field", "quote"},
                f"{context}: structure de preuve incorrecte")
        field, quote = proof["field"], proof["quote"]
        require(isinstance(field, str) and field in allowed, f"{context}: chemin de preuve inconnu")
        require(isinstance(quote, str) and bool(quote.strip()) and quote in text,
                f"{context}: citation absente du texte source")
        supported.add(field)
    require(critical <= supported,
            f"{context}: champs sans preuve {', '.join(sorted(critical - supported))}")


def validate_annotations(dataset: dict, sample: list[dict], source_bytes: bytes) -> dict:
    require(isinstance(dataset, dict), "Objet de jeu attendu")
    require(dataset.get("source_sample_sha256") == hashlib.sha256(source_bytes).hexdigest(),
            "Empreinte de l’échantillon différente")
    require(isinstance(sample, list) and all(isinstance(item, dict) for item in sample),
            "Échantillon invalide")
    sources = {item["sample_id"]: item for item in sample}
    require(len(sources) == len(sample), "Identifiants source dupliqués")
    records = dataset.get("records")
    require(isinstance(records, list), "Annotations non listées")
    seen, groups = set(), {}
    summary = Counter()
    for record in records:
        require(isinstance(record, dict), "Annotation non objet")
        sample_id = record.get("sample_id")
        require(isinstance(sample_id, str) and sample_id in sources and sample_id not in seen,
                "Référence de source absente ou dupliquée")
        seen.add(sample_id)
        source = sources[sample_id]
        require(record.get("text_sha256") == source.get("text_sha256"),
                f"{sample_id}: empreinte de texte différente")
        annotation = record.get("annotation")
        require(isinstance(annotation, dict), f"{sample_id}: annotation absente")
        status = annotation.get("status")
        require(status in ("DRAFT", "VALIDATED"), f"{sample_id}: statut invalide")
        if status == "VALIDATED":
            require(annotation.get("annotation_method") == "HUMAN_REVIEWED"
                    and isinstance(annotation.get("annotator_id"), str)
                    and bool(annotation["annotator_id"].strip()),
                    f"{sample_id}: validation humaine non attribuée")
        else:
            require(annotation.get("annotation_method") == "AI_PROPOSED"
                    and annotation.get("annotator_id") is None,
                    f"{sample_id}: un brouillon IA ne constitue pas une revue humaine")
        notes = annotation.get("notes")
        flags = annotation.get("review_flags")
        require(isinstance(notes, str) and bool(notes.strip()), f"{sample_id}: motif absent")
        require(isinstance(flags, list) and all(isinstance(flag, str) and flag for flag in flags),
                f"{sample_id}: motifs de revue invalides")
        relevant, events = annotation.get("is_relevant"), annotation.get("events")
        group_ids = annotation.get("event_group_ids")
        require(isinstance(group_ids, list), f"{sample_id}: groupes non listés")
        split = annotation.get("split")
        labels = annotation.get("review_labels", [])
        require(isinstance(labels, list), f"{sample_id}: étiquettes de revue non listées")
        for label in labels:
            require(isinstance(label, dict) and set(label) == {"event_index", "label", "quote"},
                    f"{sample_id}: étiquette de revue invalide")
            require(type(label["event_index"]) is int and isinstance(events, list)
                    and 0 <= label["event_index"] < len(events), f"{sample_id}: cible de revue invalide")
            require(isinstance(label["label"], str) and label["label"] in REVIEW_LABELS,
                    f"{sample_id}: étiquette de revue inconnue")
            require(isinstance(label["quote"], str) and bool(label["quote"].strip())
                    and label["quote"] in (source.get("raw_text") or ""),
                    f"{sample_id}: citation de revue absente")
        require(split is None or split in ("CALIBRATION", "HOLDOUT"), f"{sample_id}: partition invalide")
        if relevant is None:
            require(status == "DRAFT" and events is None and not group_ids and bool(flags),
                    f"{sample_id}: cas à arbitrer mal décrit")
            summary["unresolved"] += 1
        else:
            require(type(relevant) is bool and isinstance(events, list)
                    and bool(events) == relevant, f"{sample_id}: pertinence incohérente")
            require(len(group_ids) == len(events)
                    and all(isinstance(group, str) and group for group in group_ids),
                    f"{sample_id}: groupes incohérents avec les événements")
            for ordinal, event in enumerate(events):
                validate_event(event, source.get("raw_text") or "", f"{sample_id}/{ordinal}")
            for group in group_ids:
                if split:
                    require(group not in groups or groups[group] == split,
                            f"{sample_id}: même fait dans deux partitions")
                    groups[group] = split
            summary["relevant" if relevant else "not_relevant"] += 1
            summary["events"] += len(events)
        summary[status.lower()] += 1
        summary["records"] += 1
    require(seen == set(sources), "Couverture incomplète de l’échantillon")
    return dict(summary)


def fenced(value: str, language: str = "") -> str:
    width = max([3, *(len(match.group()) + 1 for match in re.finditer(r"`+", value))])
    fence = "`" * width
    return f"{fence}{language}\n{value}\n{fence}"


def render_review(dataset: dict, sample: list[dict], summary: dict) -> str:
    sources = {item["sample_id"]: item for item in sample}
    lines = ["# Annotations proposées à revoir", "",
             "Ce dossier local contient des textes sources. Les propositions IA sont des brouillons ; "
             "le contrôle technique ne constitue pas une validation métier ou humaine.", "",
             f"Messages : {summary['records']}. Propositions pertinentes : {summary.get('relevant', 0)}. "
             f"Sans fait proposé : {summary.get('not_relevant', 0)}. À arbitrer : {summary.get('unresolved', 0)}. "
             f"Événements proposés : {summary.get('events', 0)}. Validations humaines : {summary.get('validated', 0)}.", "",
             "Les cas à arbitrer conservent is_relevant=null et events=null. Les groupes de faits sont "
             "provisoires ; aucune partition d’évaluation n’est encore attribuée.", ""]
    for record in dataset["records"]:
        source = sources[record["sample_id"]]
        lines += [f"## {record['sample_id']}", "",
                  f"Publication : {source.get('date_raw')}. Format : {source.get('stratum')}.", "",
                  "Texte source", "", fenced(source.get("raw_text") or "[Aucun texte]"), "",
                  "Annotation proposée", "",
                  fenced(json.dumps(record["annotation"], ensure_ascii=False, indent=2), "json"), ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", type=Path, required=True)
    parser.add_argument("--annotations", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    try:
        source_bytes = args.sample.read_bytes()
        sample = json.loads(source_bytes)
        dataset = json.loads(args.annotations.read_bytes())
        summary = validate_annotations(dataset, sample, source_bytes)
        if args.report:
            content = render_review(dataset, sample, summary)
            require(args.report.resolve() not in {args.sample.resolve(), args.annotations.resolve()},
                    "Le rapport ne peut pas remplacer une entrée")
            require(not args.report.exists() or args.report.read_text(encoding="utf-8") == content,
                    "Rapport existant différent : choisir un nouveau chemin")
            if not args.report.exists():
                args.report.parent.mkdir(parents=True, exist_ok=True)
                args.report.write_text(content, encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    except (ValueError, KeyError, TypeError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
