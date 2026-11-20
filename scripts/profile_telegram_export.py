#!/usr/bin/env python3
"""Profilage exploratoire Gate 1, sans dépendance ni import en base.

Le lecteur traite un objet JSON contenant messages[], un message à la fois.
Il ne remplace pas le futur HistoricalAdapter et ne valide aucune annotation.
Les sorties contenant des textes sont destinées à data/private/ (hors Git).
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import random
import re
from typing import Iterator, TextIO


def unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Clé JSON dupliquée : {key}")
        result[key] = value
    return result


class JsonStream:
    """Tampon borné par la taille d'un élément, pas par celle du fichier."""

    def __init__(self, stream: TextIO, chunk_size: int = 65536,
                 max_value_chars: int = 8_000_000):
        self.stream = stream
        self.chunk_size = chunk_size
        self.max_value_chars = max_value_chars
        self.buffer = ""
        self.position = 0
        self.eof = False
        self.decoder = json.JSONDecoder(object_pairs_hook=unique_object,
                                        parse_constant=self.reject_constant)

    @staticmethod
    def reject_constant(value: str):
        raise ValueError(f"Constante JSON invalide : {value}")

    def fill(self):
        self.buffer = self.buffer[self.position:]
        self.position = 0
        chunk = self.stream.read(self.chunk_size)
        self.eof = not chunk
        self.buffer += chunk

    def peek(self) -> str:
        while True:
            while (self.position < len(self.buffer)
                   and self.buffer[self.position] in " \t\r\n"):
                self.position += 1
            if self.position < len(self.buffer):
                return self.buffer[self.position]
            if self.eof:
                return ""
            self.fill()

    def expect(self, token: str):
        if self.peek() != token:
            raise ValueError(f"Structure JSON invalide : {token!r} attendu")
        self.position += 1

    def value(self):
        self.peek()
        while True:
            try:
                value, end = self.decoder.raw_decode(self.buffer, self.position)
                # Un nombre peut se poursuivre dans le prochain bloc.
                if end == len(self.buffer) and not self.eof:
                    self.fill()
                    continue
                if end - self.position > self.max_value_chars:
                    raise ValueError("Élément JSON trop volumineux pour le profilage")
                self.position = end
                return value
            except json.JSONDecodeError as error:
                if self.eof:
                    raise ValueError("JSON incomplet ou invalide") from error
                if len(self.buffer) - self.position > self.max_value_chars:
                    raise ValueError("Élément JSON trop volumineux ou invalide") from error
                self.fill()


def export_records(stream: TextIO, chunk_size: int = 65536) -> Iterator[tuple[str, object]]:
    """Émet ('metadata', (clé, valeur)) ou ('message', objet), en ordre source."""
    reader = JsonStream(stream, chunk_size)
    reader.expect("{")
    seen = set()
    if reader.peek() != "}":
        while True:
            key = reader.value()
            if not isinstance(key, str) or key in seen:
                raise ValueError("Clé racine non textuelle ou dupliquée")
            seen.add(key)
            reader.expect(":")
            if key == "messages":
                reader.expect("[")
                if reader.peek() != "]":
                    while True:
                        message = reader.value()
                        if not isinstance(message, dict):
                            raise ValueError("Entrée messages[] non objet")
                        yield "message", message
                        if reader.peek() != ",":
                            break
                        reader.expect(",")
                reader.expect("]")
            else:
                yield "metadata", (key, reader.value())
            if reader.peek() != ",":
                break
            reader.expect(",")
    reader.expect("}")
    if "messages" not in seen:
        raise ValueError("Liste messages absente")
    if reader.peek():
        raise ValueError("Données après la fin de l'objet JSON")


