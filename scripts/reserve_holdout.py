#!/usr/bin/env python3
"""Réserver des candidats au jeu final, sans classement ni validation automatique."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from annotation_review import fenced, require
from prepare_matching_review import encoded, write_outputs
from profile_telegram_export import export_records, extract_text, sha256_file


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def metadata_index(path):
    rows, seen, channel = [], set(), None
    with path.open(encoding="utf-8-sig") as stream:
        for kind, value in export_records(stream):
            if kind == "metadata":
                if value[0] == "id":
                    channel = value[1]
                continue
            identity = value.get("id")
            require(type(identity) is int and identity not in seen, "Identité source absente ou dupliquée")
            seen.add(identity)
            text, shape = extract_text(value)
            require(isinstance(text, str), "Format de texte non pris en charge")
            epoch = int(value["date_unixtime"])
            dt = datetime.fromtimestamp(epoch, timezone.utc)
            day = epoch // 86400
            rows.append({"message_id": identity, "text_sha256": digest(text), "has_text": bool(text.strip()),
                         "source_type": value.get("type"), "published_unixtime": epoch, "day_utc": day,
                         "year_utc": dt.year, "week_start_day_utc": day - dt.weekday(), "text_format": shape})
    require(type(channel) is int, "Canal racine absent")
    return channel, rows


def choose(rows, protected_ids, protected_hashes, *, seed=20261122, guard_days=7, weeks_per_year=2, per_week=3):
    require(type(guard_days) is int and 0 <= guard_days <= 365, "Marge temporelle invalide")
    require(type(weeks_per_year) is int and 1 <= weeks_per_year <= 10, "Quota de semaines invalide")
    require(type(per_week) is int and 1 <= per_week <= 10, "Quota par semaine invalide")
    lookup = {row["message_id"]: row for row in rows}
    require(len(lookup) == len(rows) and set(protected_ids) <= set(lookup), "Exclusions absentes ou index dupliqué")
    hashes = set(protected_hashes)
    hashes.update(lookup[identity]["text_sha256"] for identity in protected_ids if lookup[identity]["has_text"])
    aliases = {row["message_id"] for row in rows if row["has_text"] and row["text_sha256"] in hashes}
    protected = set(protected_ids) | aliases
    blocked_days = {day for identity in protected for day in
                    range(lookup[identity]["day_utc"] - guard_days, lookup[identity]["day_utc"] + guard_days + 1)}
    buckets, rejected = defaultdict(list), Counter()
    for row in rows:
        if row["source_type"] != "message" or not row["has_text"]:
            rejected["without_usable_text"] += 1
        elif row["message_id"] in protected:
            rejected["known_or_exact_copy"] += 1
        elif row["day_utc"] in blocked_days:
            rejected["temporal_guard"] += 1
        else:
            buckets[(row["year_utc"], row["week_start_day_utc"])].append(row)
    selected, groups, used_hashes = [], [], set(hashes)
    years = sorted({row["year_utc"] for row in rows if row["source_type"] == "message" and row["has_text"]})
    shortfalls = {}
    for year in years:
        weeks = sorted((week for yr, week in buckets if yr == year), key=lambda week: digest(f"{seed}:week:{year}:{week}"))
        count = 0
        for week in weeks:
            # Réserver la semaine entière pour de futures exclusions de calibration.
            candidates = sorted(buckets[(year, week)], key=lambda row: digest(f"{seed}:message:{row['message_id']}"))
            picked = []
            for row in candidates:
                if row["text_sha256"] in used_hashes:
                    continue
                picked.append(row)
                used_hashes.add(row["text_sha256"])
                if len(picked) == per_week:
                    break
            if not picked:
                continue
            group_id = f"reserved-{year}-{week}"
            selected.extend(dict(row, reservation_group=group_id) for row in picked)
            groups.append({"group_id": group_id, "year_utc": year, "week_start_day_utc": week,
                           "week_end_day_utc": week + 6, "message_ids": [row["message_id"] for row in picked]})
            count += 1
            if count == weeks_per_year:
                break
        if count < weeks_per_year:
            shortfalls[str(year)] = weeks_per_year - count
    return selected, groups, {"rejected": dict(rejected), "protected_messages_with_exact_copies": len(protected),
        "selected_messages": len(selected), "reserved_weeks": len(groups), "missing_weeks_by_year": shortfalls,
        "selected_publication_years_utc": dict(sorted(Counter(str(row["year_utc"]) for row in selected).items()))}


def reserve(path, manifest_bytes, exposure_bytes, *, seed=20261122, guard_days=7, weeks_per_year=2, per_week=3):
    manifest, exposure = json.loads(manifest_bytes), json.loads(exposure_bytes)
    export_hash = sha256_file(path)
    require(export_hash == manifest["source_export_sha256"] == exposure["source_export_sha256"], "Empreinte d’export différente")
    channel, rows = metadata_index(path)
    members = manifest["memberships"]
    require(all(item["channel_id"] == channel and item["split"] == "CALIBRATION" for item in members),
            "Manifeste de calibration incompatible")
    lookup = {row["message_id"]: row for row in rows}
    for member in members:
        if member["text_sha256"] is not None:
            require(member["message_id"] in lookup and lookup[member["message_id"]]["text_sha256"] == member["text_sha256"],
                    "Source de calibration différente de l’export")
    extra = exposure["message_ids"]
    require(isinstance(extra, list) and all(type(identity) is int for identity in extra), "Journal d’exploration invalide")
    protected_ids = {item["message_id"] for item in members} | set(extra)
    selected, groups, diagnostics = choose(rows, protected_ids, set(), seed=seed, guard_days=guard_days,
                                           weeks_per_year=weeks_per_year, per_week=per_week)
    wanted = {item["message_id"]: item for item in selected}
    texts = {}
    with path.open(encoding="utf-8-sig") as stream:
        for kind, value in export_records(stream):
            if kind != "message" or value["id"] not in wanted:
                continue
            text, _ = extract_text(value)
            require(digest(text) == wanted[value["id"]]["text_sha256"], "Texte sélectionné modifié entre les lectures")
            texts[value["id"]] = (text, value.get("date"))
    require(set(texts) == set(wanted), "Sources réservées incomplètes")
    sources = []
    lines = ["# Lot réservé : annotation indépendante", "",
             "Candidats au test final, non validés et non gelés. Ne pas utiliser ce lot pour régler les règles "
             "ou les prompts. Vérifier d’abord les liens avec la calibration et les publications voisines.", ""]
    for item in selected:
        text, date_raw = texts[item["message_id"]]
        sources.append(dict(item, channel_id=channel, date_raw=date_raw, raw_text=text,
                            annotation={"status": "UNANNOTATED", "annotator_id": None,
                                        "is_relevant": None, "events": None, "split": None}))
        lines += [f"## message-{item['message_id']}", "", f"Publication : {date_raw}", "",
                  fenced(text), "", "Décision humaine : à renseigner.", ""]
    summary = {"reserved_candidates": len(selected), "known_explored_ids": len(protected_ids),
               "holdout_references": 0, **diagnostics}
    return {"manifest_version": "gate1-holdout-reservation-v1", "status": "RESERVATION_ONLY",
            "independence_status": "NOT_ESTABLISHED", "source_export_sha256": export_hash,
            "policy": {"seed": seed, "guard_days": guard_days, "weeks_per_year": weeks_per_year, "per_week": per_week},
            "summary": summary, "reserved_groups": groups, "reserved_candidates": selected}, sources, "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("file", "calibration-manifest", "exposure-log", "output-dir"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    try:
        manifest_bytes, exposure_bytes = args.calibration_manifest.read_bytes(), args.exposure_log.read_bytes()
        result, sources, packet = reserve(args.file, manifest_bytes, exposure_bytes)
        result["input_sha256"] = {"calibration_manifest": hashlib.sha256(manifest_bytes).hexdigest(),
                                  "exposure_log": hashlib.sha256(exposure_bytes).hexdigest()}
        outputs = {"reservation_manifest.json": encoded(result), "reserved_sources.json": encoded(sources),
                   "ANNOTATION_INDEPENDANTE.md": packet}
        private = Path(__file__).resolve().parents[1] / "data/private"
        require(args.output_dir.resolve().is_relative_to(private.resolve()), "Sortie attendue sous data/private")
        inputs = {args.file.resolve(), args.calibration_manifest.resolve(), args.exposure_log.resolve()}
        require(all((args.output_dir / name).resolve() not in inputs for name in outputs), "Sortie remplaçant une entrée")
        write_outputs(args.output_dir, outputs)
        # Aucun texte ni identifiant des candidats dans la sortie du terminal.
        print(encoded(result["summary"]), end="")
    except (ValueError, KeyError, TypeError, OSError, OverflowError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
