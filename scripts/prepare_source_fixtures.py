#!/usr/bin/env python3
"""Dériver des fixtures de format sans conserver le contenu des messages.

Les clés et types connus sont conservés ; toutes les valeurs de contenu sont
réécrites. Un champ ou enum inconnu interrompt la génération. La correspondance
avec les sources est écrite uniquement dans le répertoire privé indiqué.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path

from profile_telegram_export import export_records, extract_text, sha256_file


CHANNEL_ID = 900000001
UNSELECTED_REFERENCE = 880000001
MISSING_MEDIA = "(File not included. Change data exporting settings to download.)"


def shape(value):
    """Clés, ordre des éléments de listes et types ; aucune valeur de contenu."""
    if isinstance(value, dict):
        return {key: shape(item) for key, item in sorted(value.items())}
    if isinstance(value, list):
        return [shape(item) for item in value]
    return type(value).__name__


MESSAGE_KEYS = set("id type date date_unixtime edited edited_unixtime actor actor_id action title "
                   "from from_id author forwarded_from forwarded_from_id text text_entities photo "
                   "photo_file_size width height file file_name file_size media_type mime_type thumbnail "
                   "thumbnail_file_size duration duration_seconds message_id reply_to_message_id reactions "
                   "price_stars is_broadcast_messages_allowed".split())
ENTITIES = set("plain email link mention phone hashtag bot_command bold text_link code italic pre".split())
ACTIONS = set("create_channel edit_group_photo group_call pin_message paid_messages_price_change edit_group_title".split())
MIMES = {"image/jpeg", "video/mp4", "video/quicktime"}
TEXT = "Texte synthétique é🧪 « cité ».\n"


def rewritten_text(value: str, entity_type: str = "plain") -> str:
    if not isinstance(value, str):
        raise ValueError("Texte non textuel dans une entité")
    if not value:
        return ""
    replacements = {"link": "https://fixture.invalid/info", "email": "contact@fixture.invalid",
                    "phone": "+00000000000", "mention": "@fixture_test", "hashtag": "#FixtureTest",
                    "bot_command": "/fixture_test", "code": "CODE_TEST", "pre": "ligne de test\n"}
    if entity_type in replacements:
        return replacements[entity_type]
    return (TEXT * 150)[:4090] if len(value) >= 4000 else TEXT


def rewrite_entity(entity):
    if not isinstance(entity, dict) or not set(entity) <= {"type", "text", "href", "language"}:
        raise ValueError("Structure d’entité inconnue")
    if entity.get("type") not in ENTITIES or "text" not in entity:
        raise ValueError("Type d’entité inconnu ou texte absent")
    output = {}
    for key, value in entity.items():
        if not isinstance(value, str):
            raise ValueError("Valeur d’entité inattendue")
        output[key] = (value if key == "type" else rewritten_text(value, entity["type"])
                       if key == "text" else "https://fixture.invalid/details" if key == "href" else "text")
    return output


def rewrite_message(message: dict, fixture_id: int, ids: dict[int, int]) -> dict:
    if not isinstance(message, dict) or not set(message) <= MESSAGE_KEYS:
        raise ValueError("Champ de message inconnu : réécriture à examiner avant publication")
    if message.get("type") not in {"message", "service"}:
        raise ValueError("Type de message inconnu")
    summer = fixture_id % 2 == 0
    instant = datetime(2024, 7 if summer else 1, 15, 10, tzinfo=timezone.utc) + timedelta(minutes=fixture_id - 1000)
    local_offset = timedelta(hours=2 if summer else 1)
    output = {}
    for key, value in message.items():
        if key == "text":
            if isinstance(value, str):
                output[key] = rewritten_text(value)
            elif isinstance(value, list):
                output[key] = [rewritten_text(part) if isinstance(part, str) else rewrite_entity(part) for part in value]
            else:
                raise ValueError("Format text inconnu")
        elif key == "text_entities":
            if not isinstance(value, list):
                raise ValueError("text_entities non liste")
            output[key] = [rewrite_entity(part) for part in value]
        elif key == "reactions":
            if not isinstance(value, list):
                raise ValueError("reactions non liste")
            output[key] = []
            for item in value:
                if not isinstance(item, dict) or not set(item) <= {"type", "emoji", "count"}:
                    raise ValueError("Structure de réaction inconnue")
                if item.get("type") not in {"emoji", "paid"} or type(item.get("count")) is not int:
                    raise ValueError("Type ou compteur de réaction inconnu")
                reaction = {"type": item["type"], "count": 1}
                if "emoji" in item:
                    if not isinstance(item["emoji"], str):
                        raise ValueError("Emoji non textuel")
                    reaction["emoji"] = "🧪"
                output[key].append(reaction)
        elif key == "id":
            output[key] = fixture_id
        elif key in {"message_id", "reply_to_message_id"}:
            output[key] = ids.get(value, UNSELECTED_REFERENCE)
        elif key in {"date", "edited", "date_unixtime", "edited_unixtime"}:
            if not isinstance(value, str):
                raise ValueError("Date de source non textuelle")
            current = instant + (timedelta(minutes=1) if key.startswith("edited") else timedelta())
            output[key] = str(int(current.timestamp())) if key.endswith("unixtime") else (current + local_offset).replace(tzinfo=None).isoformat()
        elif key in {"type", "action", "mime_type", "media_type"}:
            accepted = ({"message", "service"} if key == "type" else ACTIONS if key == "action"
                        else MIMES if key == "mime_type" else {"video_file"})
            if not isinstance(value, str) or value not in accepted:
                raise ValueError("Enum structurel inconnu")
            output[key] = value
        elif key in {"actor_id", "from_id", "forwarded_from_id"}:
            if not isinstance(value, str) or not value.startswith(("channel", "user")):
                raise ValueError("Format d’identité source inconnu")
            prefix = "channel" if value.startswith("channel") else "user"
            output[key] = prefix + str(CHANNEL_ID if key != "forwarded_from_id" else CHANNEL_ID + 1)
        elif isinstance(value, str):
            output[key] = (MISSING_MEDIA if key in {"file", "photo", "thumbnail"}
                           else "media-fixture.jpg" if key == "file_name" else "Auteur de test")
        elif type(value) is bool:
            output[key] = False
        elif type(value) is int:
            output[key] = 0 if key == "price_stars" else 1
        else:
            raise ValueError("Type de valeur inconnu : génération interrompue")
    if shape(output) != shape(message):
        raise ValueError("La réécriture a modifié les clés ou les types")
    return output


def features(message: dict) -> set[str]:
    text, text_format = extract_text(message)
    result = set()
    for action, case in {"create_channel": "service_create", "edit_group_photo": "service_photo", "pin_message": "service_pin"}.items():
        if message.get("action") == action:
            result.add(case)
    nonempty = bool((text or "").strip())
    if nonempty and text_format == "string":
        result.add("plain_text")
    if "photo" in message:
        result.add("photo_with_caption" if nonempty else "photo_without_text")
    if message.get("media_type") == "video_file":
        result.add("video_caption" if nonempty else "video_without_text")
    if "file" in message and "media_type" not in message:
        result.add("file_other")
    for key, case in {"forwarded_from": "forwarded", "reply_to_message_id": "reply", "author": "author",
                      "reactions": "reactions", "price_stars": "paid_media_metadata",
                      "is_broadcast_messages_allowed": "broadcast_metadata"}.items():
        if key in message:
            result.add(case)
    if len(text or "") >= 4000:
        result.add("long_text")
    if isinstance(message.get("text"), list):
        for part in message["text"]:
            if isinstance(part, dict):
                if part.get("type") not in ENTITIES:
                    raise ValueError("Type d’entité inconnu pendant la sélection")
                result.add("entity_" + part["type"])
    return result


def encoded(value):
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def prepare(path: Path):
    selected, originals = {}, {}
    with path.open(encoding="utf-8-sig") as stream:
        for kind, message in export_records(stream):
            if kind != "message":
                continue
            for case in sorted(features(message)):
                if case not in selected:
                    if type(message.get("id")) is not int:
                        raise ValueError("Identifiant source non entier")
                    selected[case] = message["id"]
                    originals[message["id"]] = message
    ids = {message_id: 1001 + index for index, message_id in enumerate(sorted(originals))}
    messages = [rewrite_message(originals[mid], ids[mid], ids) for mid in sorted(originals)]
    export = {"name": "Canal de test réécrit", "type": "public_channel", "id": CHANNEL_ID, "messages": messages}
    manifest = {"method": "all_content_values_rewritten", "purpose": "source_format_tests_only",
                "cases": {case: ids[mid] for case, mid in sorted(selected.items())},
                "message_count": len(messages), "cases_count": len(selected),
                "fixture_sha256": hashlib.sha256(encoded(export).encode()).hexdigest()}
    provenance = {"source_export_sha256": sha256_file(path), "fixture_sha256": manifest["fixture_sha256"],
                  "mapping": [{"fixture_id": ids[mid], "source_message_id": mid,
                               "source_payload_sha256": hashlib.sha256(encoded(originals[mid]).encode()).hexdigest()}
                              for mid in sorted(originals)]}
    return export, manifest, provenance


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=Path("tests/fixtures/source_shapes"))
    parser.add_argument("--provenance", type=Path, default=Path("data/private/gate1/fixtures/provenance_v1.json"))
    args = parser.parse_args()
    try:
        private_root = (Path(__file__).resolve().parents[1] / "data/private").resolve()
        if not args.provenance.resolve().is_relative_to(private_root):
            raise ValueError("La provenance doit rester sous data/private/")
        if args.output_dir.resolve().is_relative_to(private_root):
            raise ValueError("Choisir un répertoire de fixtures distinct de la provenance")
        export, manifest, provenance = prepare(args.file)
        outputs = {args.output_dir / "export.json": encoded(export), args.output_dir / "manifest.json": encoded(manifest),
                   args.provenance: encoded(provenance)}
        if any(path.resolve() == args.file.resolve() for path in outputs):
            raise ValueError("Une sortie ne peut pas remplacer la source")
        for path, content in outputs.items():
            if path.exists() and path.read_text(encoding="utf-8") != content:
                raise ValueError("Sortie différente : choisir un nouvel emplacement de version")
        for path, content in outputs.items():
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
        print(json.dumps({"messages": len(export["messages"]), "cases": manifest["cases_count"],
                          "structure_preserved": True}, ensure_ascii=False))
    except (ValueError, TypeError, KeyError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