def extract_text(message: dict) -> tuple[str | None, str]:
    value = message.get("text")
    if isinstance(value, str):
        return value, "string"
    if isinstance(value, list):
        parts = []
        for part in value:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
            else:
                return None, "unsupported_list"
        return "".join(parts), "list"
    return None, "missing" if "text" not in message else "unsupported"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def profile(path: Path, sample_size: int, seed: int) -> tuple[dict, list[dict]]:
    if sample_size < 1:
        raise ValueError("La taille de l'échantillon doit être positive")
    rng = random.Random(seed)
    counts = defaultdict(Counter)
    metadata = {}
    seen_ids = set()
    reservoirs = defaultdict(list)
    lengths = []
    timestamps = []
    total = 0
    with path.open(encoding="utf-8-sig") as stream:
        for kind, value in export_records(stream):
            if kind == "metadata":
                key, item = value
                # Les métadonnées inconnues ne sont pas recopiées dans le rapport.
                metadata[key] = item if key in {"id", "type"} else type(item).__name__
                continue
            total += 1
            message = value
            message_id = message.get("id")
            if isinstance(message_id, int) and not isinstance(message_id, bool):
                if message_id in seen_ids:
                    counts["anomalies"]["duplicate_message_id"] += 1
                seen_ids.add(message_id)
            else:
                counts["anomalies"]["invalid_message_id"] += 1
            for key, item in message.items():
                counts["message_keys"][key] += 1
                counts["field_shapes"][f"{key}:{type(item).__name__}"] += 1
            message_type = message.get("type")
            counts["message_types"][str(message_type)] += 1
            if "from_id" in message:
                root_id = metadata.get("id")
                identity = ("unverified" if root_id is None else
                            "matches_root_channel" if message["from_id"] == f"channel{root_id}"
                            else "differs_from_root_channel")
                counts["sender_identity_checks"][identity] += 1
            if "message_id" in message:
                counts["message_id_reference_usage"][f"{message_type}:{message.get('action')}"] += 1
            if "media_type" in message:
                counts["media_types"][str(message["media_type"])] += 1
            if isinstance(message.get("text"), list):
                for part in message["text"]:
                    counts["mixed_text_item_types"][type(part).__name__] += 1
                    if isinstance(part, dict):
                        counts["mixed_text_entity_types"][str(part.get("type"))] += 1
            text, text_format = extract_text(message)
            counts["text_formats"][text_format] += 1
            if text is None:
                counts["anomalies"]["unsupported_or_missing_text"] += 1
            lengths.append(len(text or ""))
            if not (text or "").strip():
                counts["content"]["empty_text"] += 1
            if message.get("edited") or message.get("edited_unixtime"):
                counts["content"]["edited_metadata_present"] += 1
            media_keys = [key for key in ("photo", "file", "media_type") if key in message]
            if media_keys:
                counts["content"]["with_media_metadata"] += 1
                counts["content"]["media_with_text" if (text or "").strip()
                                  else "media_without_text"] += 1
            for key in ("photo", "file"):
                item = message.get(key)
                if isinstance(item, str) and item.startswith("(File not included."):
                    counts["missing_media_references"][key] += 1
            date_value = message.get("date")
            if isinstance(date_value, str):
                try:
                    parsed = datetime.fromisoformat(date_value)
                    counts["date_formats"]["aware" if parsed.tzinfo else "naive"] += 1
                    counts["months"][parsed.strftime("%Y-%m")] += 1
                except ValueError:
                    counts["anomalies"]["invalid_date"] += 1
            else:
                counts["anomalies"]["missing_date"] += 1
            try:
                epoch = int(message["date_unixtime"])
                utc_date = datetime.fromtimestamp(epoch, timezone.utc)
                timestamps.append(epoch)
                if isinstance(date_value, str):
                    parsed = datetime.fromisoformat(date_value)
                    if parsed.tzinfo is None:
                        delta = parsed - utc_date.replace(tzinfo=None)
                        counts["date_offset_seconds"][str(int(delta.total_seconds()))] += 1
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                counts["anomalies"]["invalid_or_missing_unixtime"] += 1
            if message_type == "service":
                stratum = "service"
            elif text is None:
                stratum = "unsupported_text"
            elif not text.strip():
                stratum = "empty_text"
            elif len(text) >= 4000:
                stratum = "long_text"
            elif text_format == "list":
                stratum = "mixed_text"
            elif media_keys:
                stratum = "media_with_text"
            else:
                stratum = "plain_text"
            counts["strata"][stratum] += 1
            candidate = {
                "sample_id": f"message-{message_id}", "message_id": message_id,
                "source_type": message_type, "date_raw": date_value,
                "date_unixtime": message.get("date_unixtime"),
                "edited_raw": message.get("edited"), "stratum": stratum,
                "media_keys": media_keys, "text_format": text_format,
                "raw_text": text,
                "text_sha256": hashlib.sha256(text.encode()).hexdigest() if text is not None else None,
                "annotation": {"status": "UNANNOTATED", "annotator_id": None,
                               "is_relevant": None, "events": None,
                               "event_group_ids": [], "split": None, "notes": None},
            }
            pool = reservoirs[stratum]
            if len(pool) < sample_size:
                pool.append(candidate)
            else:
                slot = rng.randrange(counts["strata"][stratum])
                if slot < sample_size:
                    pool[slot] = candidate
    if not isinstance(metadata.get("id"), int):
        raise ValueError("Identité de canal racine absente ou non entière")
    sample = []
    # Équilibrage exploratoire entre formats, sans pondération statistique.
    for index in range(sample_size):
        for stratum in sorted(reservoirs):
            if len(sample) < sample_size and index < len(reservoirs[stratum]):
                sample.append(reservoirs[stratum][index])
    for item in sample:
        item["channel_id"] = metadata["id"]
    lengths.sort()
    report = {
        "source": {"file": path.name, "bytes": path.stat().st_size,
                   "sha256": sha256_file(path)},
        "metadata": metadata, "message_count": total,
        "unique_message_ids": len(seen_ids),
        "counts": {key: dict(sorted(value.items())) for key, value in sorted(counts.items())},
        "text_length_chars": {
            "max": max(lengths, default=0),
            "p50": lengths[int((len(lengths) - 1) * .50)] if lengths else 0,
            "p95": lengths[int((len(lengths) - 1) * .95)] if lengths else 0,
            "p99": lengths[int((len(lengths) - 1) * .99)] if lengths else 0,
        },
        "publication_utc": {
            "min": datetime.fromtimestamp(min(timestamps), timezone.utc).isoformat() if timestamps else None,
            "max": datetime.fromtimestamp(max(timestamps), timezone.utc).isoformat() if timestamps else None,
        },
        "sampling": {"seed": seed, "requested": sample_size, "selected": len(sample),
                     "strata": dict(Counter(item["stratum"] for item in sample)),
                     "method": "reservoir per format stratum, balanced selection",
                     "status": "UNANNOTATED", "representative_of_event_types": False},
    }
    return report, sample


