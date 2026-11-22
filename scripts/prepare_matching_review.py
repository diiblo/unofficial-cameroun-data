#!/usr/bin/env python3
"""Préparer et contrôler un jeu privé de paires à partir d'une sélection de travail.

Lecture progressive de l'export ; aucun appel IA, aucun calcul de similarité
et aucune validation humaine automatique. Les labels fournis restent DRAFT.
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from annotation_review import fenced, require
from profile_telegram_export import export_records, extract_text, sha256_file


LABELS = {"SAME_EVENT", "UPDATE", "DISTINCT_EVENT", "UNCERTAIN"}


class Components:
    def __init__(self):
        self.parents = {}

    def find(self, value):
        self.parents.setdefault(value, value)
        root = value
        while self.parents[root] != root:
            root = self.parents[root]
        while value != root:
            parent = self.parents[value]
            self.parents[value] = root
            value = parent
        return root

    def join(self, left, right):
        self.parents[self.find(right)] = self.find(left)


def validate_pairs(pairs: list, messages: list, *, allow_human: bool = False) -> dict:
    require(isinstance(pairs, list) and bool(pairs), "Liste de paires vide ou invalide")
    require(isinstance(messages, list), "Sources non listées")
    sources = {}
    for source in messages:
        require(isinstance(source, dict), "Source non objet")
        message_id = source.get("message_id")
        require(type(message_id) is int and message_id not in sources, "Identité source invalide ou dupliquée")
        text = source.get("raw_text")
        require(isinstance(text, str) and bool(text.strip()), "Source sans texte exploitable")
        require(source.get("text_sha256") == hashlib.sha256(text.encode()).hexdigest(),
                "Empreinte de texte source différente")
        require(type(source.get("published_unixtime")) is int, "Horodatage source absent ou invalide")
        sources[message_id] = source
    seen_ids, seen_pairs, used = set(), set(), set()
    same_facts, partition_groups = Components(), Components()
    distinct, splits = [], []
    counts, statuses = Counter(), Counter()
    for pair in pairs:
        require(isinstance(pair, dict), "Paire non objet")
        pair_id = pair.get("pair_id")
        require(isinstance(pair_id, str) and bool(pair_id.strip()) and pair_id not in seen_ids,
                "Identifiant de paire absent ou dupliqué")
        seen_ids.add(pair_id)
        label = pair.get("proposed_label")
        require(isinstance(label, str) and label in LABELS, f"{pair_id}: label inconnu")
        status = pair.get("status")
        if allow_human and status == "VALIDATED":
            require(pair.get("annotation_method") == "HUMAN_REVIEWED"
                    and isinstance(pair.get("annotator_id"), str) and bool(pair["annotator_id"].strip()),
                    f"{pair_id}: validation humaine non attribuée")
        else:
            require(status == "DRAFT" and pair.get("annotation_method") == "AI_PROPOSED"
                    and pair.get("annotator_id") is None, f"{pair_id}: seule une proposition IA est attendue")
        statuses[status] += 1
        require(isinstance(pair.get("reason"), str) and bool(pair["reason"].strip()), f"{pair_id}: motif absent")
        flags = pair.get("review_flags")
        require(isinstance(flags, list) and all(isinstance(flag, str) and bool(flag) for flag in flags),
                f"{pair_id}: motifs de revue invalides")
        targets = []
        for side in ("left", "right"):
            target = pair.get(side)
            require(isinstance(target, dict) and set(target) == {"message_id", "event_focus", "evidence"},
                    f"{pair_id}: cible {side} invalide")
            message_id, focus = target["message_id"], target["event_focus"]
            require(type(message_id) is int and message_id in sources, f"{pair_id}: source {side} absente")
            text = sources[message_id]["raw_text"]
            require(isinstance(focus, str) and bool(focus.strip()) and focus in text,
                    f"{pair_id}: passage cible absent de {side}")
            quotes = target["evidence"]
            require(isinstance(quotes, list) and bool(quotes) and all(
                isinstance(quote, str) and bool(quote.strip()) and quote in text for quote in quotes),
                f"{pair_id}: citation absente de {side}")
            targets.append((message_id, focus))
            used.add(message_id)
            same_facts.find(targets[-1])
        left_id, right_id = targets[0][0], targets[1][0]
        require(left_id != right_id, f"{pair_id}: deux publications distinctes requises")
        key = frozenset(targets)
        require(key not in seen_pairs, f"{pair_id}: comparaison dupliquée, éventuellement inversée")
        seen_pairs.add(key)
        partition_groups.join(left_id, right_id)
        if label in {"SAME_EVENT", "UPDATE"}:
            same_facts.join(*targets)
        elif label == "DISTINCT_EVENT":
            distinct.append((pair_id, targets))
        changes = pair.get("changes")
        require(isinstance(changes, list), f"{pair_id}: changements non listés")
        require(bool(changes) == (label == "UPDATE"), f"{pair_id}: changements incohérents avec le label")
        for change in changes:
            require(isinstance(change, dict) and set(change) == {"field", "before_quote", "after_quote", "interpretation"},
                    f"{pair_id}: changement invalide")
            require(all(isinstance(value, str) and bool(value.strip()) for value in change.values()),
                    f"{pair_id}: changement incomplet")
            require(change["before_quote"] in sources[left_id]["raw_text"]
                    and change["after_quote"] in sources[right_id]["raw_text"],
                    f"{pair_id}: preuve de changement absente")
        if label == "UPDATE":
            require(sources[right_id]["published_unixtime"] >= sources[left_id]["published_unixtime"],
                    f"{pair_id}: actualisation orientée vers une publication antérieure")
        split = pair.get("split")
        require(split is None or split in {"CALIBRATION", "HOLDOUT"}, f"{pair_id}: partition invalide")
        splits.append((pair_id, left_id, split))
        counts[label] += 1
    for pair_id, targets in distinct:
        require(same_facts.find(targets[0]) != same_facts.find(targets[1]),
                f"{pair_id}: contradiction avec une chaîne de propositions de même fait")
    assigned = {}
    for pair_id, message_id, split in splits:
        if split:
            component = partition_groups.find(message_id)
            require(component not in assigned or assigned[component] == split,
                    f"{pair_id}: publications liées dans deux partitions")
            assigned[component] = split
    require(used == set(sources), "Sources absentes des paires ou paires sans source")
    return {"pairs": len(pairs), "source_messages": len(sources), "labels": dict(sorted(counts.items())),
            "drafts": statuses["DRAFT"], "human_validations": statuses["VALIDATED"],
            "partition_components": len({partition_groups.find(message_id) for message_id in used}),
            "assigned_components": len(assigned)}


def prepare(export_path: Path, selection: dict) -> tuple[dict, dict, dict]:
    require(isinstance(selection, dict), "Objet de sélection attendu")
    export_hash = sha256_file(export_path)
    require(selection.get("source_export_sha256") == export_hash, "Empreinte de l'export différente de la sélection")
    pairs = selection.get("pairs")
    require(isinstance(pairs, list) and bool(pairs), "Sélection de paires absente")
    wanted = set()
    for pair in pairs:
        for side in ("left", "right"):
            require(isinstance(pair, dict) and isinstance(pair.get(side), dict), "Cible de sélection absente")
            message_id = pair[side].get("message_id")
            require(type(message_id) is int, "Identifiant de sélection invalide")
            wanted.add(message_id)
    found, metadata = {}, {}
    with export_path.open(encoding="utf-8-sig") as stream:
        for kind, value in export_records(stream):
            if kind == "metadata":
                key, item = value
                if key in {"id", "type"}:
                    metadata[key] = item
            elif value.get("id") in wanted:
                message_id = value["id"]
                require(message_id not in found, "Identifiant sélectionné dupliqué dans l'export")
                text, text_format = extract_text(value)
                require(text is not None, "Texte sélectionné non pris en charge")
                try:
                    epoch = int(value["date_unixtime"])
                except (KeyError, ValueError, TypeError) as error:
                    raise ValueError("Horodatage sélectionné invalide") from error
                found[message_id] = {"message_id": message_id, "date_raw": value.get("date"),
                    "published_unixtime": epoch, "text_format": text_format, "raw_text": text,
                    "text_sha256": hashlib.sha256(text.encode()).hexdigest()}
    require(type(metadata.get("id")) is int, "Identité de canal racine invalide")
    require(set(found) == wanted, f"Messages sélectionnés absents : {sorted(wanted - set(found))}")
    messages = [dict(found[message_id], channel_id=metadata["id"]) for message_id in sorted(found)]
    summary = validate_pairs(pairs, messages)
    sources = {"source_export_sha256": export_hash, "channel_id": metadata["id"], "messages": messages}
    dataset = {"dataset_version": selection.get("dataset_version"), "status": "AI_DRAFT_FOR_HUMAN_REVIEW",
               "source_export_sha256": export_hash, "sources_sha256": hashlib.sha256(encoded(sources).encode()).hexdigest(),
               "pairs": pairs, "technical_summary": summary}
    return sources, dataset, summary


def encoded(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def render_review(dataset: dict, sources: dict) -> str:
    lookup = {item["message_id"]: item for item in sources["messages"]}
    summary = dataset["technical_summary"]
    lines = ["# Paires de rapprochement à revoir", "",
             "Sélection exploratoire de publications réelles. Les statuts distinguent les brouillons IA "
             "des décisions humaines attribuées ; aucune mesure de performance n'est acquise.", "",
             f"Paires : {summary['pairs']}. Publications : {summary['source_messages']}. "
             f"Répartition : {json.dumps(summary['labels'], ensure_ascii=False)}. "
             f"Validations humaines : {summary['human_validations']}. Brouillons : {summary['drafts']}.", "",
             "Chaque passage cible précise le fait comparé : deux publications peuvent décrire plusieurs faits. "
             "Les citations brutes ne sont pas des bilans canoniques à additionner.", ""]
    for pair in dataset["pairs"]:
        lines += [f"## {pair['pair_id']} {pair['proposed_label']}", "", pair["reason"], "",
                  f"Statut : {pair['status']}. Relecteur : {pair['annotator_id'] or 'non attribué'}.", "",
                  "Points à revoir : " + ", ".join(pair["review_flags"]), ""]
        for side in ("left", "right"):
            target = pair[side]
            source = lookup[target["message_id"]]
            lines += [f"### {side} message {source['message_id']}", "",
                      f"Publication : {source['date_raw']}", "", "Fait ciblé", "", fenced(target["event_focus"]), "",
                      "Texte source complet", "", fenced(source["raw_text"]), ""]
        if pair["changes"]:
            lines += ["Changements proposés", "", fenced(encoded(pair["changes"]), "json"), ""]
    return "\n".join(lines)


def write_outputs(folder: Path, outputs: dict[str, str]):
    for name, content in outputs.items():
        path = folder / name
        require(not path.exists() or path.read_text(encoding="utf-8") == content,
                f"Sortie existante différente : {path}. Utiliser un nouveau répertoire.")
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in outputs.items():
        path = folder / name
        if not path.exists():
            path.write_text(content, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--selection", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=Path("data/private/gate1/matching/v1"))
    args = parser.parse_args()
    try:
        selection = json.loads(args.selection.read_bytes())
        sources, dataset, summary = prepare(args.file, selection)
        outputs = {"matching_messages.json": encoded(sources), "matching_draft_v1.json": encoded(dataset),
                   "PAIRES_A_REVOIR.md": render_review(dataset, sources)}
        require(all((args.output_dir / name).resolve() not in {args.file.resolve(), args.selection.resolve()}
                    for name in outputs), "Une sortie ne peut pas remplacer une entrée")
        write_outputs(args.output_dir, outputs)
        print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    except (ValueError, TypeError, KeyError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
