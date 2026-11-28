#!/usr/bin/env python3
"""Intégrer un complément relu sans remplacer les versions ni les commentaires humains."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
import re

from annotation_review import require, render_review, validate_annotations
from apply_human_review import fenced_blocks
from audit_annotation_coverage import coverage, text_hash
from prepare_matching_review import encoded, write_outputs


def comments_from_report(report, candidates):
    headings = list(re.finditer(r"(?m)^## message-(\d+)\s*$", report))
    require(len(headings) == len(candidates), "Couverture du rapport différente")
    comments = {}
    for index, (heading, candidate) in enumerate(zip(headings, candidates)):
        identity = candidate["message_id"]
        require(int(heading[1]) == identity and identity not in comments, "Identité de fiche différente ou dupliquée")
        end = headings[index + 1].start() if index + 1 < len(headings) else len(report)
        blocks, outside = fenced_blocks(report[heading.end():end])
        require(blocks == [("", candidate["raw_text"])], f"{identity}: texte source du rapport modifié")
        decisions = re.findall(r"(?m)^Décision humaine\s*:\s*(.*)$", outside)
        require(len(decisions) == 1 and bool(decisions[0].strip()) and decisions[0].strip() != "à renseigner.",
                f"{identity}: réponse humaine absente ou ambiguë")
        comments[identity] = decisions[0].strip()
    return comments


def integrate(inputs, plan):
    require(plan.get("input_sha256") == {key: hashlib.sha256(value).hexdigest() for key, value in inputs.items()},
            "Empreintes des entrées différentes")
    actor = plan.get("reviewer")
    require(isinstance(actor, str) and bool(actor.strip()), "Relecteur absent")
    sample = json.loads(inputs["sample"])
    base = json.loads(inputs["annotations"])
    validate_annotations(base, sample, inputs["sample"])
    candidates = json.loads(inputs["candidates"])
    comments = comments_from_report(inputs["report"].decode(), candidates)
    require(isinstance(plan.get("decisions"), list), "Décisions absentes")
    decisions = {}
    for item in plan["decisions"]:
        identity = item.get("message_id")
        require(type(identity) is int and identity in comments and identity not in decisions,
                "Décision inconnue ou dupliquée")
        require(item.get("comment") == comments[identity], "Commentaire différent de la décision enregistrée")
        decisions[identity] = item
    require(set(decisions) == set(comments), "Décisions incomplètes")
    sample, merged = copy.deepcopy(sample), copy.deepcopy(base)
    seen_ids = {item["sample_id"] for item in sample}
    hashes = {item["text_sha256"] for item in sample}
    for candidate in candidates:
        identity = candidate["message_id"]
        sample_id = f"message-{identity}"
        digest = text_hash(candidate["raw_text"])
        require(sample_id not in seen_ids and digest not in hashes, "Source du complément déjà présente")
        require(digest == candidate["text_sha256"], "Source du complément altérée")
        seen_ids.add(sample_id)
        hashes.add(digest)
        sample.append({"sample_id": sample_id, "message_id": identity, "channel_id": candidate["channel_id"],
                       "raw_text": candidate["raw_text"], "text_sha256": digest,
                       "date_raw": candidate["date_raw"], "date_unixtime": str(candidate["published_unixtime"]),
                       "stratum": "coverage_complement", "text_format": candidate["text_format"]})
        decision = decisions[identity]
        annotation = copy.deepcopy(decision["annotation"])
        if annotation.get("status") == "VALIDATED":
            require(annotation.get("annotator_id") == actor, "Validation attribuée à un autre relecteur")
        merged["records"].append({"sample_id": sample_id, "text_sha256": digest, "annotation": annotation,
                                  "human_review": {"reviewer": actor, "comment": comments[identity],
                                                   "resolution": decision["resolution"]}})
    sample_bytes = encoded(sample).encode()
    merged.update(dataset_version="gate1-extraction-coverage-review-v1", status="PARTIALLY_HUMAN_REVIEWED",
                  source_sample_sha256=hashlib.sha256(sample_bytes).hexdigest(),
                  coverage_review_provenance={"input_sha256": plan["input_sha256"],
                    "plan_sha256": hashlib.sha256(encoded(plan).encode()).hexdigest(), "reviewer": actor})
    summary = validate_annotations(merged, sample, sample_bytes)
    if summary.get("validated", 0) == summary["records"]:
        merged["status"] = "HUMAN_REVIEWED"
    audit = coverage(sample_bytes, merged)
    return sample, merged, summary, audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("sample", "annotations", "candidates", "report", "plan", "output-dir"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    try:
        inputs = {key: getattr(args, key).read_bytes() for key in ("sample", "annotations", "candidates", "report")}
        plan = json.loads(args.plan.read_bytes())
        sample, merged, summary, audit = integrate(inputs, plan)
        private = Path(__file__).resolve().parents[1] / "data/private"
        require(args.output_dir.resolve().is_relative_to(private.resolve()), "Sortie attendue sous data/private")
        files = {"extraction_sample.json": encoded(sample), "extraction_review.json": encoded(merged),
                 "coverage.json": encoded(audit), "ANNOTATIONS_INTEGREES.md": render_review(merged, sample, summary)}
        entries = {getattr(args, key).resolve() for key in ("sample", "annotations", "candidates", "report", "plan")}
        require(all((args.output_dir / name).resolve() not in entries for name in files), "Sortie remplaçant une entrée")
        write_outputs(args.output_dir, files)
        print(json.dumps({"annotations": summary, "coverage": audit}, ensure_ascii=False, sort_keys=True))
    except (ValueError, KeyError, TypeError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
