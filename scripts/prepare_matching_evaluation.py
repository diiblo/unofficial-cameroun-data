#!/usr/bin/env python3
"""Préparer un benchmark de calibration privé depuis les paires réellement revues."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from annotation_review import require
from prepare_matching_review import encoded, validate_pairs, write_outputs
from telegram_data.jobs import canonical_sha256
from telegram_data.matching_evaluation import validate_benchmark


def prepare(inputs):
    matching, sources, groups = (json.loads(inputs[key]) for key in ("matching","sources","groups"))
    validate_pairs(matching["pairs"],sources["messages"],allow_human=True)
    hashes = {key+"_sha256":sha256(value).hexdigest() for key,value in inputs.items()}
    require(matching.get("sources_sha256") == hashes["sources_sha256"], "Sources différentes de la revue.")
    require(groups.get("input_sha256",{}).get("matching") == hashes["matching_sha256"] and
            groups.get("input_sha256",{}).get("sources") == hashes["sources_sha256"], "Groupes issus d’autres entrées.")
    require(groups.get("source_export_sha256") == matching.get("source_export_sha256") == sources.get("source_export_sha256"),
            "Provenances d’export différentes.")
    owner, group_splits = {}, {}
    for group in groups["groups"]:
        require(group["group_id"] not in group_splits, "Groupe répété.")
        group_splits[group["group_id"]] = group["split"]
        for message_id in group["message_ids"]:
            require(message_id not in owner, "Publication affectée à plusieurs groupes.")
            owner[message_id] = group["group_id"]
    memberships = {member["message_id"]:member for member in groups["memberships"]}
    require(len(memberships) == len(groups["memberships"]) and set(memberships) == set(owner), "Couverture des groupes incohérente.")
    for source in sources["messages"]:
        member = memberships.get(source["message_id"],{})
        require(member.get("text_sha256") == source["text_sha256"] and member.get("channel_id") == source.get("channel_id") == sources["channel_id"],
                "Identité ou texte d’une source différent du manifeste.")
    references = []
    for pair in matching["pairs"]:
        messages = [pair[side]["message_id"] for side in ("left","right")]
        require(all(message_id in owner for message_id in messages) and owner[messages[0]] == owner[messages[1]],
                "Les deux sources d’une paire doivent appartenir au même groupe.")
        group_id = owner[messages[0]]
        require(group_splits[group_id] == "CALIBRATION" and all(memberships[x]["split"] == "CALIBRATION" for x in messages)
                and pair.get("split") in (None,"CALIBRATION"), "Ce préparateur ne consomme que la calibration.")
        references.append({"pair_id":pair["pair_id"],"label":pair["proposed_label"],"status":pair["status"],
            "annotation_method":pair["annotation_method"],"annotator_id":pair["annotator_id"],"split":"CALIBRATION",
            "group_id":group_id,"source_message_ids":messages,"reference_sha256":canonical_sha256(pair)})
    benchmark = {"schema_version":"matching-benchmark-v1","scope":"CALIBRATION","manifest_status":groups["status"],
                 "criteria_status":"PROPOSED","provenance":hashes,"pairs":references}
    validate_benchmark(benchmark)
    return benchmark


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("matching","sources","groups","output-dir"):
        parser.add_argument("--"+name,type=Path,required=True)
    args = parser.parse_args()
    try:
        paths = {key:getattr(args,key) for key in ("matching","sources","groups")}
        private = Path(__file__).resolve().parents[1]/"data/private"
        require(args.output_dir.resolve().is_relative_to(private.resolve()), "Sortie attendue sous data/private.")
        require(not any(path.resolve().is_relative_to(args.output_dir.resolve()) for path in paths.values()), "Une sortie remplacerait une entrée.")
        benchmark = prepare({key:path.read_bytes() for key,path in paths.items()})
        write_outputs(args.output_dir,{"benchmark.json":encoded(benchmark)})
        print(encoded({"total_pairs":len(benchmark["pairs"]),"validated_pairs":sum(pair["status"] == "VALIDATED" for pair in benchmark["pairs"]),
                       "benchmark_sha256":canonical_sha256(benchmark)}),end="")
    except (ValueError,KeyError,TypeError,OSError):
        parser.error("Préparation impossible : vérifier les contrats, empreintes, groupes et destination privée.")


if __name__ == "__main__":
    main()
