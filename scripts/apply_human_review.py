#!/usr/bin/env python3
"""Appliquer un relevé explicite de décisions humaines dans une nouvelle version privée.

Les commentaires Markdown sont conservés avec leurs empreintes. Leur sens est
transcrit dans un plan de décisions relu ; aucun label n'est déduit d'un silence.
"""

from __future__ import annotations

import argparse
import copy
from datetime import date
import hashlib
import json
from pathlib import Path
import re

from annotation_review import require, render_review as render_annotations, validate_annotations
from prepare_matching_review import LABELS, encoded, render_review as render_pairs, validate_pairs, write_outputs


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def fenced_blocks(section: str) -> tuple[list[tuple[str, str]], str]:
    """Lire les clôtures de longueur variable produites par les rapports du projet."""
    blocks, outside, content = [], [], []
    fence = language = None
    for line in section.splitlines(keepends=True):
        if fence is None:
            opening = re.fullmatch(r"(`{3,})(\w*)\n?", line)
            if opening:
                fence, language = opening.groups()
                content = []
            else:
                outside.append(line)
        elif line.rstrip("\r\n") == fence:
            value = "".join(content)
            blocks.append((language, value.removesuffix("\n")))
            fence = language = None
        else:
            content.append(line)
    require(fence is None, "Bloc Markdown non fermé")
    return blocks, "".join(outside)


def extraction_comments(report: str, sample: list, dataset: dict) -> dict:
    headings = list(re.finditer(r"(?m)^## message-(\d*)\s*$", report))
    records = dataset["records"]
    require(len(headings) == len(records), "Nombre de fiches de revue différent")
    sources = {item["sample_id"]: item for item in sample}
    result = {}
    for index, (heading, record) in enumerate(zip(headings, records)):
        sample_id = record["sample_id"]
        expected_id = sample_id.removeprefix("message-")
        require(heading[1] in ("", expected_id), f"{sample_id}: titre déplacé ou identifiant différent")
        end = headings[index + 1].start() if index + 1 < len(headings) else len(report)
        blocks, _ = fenced_blocks(report[heading.end():end])
        require(len(blocks) == 2 and blocks[0][0] == "" and blocks[1][0] == "json",
                f"{sample_id}: blocs de source/annotation inattendus")
        require(blocks[0][1] == (sources[sample_id].get("raw_text") or "[Aucun texte]"),
                f"{sample_id}: texte source du rapport modifié")
        require(json.loads(blocks[1][1]) == record["annotation"],
                f"{sample_id}: annotation intégrée au rapport modifiée")
        # Seule la zone après la proposition peut contenir une décision humaine.
        section = report[heading.end():end]
        closing = list(re.finditer(r"(?m)^`{3,}\s*$", section))[-1]
        comment = section[closing.end():].strip()
        identity = re.match(r"-\s*\*{0,2}(\d+)\*{0,2}\s*[:;/]\s*\S", comment)
        issues = []
        if not comment:
            issues.append("missing_comment")
        elif identity is None or identity[1] != expected_id:
            issues.append("comment_id_mismatch")
        result[sample_id] = {"comment": comment, "issues": issues,
                             "heading_recovered": heading[1] == ""}
    return result


def pair_comments(report: str, pairs: list, sources: dict) -> dict:
    headings = list(re.finditer(r"(?m)^## (match-\d+) [A-Z_]+\s*$", report))
    require(len(headings) == len(pairs), "Nombre de paires de revue différent")
    messages = {item["message_id"]: item for item in sources["messages"]}
    result = {}
    for index, (heading, pair) in enumerate(zip(headings, pairs)):
        pair_id = pair["pair_id"]
        require(heading[1] == pair_id, f"{pair_id}: titre de paire déplacé")
        end = headings[index + 1].start() if index + 1 < len(headings) else len(report)
        section = report[heading.end():end]
        for side in ("left", "right"):
            target = pair[side]
            marker = f"### {side} message {target['message_id']}\n"
            require(section.count(marker) == 1, f"{pair_id}: identité {side} différente")
            side_section = section.split(marker, 1)[1].split("### right message ", 1)[0]
            blocks, _ = fenced_blocks(side_section)
            require(len(blocks) >= 2 and blocks[0] == ("", target["event_focus"])
                    and blocks[1] == ("", messages[target["message_id"]]["raw_text"]),
                    f"{pair_id}: cible ou texte source du rapport modifié")
        # Le titre de la fiche est une proposition IA, jamais une validation.
        _, outside = fenced_blocks(section)
        labels = re.findall(r"(?mi)^\*\*(\d+)\s*:\s*([A-Z_]+)\*\*\s*$", outside)
        require(len(labels) <= 1, f"{pair_id}: plusieurs décisions explicites")
        label = None
        if labels:
            number, label = labels[0]
            require(int(number) == int(pair_id.removeprefix("match-")) and label.upper() in LABELS,
                    f"{pair_id}: décision explicite invalide")
            label = label.upper()
        result[pair_id] = {"explicit_label": label}
    return result


