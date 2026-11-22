#!/usr/bin/env python3
"""Préparer les groupes anti-fuite d'un corpus déjà exploré, affecté à la calibration."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

from annotation_review import require, validate_annotations
from prepare_matching_review import Components, encoded, validate_pairs, write_outputs


def digest(value):
    return hashlib.sha256(value).hexdigest()


def validate_assignments(components, assignments):
    members = [member for group in components for member in group]
    expected = set(members)
    require(len(members) == len(expected), "Publication présente dans plusieurs groupes")
    require(set(assignments) == expected, "Couverture des affectations différente des groupes")
    for group in components:
        splits = {assignments[member] for member in group}
        require(splits <= {"CALIBRATION", "HOLDOUT"} and len(splits) == 1,
                "Un groupe lié traverse deux partitions ou porte un statut inconnu")


def prepare(inputs):
    sample = json.loads(inputs["sample"])
    annotations = json.loads(inputs["annotations"])
    sources = json.loads(inputs["sources"])
    matching = json.loads(inputs["matching"])
    validate_annotations(annotations, sample, inputs["sample"])
    validate_pairs(matching["pairs"], sources["messages"], allow_human=True)
    require(matching.get("sources_sha256") == digest(inputs["sources"]), "Empreinte des sources de matching différente")
    require(matching.get("source_export_sha256") == sources.get("source_export_sha256"), "Exports différents")
    channel = sources.get("channel_id")
    require(type(channel) is int, "Identité de canal invalide")
    nodes, edges, union = {}, [], Components()

    def add_source(item, role):
        identity = item.get("message_id")
        require(type(identity) is int and item.get("channel_id") == channel, "Source d'un autre canal ou identité invalide")
        text = item.get("raw_text") or ""
        require(isinstance(text, str) and digest(text.encode()) == item.get("text_sha256"), "Texte ou empreinte de source altéré")
        node = nodes.setdefault(identity, {"message_id": identity, "channel_id": channel, "roles": [],
            "text_sha256": item["text_sha256"], "nonempty_text": bool(text.strip()),
            "extraction_reference": False, "matching_reference_pairs": []})
        require(node["text_sha256"] == item["text_sha256"] and role not in node["roles"],
                "Source dupliquée ou texte contradictoire entre tâches")
        node["roles"].append(role)
        union.find(identity)

    def connect(left, right, reason, reference):
        union.join(left, right)
        edges.append({"left_message_id": left, "right_message_id": right,
                      "reason": reason, "reference": reference})

    for item in sample:
        add_source(item, "EXTRACTION")
    for item in sources["messages"]:
        add_source(item, "MATCHING")
    lookup = {item["sample_id"]: item["message_id"] for item in sample}
    groups = {}
    for record in annotations["records"]:
        identity = lookup[record["sample_id"]]
        annotation = record["annotation"]
        require(annotation.get("split") in (None, "CALIBRATION"), "Corpus exploré déjà déclaré HOLDOUT")
        nodes[identity]["extraction_reference"] = annotation["status"] == "VALIDATED"
        for group in annotation["event_group_ids"]:
            if group in groups and groups[group] != identity:
                connect(groups[group], identity, "DECLARED_EVENT_GROUP", group)
            else:
                groups[group] = identity
    for pair in matching["pairs"]:
        require(pair.get("split") in (None, "CALIBRATION"), "Paire explorée déjà déclarée HOLDOUT")
        left, right = pair["left"]["message_id"], pair["right"]["message_id"]
        connect(left, right, "PAIR_CONTEXT", pair["pair_id"])
        if pair["status"] == "VALIDATED" and pair["proposed_label"] != "UNCERTAIN":
            for identity in (left, right):
                nodes[identity]["matching_reference_pairs"].append(pair["pair_id"])
    identical = {}
    for identity, node in sorted(nodes.items()):
        if node["nonempty_text"]:
            key = node["text_sha256"]
            if key in identical:
                connect(identical[key], identity, "IDENTICAL_NONEMPTY_TEXT", key)
            else:
                identical[key] = identity
    related = json.loads(inputs["related_links"]) if "related_links" in inputs else {"links": []}
    if related["links"]:
        require(related.get("source_export_sha256") == sources["source_export_sha256"], "Liens d'un autre export")
    for link in related["links"]:
        left, right = link.get("left_message_id"), link.get("right_message_id")
        require(type(left) is int and type(right) is int and left != right and (left in nodes or right in nodes),
                "Lien prudent sans ancrage au corpus")
        require(isinstance(link.get("reason"), str) and bool(link["reason"].strip()), "Motif du lien absent")
        for identity in (left, right):
            if identity not in nodes:
                nodes[identity] = {"message_id": identity, "channel_id": channel, "roles": ["RESERVED_RELATED"],
                    "text_sha256": None, "nonempty_text": False, "extraction_reference": False,
                    "matching_reference_pairs": []}
                union.find(identity)
        connect(left, right, "POTENTIAL_RELATED_PUBLICATION", link["reason"])
    buckets = defaultdict(list)
    for identity in sorted(nodes):
        buckets[union.find(identity)].append(identity)
    components = sorted(buckets.values(), key=lambda group: group[0])
    assignments = {identity: "CALIBRATION" for identity in nodes}
    validate_assignments(components, assignments)
    result = []
    for members in components:
        group_id = "group-" + digest(encoded([channel, members]).encode())[:16]
        result.append({"group_id": group_id, "split": "CALIBRATION", "message_ids": members})
    memberships = [dict(node, split="CALIBRATION") for _, node in sorted(nodes.items())]
    summary = {"source_messages": sum(node["text_sha256"] is not None for node in nodes.values()),
               "reserved_related_messages": sum(node["text_sha256"] is None for node in nodes.values()),
               "cross_task_messages": sum(set(node["roles"]) == {"EXTRACTION", "MATCHING"} for node in nodes.values()),
               "partition_groups": len(result), "linked_groups": sum(len(group) > 1 for group in components),
               "extraction_reference_messages": sum(node["extraction_reference"] for node in nodes.values()),
               "matching_reference_pairs": sum(pair["status"] == "VALIDATED" and pair["proposed_label"] != "UNCERTAIN"
                                                for pair in matching["pairs"]),
               "holdout_messages": 0, "edge_reasons": dict(Counter(edge["reason"] for edge in edges))}
    return {"manifest_version": "gate1-evaluation-groups-v1", "status": "NOT_FROZEN",
            "scope": "KNOWN_LINKS_ONLY", "source_export_sha256": sources["source_export_sha256"],
            "input_sha256": {key: digest(value) for key, value in inputs.items()},
            "policy": "Corpus exploré affecté à CALIBRATION. Groupes de partition, sans fusion canonique.",
            "summary": summary, "groups": result, "memberships": memberships, "edges": edges}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("sample", "annotations", "sources", "matching", "output-dir"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--related-links", type=Path)
    args = parser.parse_args()
    try:
        paths = {key: getattr(args, key) for key in ("sample", "annotations", "sources", "matching")}
        if args.related_links:
            paths["related_links"] = args.related_links
        manifest = prepare({key: path.read_bytes() for key, path in paths.items()})
        private = Path(__file__).resolve().parents[1] / "data/private"
        require(args.output_dir.resolve().is_relative_to(private.resolve()), "Sortie attendue sous data/private")
        target = args.output_dir / "groups_manifest.json"
        require(target.resolve() not in {path.resolve() for path in paths.values()}, "Une sortie remplacerait une entrée")
        write_outputs(args.output_dir, {target.name: encoded(manifest)})
        print(encoded(manifest["summary"]), end="")
    except (ValueError, TypeError, KeyError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