def suggested_pairs(sample: list[dict], limit: int = 30) -> list[dict]:
    """Pistes lexicales de revue : aucun label métier n'est déduit du score."""
    eligible = [item for item in sample if item["source_type"] == "message"
                and (item["raw_text"] or "").strip()]
    tokens = [set(re.findall(r"\w{4,}", item["raw_text"].casefold())) for item in eligible]
    scores = []
    for left, first in enumerate(tokens):
        for right in range(left + 1, len(tokens)):
            second = tokens[right]
            overlap = len(first & second) / max(1, len(first | second))
            if overlap >= .08:
                scores.append((overlap, left, right))
    result = []
    for score, left, right in sorted(scores, reverse=True)[:limit]:
        result.append({"pair_id": f"pair-{len(result) + 1:03d}",
                       "left_sample_id": eligible[left]["sample_id"],
                       "right_sample_id": eligible[right]["sample_id"],
                       "selection_heuristic": "token_jaccard", "selection_score": round(score, 4),
                       "label": None, "status": "UNANNOTATED", "annotator_id": None,
                       "reason": None, "event_group_id": None, "split": None})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=Path("data/private/gate1"))
    parser.add_argument("--sample-size", type=int, default=100)
    parser.add_argument("--seed", type=int, default=20261120)
    args = parser.parse_args()
    report, sample = profile(args.file, args.sample_size, args.seed)
    pairs = suggested_pairs(sample)
    report["sampling"]["suggested_pair_count"] = len(pairs)
    outputs = {name: json.dumps(content, ensure_ascii=False, indent=2) + "\n"
               for name, content in (("profile.json", report), ("extraction_sample.json", sample),
                                     ("matching_pairs_to_review.json", pairs))}
    # Une relance ne doit jamais effacer un début d'annotation ou une autre version.
    for name, content in outputs.items():
        target = args.output_dir / name
        if target.exists() and target.read_text(encoding="utf-8") != content:
            parser.error(f"Sortie existante différente : {target}. Choisir un nouveau --output-dir.")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for name, content in outputs.items():
        target = args.output_dir / name
        if not target.exists():
            target.write_text(content, encoding="utf-8")
    print(json.dumps({"message_count": report["message_count"], "sample_count": len(sample),
                      "pair_suggestions": len(pairs), "output_dir": str(args.output_dir)},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