def decision_map(items: list, expected: set[str], key: str) -> dict:
    require(isinstance(items, list), "Décisions non listées")
    result = {}
    for item in items:
        require(isinstance(item, dict), "Décision non objet")
        identity = item.get(key)
        require(isinstance(identity, str) and identity in expected and identity not in result,
                "Référence de décision absente, inconnue ou dupliquée")
        require(item.get("action") in {"CONFIRM", "CORRECT", "EXCLUDE", "RELABEL", "PENDING"}, "Action inconnue")
        require(isinstance(item.get("reason"), str) and bool(item["reason"].strip()), "Motif de décision absent")
        result[identity] = item
    require(set(result) == expected, "Couverture des décisions incomplète")
    return result


def apply_review(inputs: dict[str, bytes], plan: dict) -> tuple[dict, dict, dict]:
    require(plan.get("input_sha256") == {key: digest(value) for key, value in inputs.items()},
            "Empreintes des entrées de revue différentes")
    actor = plan.get("reviewer")
    require(isinstance(actor, str) and bool(actor.strip()), "Relecteur humain absent")
    date.fromisoformat(plan["reviewed_on"])
    version = plan.get("version", "v1")
    require(isinstance(version, str) and re.fullmatch(r"v[1-9][0-9]*", version), "Version de revue invalide")
    sample = json.loads(inputs["sample"])
    annotations = json.loads(inputs["annotations"])
    matching = json.loads(inputs["matching"])
    sources = json.loads(inputs["sources"])
    validate_annotations(annotations, sample, inputs["sample"])
    validate_pairs(matching["pairs"], sources["messages"])
    require(matching["source_export_sha256"] == sources["source_export_sha256"], "Exports de sources différents")
    annotation_notes = extraction_comments(inputs["annotation_report"].decode(), sample, annotations)
    pair_notes = pair_comments(inputs["pair_report"].decode(), matching["pairs"], sources)
    extraction = decision_map(plan["extraction"], set(annotation_notes), "sample_id")
    comparisons = decision_map(plan["matching"], set(pair_notes), "pair_id")
    annotations, matching = copy.deepcopy(annotations), copy.deepcopy(matching)
    ledger = {"reviewer": actor, "reviewed_on": plan["reviewed_on"], "input_sha256": plan["input_sha256"],
              "plan_sha256": digest(encoded(plan).encode()), "extraction": [], "matching": []}
    for record in annotations["records"]:
        identity, annotation = record["sample_id"], record["annotation"]
        decision, note = extraction[identity], annotation_notes[identity]
        action = decision["action"]
        require(action in {"CONFIRM", "CORRECT", "EXCLUDE", "PENDING"}, f"{identity}: action d’extraction invalide")
        if action != "PENDING":
            confirmation = decision.get("conversation_confirmation")
            require(not note["issues"] or (isinstance(confirmation, str) and bool(confirmation.strip())),
                    f"{identity}: commentaire absent ou mal attribué")
            if action == "CORRECT":
                patch = decision.get("annotation_patch")
                require(isinstance(patch, dict) and bool(patch) and set(patch) <= {
                    "is_relevant", "events", "event_group_ids", "review_labels", "notes"},
                    f"{identity}: correction d’annotation invalide")
                annotation.update(copy.deepcopy(patch))
            if action == "EXCLUDE":
                annotation.update(is_relevant=False, events=[], event_group_ids=[])
            require(annotation["is_relevant"] is not None, f"{identity}: annotation encore indéterminée")
            annotation.update(status="VALIDATED", annotation_method="HUMAN_REVIEWED", annotator_id=actor)
            annotation["review_flags"] = [flag for flag in annotation["review_flags"] if flag != "human_review_required"]
            annotation["notes"] += " Revue humaine : " + decision["reason"]
        ledger["extraction"].append(dict(decision, **note, applied=action != "PENDING"))
    for pair in matching["pairs"]:
        identity = pair["pair_id"]
        decision, note = comparisons[identity], pair_notes[identity]
        action = decision["action"]
        require(action in {"CONFIRM", "RELABEL", "PENDING"}, f"{identity}: action de paire invalide")
        requested = decision.get("requested_label")
        if note["explicit_label"]:
            require(requested == note["explicit_label"], f"{identity}: label différent du commentaire humain")
        if action != "PENDING":
            require(requested in LABELS, f"{identity}: décision de label absente")
            require(decision.get("origin") in {"REPORT", "CONVERSATION"}, f"{identity}: origine de décision absente")
            if decision["origin"] == "REPORT":
                require(note["explicit_label"] == requested, f"{identity}: label explicite absent du rapport")
            if action == "CONFIRM":
                require(requested == pair["proposed_label"], f"{identity}: confirmation différente du label")
            pair.update(proposed_label=requested, status="VALIDATED", annotation_method="HUMAN_REVIEWED",
                        annotator_id=actor, reason=decision["reason"])
            pair["changes"] = copy.deepcopy(decision.get("changes", pair["changes"]))
            if "review_flags" in decision:
                pair["review_flags"] = copy.deepcopy(decision["review_flags"])
            pair["review_flags"] = [flag for flag in pair["review_flags"] if flag != "human_review_required"]
        ledger["matching"].append(dict(decision, **note, applied=action != "PENDING"))
    annotations.update(dataset_version=f"gate1-extraction-human-review-{version}", status="PARTIALLY_HUMAN_REVIEWED")
    matching.update(dataset_version=f"gate1-matching-human-review-{version}", status="PARTIALLY_HUMAN_REVIEWED",
                    sources_sha256=digest(inputs["sources"]))
    annotation_summary = validate_annotations(annotations, sample, inputs["sample"])
    if annotation_summary.get("validated", 0) == annotation_summary["records"]:
        annotations["status"] = "HUMAN_REVIEWED"
    pair_summary = validate_pairs(matching["pairs"], sources["messages"], allow_human=True)
    if pair_summary.get("human_validations", 0) == pair_summary["pairs"]:
        matching["status"] = "HUMAN_REVIEWED"
    matching["technical_summary"] = pair_summary
    ledger["summary"] = {"extraction": annotation_summary, "matching": pair_summary,
                         "pending_extraction": sum(not item["applied"] for item in ledger["extraction"]),
                         "pending_matching": sum(not item["applied"] for item in ledger["matching"])}
    for dataset in (annotations, matching):
        dataset["review_provenance"] = {key: ledger[key] for key in ("reviewer", "reviewed_on", "input_sha256", "plan_sha256")}
    return annotations, matching, ledger


