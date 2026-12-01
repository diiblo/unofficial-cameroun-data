#!/usr/bin/env python3
"""Contrôler et geler en aveugle les annotations humaines du lot réservé HOLDOUT (Gate 1).

N’affiche JAMAIS de texte source, d’identifiant de message, de citation ni de note humaine :
seuls des compteurs agrégés sont imprimés afin de préserver l’étanchéité du HOLDOUT.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

from annotation_review import require, validate_event
from apply_human_review import fenced_blocks
from prepare_matching_review import encoded, write_outputs


PLACEHOLDER_RE = re.compile(r"^\s*Décision humaine\s*:\s*à renseigner\.?\s*$", re.IGNORECASE)
PREFIX_RE = re.compile(r"^\s*Décision humaine\s*:\s*", re.IGNORECASE)


def parse_holdout_markdown(report: str, reserved_sources: list[dict], *, annotator_id: str | None = None) -> tuple[dict, list[dict], list[dict]]:
    """Analyse en aveugle ANNOTATION_INDEPENDANTE.md contre reserved_sources.json."""
    headings = list(re.finditer(r"(?m)^## message-(\d+)\s*$", report))
    require(len(headings) == len(reserved_sources), "Nombre de fiches différent de reserved_sources.json.")

    sources_by_id = {int(item["message_id"]): item for item in reserved_sources}
    require(len(sources_by_id) == len(reserved_sources), "Identifiants dupliqués dans reserved_sources.json.")

    summary = {
        "total_candidates": len(reserved_sources),
        "unchanged_placeholder": 0,
        "filled_decisions": 0,
        "valid_json_decisions": 0,
        "free_text_or_invalid_json_decisions": 0,
        "schema_invalid_decisions": 0,
        "relevant_count": 0,
        "irrelevant_count": 0,
        "validated_events": 0,
        "ready_to_freeze": False,
    }
    sample_out: list[dict] = []
    records_out: list[dict] = []

    for index, heading in enumerate(headings):
        mid = int(heading.group(1))
        require(mid in sources_by_id, "Identifiant absent de reserved_sources.json.")
        source = sources_by_id[mid]
        end = headings[index + 1].start() if index + 1 < len(headings) else len(report)
        section = report[heading.end():end]
        blocks, _ = fenced_blocks(section)
        require(len(blocks) >= 1 and blocks[0][0] == "", "Bloc texte source absent ou altéré.")
        raw_text = source.get("raw_text") or ""
        require(blocks[0][1] == raw_text, "Texte source modifié dans le fichier markdown.")
        if raw_text:
            require(
                hashlib.sha256(raw_text.encode("utf-8")).hexdigest() == source.get("text_sha256"),
                "Empreinte text_sha256 incohérente.",
            )

        # Zone de décision humaine : après le premier bloc fenced (le texte source)
        first_fence_open = re.search(r"(?m)^(`{3,}).*$", section)
        require(first_fence_open is not None, "Délimiteur source introuvable.")
        fence_ticks = first_fence_open.group(1)
        close_match = re.search(rf"(?m)^{re.escape(fence_ticks)}\s*$", section[first_fence_open.end():])
        require(close_match is not None, "Fermeture du bloc source introuvable.")
        decision_zone = section[first_fence_open.end() + close_match.end():].strip()

        if not decision_zone or PLACEHOLDER_RE.match(decision_zone):
            summary["unchanged_placeholder"] += 1
            continue

        summary["filled_decisions"] += 1
        decision_blocks, _ = fenced_blocks(decision_zone)
        json_candidate = None
        if decision_blocks and decision_blocks[-1][0] in ("json", ""):
            json_candidate = decision_blocks[-1][1].strip()
        else:
            stripped = PREFIX_RE.sub("", decision_zone).strip()
            if stripped.startswith("{") and stripped.endswith("}"):
                json_candidate = stripped

        if json_candidate is None:
            summary["free_text_or_invalid_json_decisions"] += 1
            continue

        try:
            parsed = json.loads(json_candidate)
        except ValueError:
            summary["free_text_or_invalid_json_decisions"] += 1
            continue

        if (
            not isinstance(parsed, dict)
            or not isinstance(parsed.get("is_relevant"), bool)
            or not isinstance(parsed.get("events"), list)
            or bool(parsed["events"]) != parsed["is_relevant"]
        ):
            summary["schema_invalid_decisions"] += 1
            continue

        try:
            for ev_idx, ev in enumerate(parsed["events"]):
                validate_event(ev, raw_text, f"candidate[{index}].events[{ev_idx}]")
        except ValueError:
            summary["schema_invalid_decisions"] += 1
            continue

        summary["valid_json_decisions"] += 1
        if parsed["is_relevant"]:
            summary["relevant_count"] += 1
            summary["validated_events"] += len(parsed["events"])
        else:
            summary["irrelevant_count"] += 1

        sample_id = f"message-{mid}"
        sample_out.append({
            "sample_id": sample_id,
            "message_id": mid,
            "source_type": "message",
            "date_raw": source.get("date_raw"),
            "date_unixtime": str(source.get("published_unixtime")),
            "edited_raw": None,
            "stratum": source.get("reservation_group"),
            "media_keys": [],
            "text_format": "plain",
            "raw_text": raw_text,
            "text_sha256": source.get("text_sha256"),
            "channel_id": source.get("channel_id"),
            "split": "HOLDOUT",
        })
        records_out.append({
            "sample_id": sample_id,
            "text_sha256": source.get("text_sha256"),
            "annotation": {
                "status": "VALIDATED",
                "annotation_method": "HUMAN_REVIEWED",
                "annotator_id": annotator_id,
                "split": "HOLDOUT",
                "is_relevant": parsed["is_relevant"],
                "events": parsed["events"],
                "event_group_ids": parsed.get("event_group_ids") or [f"holdout-{mid}-{i}" for i in range(len(parsed["events"]))],
                "notes": parsed.get("notes") or "",
            },
        })

    summary["ready_to_freeze"] = (
        summary["total_candidates"] > 0
        and summary["valid_json_decisions"] == summary["total_candidates"]
        and summary["unchanged_placeholder"] == 0
        and summary["free_text_or_invalid_json_decisions"] == 0
        and summary["schema_invalid_decisions"] == 0
    )
    return summary, sample_out, records_out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--markdown", type=Path, required=True)
    parser.add_argument("--reserved-sources", type=Path, required=True)
    parser.add_argument("--reservation-manifest", type=Path, required=True)
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--annotator-id", type=str, default=None)
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()
    try:
        require(args.check_only != args.freeze, "Choisir exactement --check-only ou --freeze.")
        markdown_bytes = args.markdown.read_bytes()
        sources_bytes = args.reserved_sources.read_bytes()
        manifest_bytes = args.reservation_manifest.read_bytes()
        summary, sample_out, records_out = parse_holdout_markdown(
            markdown_bytes.decode("utf-8"),
            json.loads(sources_bytes),
            annotator_id=args.annotator_id.strip() if args.annotator_id else None,
        )
        if args.check_only:
            print(encoded(summary), end="")
            return
        require(args.annotator_id and args.annotator_id.strip(), "--annotator-id requis pour --freeze.")
        require(args.output_dir is not None, "--output-dir requis pour --freeze.")
        private = Path(__file__).resolve().parents[1] / "data/private"
        require(args.output_dir.resolve().is_relative_to(private.resolve()), "Sortie privée obligatoire.")
        require(summary["ready_to_freeze"], "Toutes les fiches doivent être des annotations JSON V3 valides avant le gel.")

        sample_json = encoded(sample_out)
        review_payload = {
            "dataset_version": "gate1-holdout-frozen-v1",
            "created_on": datetime.now(timezone.utc).date().isoformat(),
            "status": "HUMAN_REVIEWED",
            "split": "HOLDOUT",
            "source_sample_sha256": hashlib.sha256(sample_json.encode("utf-8")).hexdigest(),
            "records": records_out,
        }
        review_json = encoded(review_payload)
        manifest_payload = {
            "manifest_version": "gate1-holdout-frozen-v1",
            "status": "FROZEN",
            "independence_status": "HUMAN_CERTIFIED",
            "frozen_at_utc": datetime.now(timezone.utc).isoformat(),
            "annotator_id": args.annotator_id.strip(),
            "input_sha256": {
                "markdown": hashlib.sha256(markdown_bytes).hexdigest(),
                "reserved_sources": hashlib.sha256(sources_bytes).hexdigest(),
                "reservation_manifest": hashlib.sha256(manifest_bytes).hexdigest(),
            },
            "output_sha256": {
                "holdout_sample": hashlib.sha256(sample_json.encode("utf-8")).hexdigest(),
                "holdout_review": hashlib.sha256(review_json.encode("utf-8")).hexdigest(),
            },
            "summary": summary,
        }
        write_outputs(
            args.output_dir,
            {
                "holdout_sample.json": sample_json,
                "holdout_review.json": review_json,
                "holdout_manifest.json": encoded(manifest_payload),
            },
        )
        print(encoded({"status": "FROZEN", "summary": summary}), end="")
    except (ValueError, TypeError, KeyError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
