#!/usr/bin/env python3
"""Auditer la couverture validée et sélectionner des pistes privées sans les annoter."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

from annotation_review import TAXONOMY, fenced, require, validate_annotations
from prepare_matching_review import encoded, write_outputs
from profile_telegram_export import export_records, extract_text, sha256_file


PATTERNS = {
    "DISASTER": r"inondations?|[ée]boulements?|glissements? de terrain|temp[êe]tes?",
    "DISAPPEARANCE": r"port[ée]e? disparue?|disparition|introuvable",
    "CIVIL_UNREST": r"manifestations?|[ée]meutes?|gr[èe]ves?",
    "ARMED_CONFLICT": r"Boko Haram|s[ée]paratistes?|embuscades?",
}


def text_hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def coverage(sample_bytes: bytes, dataset: dict) -> dict:
    sample = json.loads(sample_bytes)
    validate_annotations(dataset, sample, sample_bytes)
    sources = {item["sample_id"]: item for item in sample}
    for source in sample:
        require(text_hash(source.get("raw_text") or "") == source["text_sha256"], "Texte source altéré")
    categories, subtypes, regions = Counter(), Counter(), Counter()
    publications, relevant_years, statuses = Counter(), Counter(), Counter()
    multi, relevant, mentions, missing_dates, missing_regions = 0, 0, 0, 0, 0
    groups = Counter()
    for record in dataset["records"]:
        annotation = record["annotation"]
        statuses[annotation["status"]] += 1
        if annotation["status"] != "VALIDATED":
            continue
        source = sources[record["sample_id"]]
        year = str(datetime.fromtimestamp(int(source["date_unixtime"]), timezone.utc).year)
        publications[year] += 1
        events = annotation["events"]
        if events:
            relevant += 1
            relevant_years[year] += 1
        multi += len(events) > 1
        groups.update(annotation["event_group_ids"])
        for event in events:
            mentions += 1
            categories[event["event_type"]] += 1
            subtypes[(event["event_type"], event["event_subtype"])] += 1
            region = event["location"]["region_raw"]
            if region is None:
                missing_regions += 1
            else:
                regions[region] += 1
            missing_dates += event["event_date_raw"] is None
    counts = {name: categories[name] for name in TAXONOMY["event_types"]}
    return {"status_counts": dict(statuses), "validated_messages": sum(publications.values()),
            "relevant_messages": relevant, "event_mentions": mentions, "category_mentions": counts,
            "subtype_mentions": {f"{kind}/{subtype or 'NULL'}": count for (kind, subtype), count in
                                 sorted(subtypes.items(), key=lambda item: (item[0][0], item[0][1] or ""))},
            "missing_categories": [name for name, count in counts.items() if count == 0],
            "missing_subtypes": [f"{kind}/{subtype}" for kind, values in TAXONOMY["event_types"].items()
                                 for subtype in values if not subtypes[(kind, subtype)]],
            "publication_years_utc": dict(sorted(publications.items())),
            "relevant_publication_years_utc": dict(sorted(relevant_years.items())),
            "explicit_region_mentions_raw": dict(sorted(regions.items())),
            "mentions_without_region": missing_regions, "mentions_without_date_expression": missing_dates,
            "multi_event_messages": multi, "declared_groups": len(groups),
            "repeated_declared_groups": sum(count > 1 for count in groups.values())}


def select_candidates(path: Path, quotas: dict, excluded_ids: set, excluded_hashes: set, seed: int = 20261122) -> list:
    """Réservoirs bornés par catégorie/année, rang stable ; mots-clés = pistes uniquement."""
    require(set(quotas) <= set(PATTERNS) and all(type(q) is int and 0 < q <= 10 for q in quotas.values()),
            "Quotas de pistes invalides")
    buckets = defaultdict(list)
    metadata = {}
    with path.open(encoding="utf-8-sig") as stream:
        for kind, value in export_records(stream):
            if kind == "metadata":
                key, item = value
                if key == "id":
                    metadata[key] = item
                continue
            identity = value.get("id")
            if value.get("type") != "message" or identity in excluded_ids:
                continue
            text, shape = extract_text(value)
            if not text or not text.strip():
                continue
            digest = text_hash(text)
            if digest in excluded_hashes:
                continue
            epoch = int(value["date_unixtime"])
            year = str(datetime.fromtimestamp(epoch, timezone.utc).year)
            for category, quota in quotas.items():
                match = re.search(PATTERNS[category], text, flags=re.I)
                if not match:
                    continue
                rank = text_hash(f"{seed}:{category}:{identity}")
                candidate = {"message_id": identity, "published_unixtime": epoch, "date_raw": value.get("date"),
                             "publication_year_utc": year, "raw_text": text, "text_format": shape,
                             "text_sha256": digest, "search_hint": category, "matched_quote": match[0], "rank": rank,
                             "annotation": {"status": "UNANNOTATED", "annotator_id": None,
                                            "is_relevant": None, "events": None, "split": None}}
                bucket = buckets[(category, year)]
                bucket.append(candidate)
                bucket.sort(key=lambda item: (item["rank"], item["message_id"]))
                del bucket[quota:]
    require(type(metadata.get("id")) is int, "Identité de canal absente")
    selected, used_ids, used_hashes = [], set(excluded_ids), set(excluded_hashes)
    for category, quota in quotas.items():
        years = sorted(year for kind, year in buckets if kind == category)
        # Un tour par année avant de reprendre un second élément de cette année.
        candidates = [candidate for index in range(quota) for year in years
                      for candidate in buckets[(category, year)][index:index + 1]]
        count = 0
        for candidate in candidates:
            if candidate["message_id"] in used_ids or candidate["text_sha256"] in used_hashes:
                continue
            used_ids.add(candidate["message_id"])
            used_hashes.add(candidate["text_sha256"])
            selected.append(dict(candidate, channel_id=metadata["id"]))
            count += 1
            if count == quota:
                break
    return selected


def render_candidates(candidates):
    lines = ["# Complément de couverture à annoter", "",
             "Sélection exploratoire, sans annotation ni validation humaine. Les pistes peuvent être "
             "hors périmètre, publicitaires ou désigner un même fait. Ce lot exploré n'est pas un holdout gelé.", ""]
    for item in candidates:
        lines += [f"## message-{item['message_id']}", "",
                  f"Piste : {item['search_hint']} ; publication : {item['date_raw']}.", "",
                  "Mot-clé exact : " + item["matched_quote"], "", fenced(item["raw_text"]), "",
                  "Motif de sélection : " + item.get("selection_reason", "Recherche par mots-clés."), "",
                  "Décision humaine : à renseigner.", ""]
    return "\n".join(lines)


def select_curated(path: Path, selection: dict, excluded_ids: set, excluded_hashes: set) -> list:
    items = selection.get("items")
    require(isinstance(items, list) and bool(items), "Sélection ciblée vide")
    wanted = {}
    for item in items:
        require(isinstance(item, dict), "Entrée ciblée non objet")
        identity = item.get("message_id")
        require(type(identity) is int and identity not in wanted and identity not in excluded_ids,
                "Identifiant ciblé invalide, dupliqué ou déjà sélectionné")
        require(item.get("search_hint") in PATTERNS, "Piste ciblée inconnue")
        require(isinstance(item.get("reason"), str) and bool(item["reason"].strip()), "Motif ciblé absent")
        wanted[identity] = item
    found, channel = {}, None
    with path.open(encoding="utf-8-sig") as stream:
        for kind, value in export_records(stream):
            if kind == "metadata":
                if value[0] == "id":
                    channel = value[1]
                continue
            if value.get("id") not in wanted:
                continue
            identity = value["id"]
            require(identity not in found and value.get("type") == "message", "Source ciblée dupliquée ou sans publication")
            item = wanted[identity]
            text, shape = extract_text(value)
            require(isinstance(text, str) and bool(text.strip()), "Source ciblée sans texte")
            quote = item.get("quote")
            require(isinstance(quote, str) and bool(quote.strip()) and quote in text, "Citation ciblée absente")
            digest = text_hash(text)
            require(digest not in excluded_hashes, "Texte ciblé déjà sélectionné")
            epoch = int(value["date_unixtime"])
            found[identity] = {"message_id": identity, "published_unixtime": epoch, "date_raw": value.get("date"),
                "publication_year_utc": str(datetime.fromtimestamp(epoch, timezone.utc).year),
                "raw_text": text, "text_format": shape, "text_sha256": digest,
                "search_hint": item["search_hint"], "matched_quote": quote, "selection_reason": item["reason"],
                "annotation": {"status": "UNANNOTATED", "annotator_id": None, "is_relevant": None,
                               "events": None, "split": None}}
    require(set(found) == set(wanted) and type(channel) is int, "Source ciblée ou canal absent")
    require(len({item["text_sha256"] for item in found.values()}) == len(found), "Textes ciblés dupliqués")
    return [dict(found[item["message_id"]], channel_id=channel) for item in items]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("sample", "annotations", "matching-sources", "file", "output-dir"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--selection", type=Path, help="Sélection ciblée préparée après lecture des pistes")
    args = parser.parse_args()
    try:
        sample_bytes, annotation_bytes = args.sample.read_bytes(), args.annotations.read_bytes()
        dataset, sample = json.loads(annotation_bytes), json.loads(sample_bytes)
        matching_bytes = args.matching_sources.read_bytes()
        matching = json.loads(matching_bytes)
        export_hash = sha256_file(args.file)
        require(export_hash == matching["source_export_sha256"], "Export différent des sources de matching")
        audit = coverage(sample_bytes, dataset)
        # Objectif exploratoire : étoffer les catégories à moins de trois mentions, pas fixer un seuil de qualité.
        quotas = {kind: (3 if count == 0 else 2) for kind, count in audit["category_mentions"].items()
                  if count < 3 and kind in PATTERNS}
        sources = [*sample, *matching["messages"]]
        if args.selection:
            selection_bytes = args.selection.read_bytes()
            selection = json.loads(selection_bytes)
            require(selection.get("source_export_sha256") == export_hash, "Sélection ciblée issue d’un autre export")
            candidates = select_curated(args.file, selection, {item["message_id"] for item in sources},
                                         {item["text_sha256"] for item in sources})
            audit["curated_selection_sha256"] = hashlib.sha256(selection_bytes).hexdigest()
        else:
            candidates = select_candidates(args.file, quotas, {item["message_id"] for item in sources},
                                           {item["text_sha256"] for item in sources})
        audit.update(source_export_sha256=export_hash, sample_sha256=text_hash(sample_bytes.decode()),
                     annotations_sha256=hashlib.sha256(annotation_bytes).hexdigest(),
                     matching_sources_sha256=hashlib.sha256(matching_bytes).hexdigest(),
                     selection_seed=20261122, requested_hint_quotas=quotas,
                     selected_hints=dict(Counter(item["search_hint"] for item in candidates)))
        outputs = {"coverage.json": encoded(audit), "coverage_candidates.json": encoded(candidates),
                   "COMPLEMENT_A_ANNOTER.md": render_candidates(candidates)}
        private = Path(__file__).resolve().parents[1] / "data/private"
        require(args.output_dir.resolve().is_relative_to(private.resolve()), "Sortie attendue sous data/private")
        inputs = {path.resolve() for path in (args.file, args.sample, args.annotations, args.matching_sources)}
        if args.selection:
            inputs.add(args.selection.resolve())
        require(all((args.output_dir / name).resolve() not in inputs for name in outputs), "Sortie remplaçant une entrée")
        write_outputs(args.output_dir, outputs)
        print(encoded(audit), end="")
    except (ValueError, KeyError, TypeError, OSError, OverflowError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