def render_pending(ledger: dict) -> str:
    lines = ["# Décisions de revue à préciser", "",
             f"Relecteur : {ledger['reviewer']}. Revue : {ledger['reviewed_on']}.", "",
             "Les commentaires originaux sont conservés dans le registre JSON. "
             "Une décision en attente n'est pas une validation des champs proposés.", "",
             "## Extraction", ""]
    for item in ledger["extraction"]:
        if not item["applied"]:
            lines += [f"### {item['sample_id']}", "", item["reason"], "",
                      "Commentaire : " + (item["comment"] or "[Aucun commentaire]"), ""]
    lines += ["## Rapprochement : décisions explicites à étayer", ""]
    unmarked = []
    for item in ledger["matching"]:
        if not item["applied"]:
            if item.get("requested_label"):
                lines += [f"### {item['pair_id']} — {item['requested_label']}", "", item["reason"], ""]
            else:
                unmarked.append(item["pair_id"])
    lines += ["## Paires sans validation explicite", "", ", ".join(unmarked) or "Aucune", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("sample", "annotations", "matching", "sources", "annotation-report", "pair-report", "plan", "output-dir"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    try:
        inputs = {key: getattr(args, key).read_bytes() for key in
                  ("sample", "annotations", "matching", "sources", "annotation_report", "pair_report")}
        plan = json.loads(args.plan.read_bytes())
        output = args.output_dir.resolve()
        private = Path(__file__).resolve().parents[1] / "data/private"
        require(output.is_relative_to(private.resolve()), "La sortie doit rester sous data/private")
        annotations, matching, ledger = apply_review(inputs, plan)
        version = plan.get("version", "v1")
        files = {f"extraction_review_{version}.json": encoded(annotations), f"matching_review_{version}.json": encoded(matching),
                 f"review_ledger_{version}.json": encoded(ledger),
                 "DECISIONS_A_PRECISER.md": render_pending(ledger),
                 "ANNOTATIONS_REVUES.md": render_annotations(annotations, json.loads(inputs["sample"]), ledger["summary"]["extraction"]),
                 "PAIRES_REVUES.md": render_pairs(matching, json.loads(inputs["sources"]))}
        input_paths = {getattr(args, key).resolve() for key in
                       ("sample", "annotations", "matching", "sources", "annotation_report", "pair_report", "plan")}
        require(all((output / name).resolve() not in input_paths for name in files), "Une sortie remplacerait une entrée")
        write_outputs(output, files)
        print(json.dumps(ledger["summary"], ensure_ascii=False, sort_keys=True))
    except (ValueError, TypeError, KeyError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
