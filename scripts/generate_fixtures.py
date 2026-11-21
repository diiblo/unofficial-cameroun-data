#!/usr/bin/env python3
"""Génération reproductible de fixtures synthétiques pour Telegram Data.

Ces exemples illustrent les formats constatés lors du profilage du Gate 1
(textes simples, entités mixtes, médias, services, métadonnées, éditions)
sans aucune donnée personnelle ni texte issu de l'export réel.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path


def generate_export_cases() -> dict:
    """Génère des exemples fabriqués, sans copie d'un message réel."""
    long_body = "Compte rendu détaillé de situation opérationnelle.\n" + ("Point de situation périodique. " * 140)
    messages = [
        # 1. service_create
        {
            "id": 1,
            "type": "service",
            "date": "2026-01-01T10:00:00",
            "date_unixtime": "1767261600",
            "actor": "Administrateur",
            "action": "create_channel",
            "title": "Canal Sécurité Test",
            "text": "",
        },
        # 2. service_photo & photo_without_text
        {
            "id": 2,
            "type": "service",
            "date": "2026-01-01T10:05:00",
            "date_unixtime": "1767261900",
            "actor": "Administrateur",
            "action": "edit_group_photo",
            "photo": "(File not included. Change data exporting settings to download.)",
            "width": 640,
            "height": 640,
            "text": "",
        },
        # 3. plain_text, reactions, photo_with_caption
        {
            "id": 3,
            "type": "message",
            "date": "2026-01-01T10:30:00",
            "date_unixtime": "1767263400",
            "photo": "(File not included. Change data exporting settings to download.)",
            "width": 1280,
            "height": 720,
            "text": "Accident de la circulation sur la RN1 à Hauteur du PK 45. Circulation ralentie.",
            "reactions": [{"type": "emoji", "count": 8, "emoji": "⚠️"}],
        },
        # 4. author
        {
            "id": 4,
            "type": "message",
            "date": "2026-01-01T11:00:00",
            "date_unixtime": "1767265200",
            "author": "Officier de permanence",
            "text": "Fin de l'intervention des pompiers sur la RN1. Voie dégagée.",
        },
        # 5. file_other
        {
            "id": 5,
            "type": "message",
            "date": "2026-01-01T11:30:00",
            "date_unixtime": "1767267000",
            "file": "(File not included)",
            "file_name": "image-test.jpg",
            "mime_type": "image/jpeg",
            "text": "Rapport quotidien de sécurité publique ci-joint.",
        },
        # 6. video_without_text
        {
            "id": 6,
            "type": "message",
            "date": "2026-01-01T12:00:00",
            "date_unixtime": "1767268800",
            "file": "(File not included)",
            "media_type": "video_file",
            "mime_type": "video/mp4",
            "width": 1920,
            "height": 1080,
            "duration_seconds": 45,
            "text": "",
        },
        # 7. video_caption
        {
            "id": 7,
            "type": "message",
            "date": "2026-01-01T12:15:00",
            "date_unixtime": "1767269700",
            "file": "(File not included)",
            "media_type": "video_file",
            "mime_type": "video/mp4",
            "text": "Images de l'exercice de secours incendie déployé au centre-ville.",
        },
        # 8. service_pin (avec message_id)
        {
            "id": 8,
            "type": "service",
            "date": "2026-01-01T13:00:00",
            "date_unixtime": "1767272400",
            "actor": "Administrateur",
            "action": "pin_message",
            "message_id": 3,
            "text": "",
        },
        # 9. reply
        {
            "id": 9,
            "type": "message",
            "date": "2026-01-01T13:30:00",
            "date_unixtime": "1767274200",
            "reply_to_message_id": 3,
            "text": "Précision : aucun blessé grave n'est à déplorer dans cet accident.",
        },
        # 10. forwarded
        {
            "id": 10,
            "type": "message",
            "date": "2026-01-01T14:00:00",
            "date_unixtime": "1767276000",
            "forwarded_from": "Service Départemental Incendie",
            "text": "Point météo : alerte vents violents maintenue jusqu'à 20h.",
        },
        # 11. broadcast_metadata & paid_media_metadata
        {
            "id": 11,
            "type": "message",
            "date": "2026-01-01T14:30:00",
            "date_unixtime": "1767277800",
            "price_stars": 0,
            "is_broadcast_messages_allowed": True,
            "text": "Message d'information avec métadonnées d'audience.",
        },
        # 12. long_text
        {
            "id": 12,
            "type": "message",
            "date": "2026-01-01T15:00:00",
            "date_unixtime": "1767279600",
            "text": long_body,
        },
        # 13. Entités de texte riches (bold, italic, link, text_link, email, phone, mention, hashtag, bot_command, code, pre)
        {
            "id": 13,
            "type": "message",
            "date": "2026-01-01T16:00:00",
            "date_unixtime": "1767283200",
            "text": [
                {"type": "bold", "text": "COMMUNIQUÉ OFFICIEL :"},
                " Intervention en cours. Détails ",
                {"type": "italic", "text": "en attente de confirmation"},
                ".\nPour consulter l'arrêté : ",
                {"type": "link", "text": "https://example.org/arrete"},
                " ou ",
                {"type": "text_link", "text": "cliquez ici", "href": "https://example.org/details"},
                ".\nContact : ",
                {"type": "email", "text": "contact@securite.example.org"},
                " ou permanence tél : ",
                {"type": "phone", "text": "+00000000000"},
                ".\nSuivi via ",
                {"type": "mention", "text": "@secours_officiel"},
                " et balise ",
                {"type": "hashtag", "text": "#AlerteSecurite"},
                ".\nCommande d'urgence : ",
                {"type": "bot_command", "text": "/alerte_info"},
                ".\nIdentifiant de référence : ",
                {"type": "code", "text": "OP-2026-09"},
                ".\nJournal des opérations :\n",
                {"type": "pre", "text": "15h30 : appel recu\n15h42 : premiers secours sur site", "language": "text"},
            ],
        },
    ]

    return {
        "name": "Canal Synthétique Anonymisé",
        "type": "public_channel",
        "id": 999999999,
        "messages": messages,
    }


def generate_edition_scenarios() -> dict[str, dict]:
    """Génère des exports comparables pour préparer les tests d'ingestion."""
    channel_id = 999999999

    msg1 = {
        "id": 1,
        "type": "service",
        "date": "2026-01-10T08:00:00",
        "date_unixtime": "1768032000",
        "action": "create_channel",
        "title": "Canal Édition Test",
        "text": "",
    }
    msg2_v1 = {
        "id": 2,
        "type": "message",
        "date": "2026-01-10T08:30:00",
        "date_unixtime": "1768033800",
        "text": "Accident entre deux véhicules à Carrefour Nord. Deux personnes blessées.",
        "reactions": [{"type": "emoji", "count": 2, "emoji": "⚠️"}],
    }
    msg3_v1 = {
        "id": 3,
        "type": "message",
        "date": "2026-01-10T09:00:00",
        "date_unixtime": "1768035600",
        "text": "Incendie dans un entrepôt Zone Industrielle Sud. Pompiers sur les lieux.",
        "reactions": [{"type": "emoji", "count": 5, "emoji": "🔥"}],
    }

    # 1. v1_initial
    v1_initial = {
        "name": "Canal Édition Test",
        "type": "public_channel",
        "id": channel_id,
        "messages": [msg1, msg2_v1, msg3_v1],
    }

    # 2. v2_identical (réimport sans aucun changement)
    v2_identical = {
        "name": "Canal Édition Test",
        "type": "public_channel",
        "id": channel_id,
        "messages": [dict(msg1), dict(msg2_v1), dict(msg3_v1)],
    }

    # 3. v2_edited_text (texte modifié + champ edited_unixtime)
    msg2_v2_edited = dict(msg2_v1)
    msg2_v2_edited["text"] = "Accident entre deux véhicules à Carrefour Nord. Bilan révisé : un mort et un blessé grave."
    msg2_v2_edited["edited"] = "2026-01-10T10:00:00"
    msg2_v2_edited["edited_unixtime"] = "1768039200"

    v2_edited_text = {
        "name": "Canal Édition Test",
        "type": "public_channel",
        "id": channel_id,
        "messages": [msg1, msg2_v2_edited, msg3_v1],
    }

    # 4. v2_metadata_change_only (texte inchangé, réactions mises à jour)
    msg3_v2_reactions = dict(msg3_v1)
    msg3_v2_reactions["reactions"] = [{"type": "emoji", "count": 24, "emoji": "🔥"}, {"type": "emoji", "count": 3, "emoji": "🙏"}]

    v2_metadata_change_only = {
        "name": "Canal Édition Test",
        "type": "public_channel",
        "id": channel_id,
        "messages": [msg1, msg2_v1, msg3_v2_reactions],
    }

    # 5. v2_incremental_new_message (ajout d'une publication)
    msg4 = {
        "id": 4,
        "type": "message",
        "date": "2026-01-10T11:00:00",
        "date_unixtime": "1768042800",
        "text": "Manifestation annoncée place de la Mairie à partir de 14h.",
    }

    v2_incremental = {
        "name": "Canal Édition Test",
        "type": "public_channel",
        "id": channel_id,
        "messages": [msg1, msg2_v1, msg3_v1, msg4],
    }

    # Le texte affiché reste identique lorsque seule la destination du lien change.
    # Ce cas empêche de réduire l'identité d'une révision au hash du texte seul.
    link_initial = deepcopy(v1_initial)
    link_message = link_initial["messages"][1]
    link_message["text"] = ["Rapport de test : ", {
        "type": "text_link", "text": "Voir le rapport", "href": "https://fixture.invalid/version-1"}]
    link_message["text_entities"] = [{"type": "plain", "text": "Rapport de test : "},
                                      deepcopy(link_message["text"][1])]
    link_edited = deepcopy(link_initial)
    changed_link = link_edited["messages"][1]
    changed_link["text"][1]["href"] = "https://fixture.invalid/version-2"
    changed_link["text_entities"][1]["href"] = "https://fixture.invalid/version-2"
    changed_link["edited"] = "2026-01-10T10:00:00"
    changed_link["edited_unixtime"] = "1768039200"

    scenarios = {
        "v1_initial.json": v1_initial,
        "v2_identical.json": v2_identical,
        "v2_edited_text.json": v2_edited_text,
        "v2_metadata_change_only.json": v2_metadata_change_only,
        "v2_incremental_new_message.json": v2_incremental,
        "v1_link.json": link_initial,
        "v2_edited_link.json": link_edited,
    }
    return {name: deepcopy(data) for name, data in scenarios.items()}


def write_fixtures(target_dir: Path):
    """Écrit les fixtures synthétiques dans l'arborescence cible."""
    target_dir.mkdir(parents=True, exist_ok=True)
    edition_dir = target_dir / "edition"
    edition_dir.mkdir(parents=True, exist_ok=True)

    export_cases = generate_export_cases()
    (target_dir / "export_cases.json").write_text(
        json.dumps(export_cases, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    edition_cases = generate_edition_scenarios()
    for filename, content in edition_cases.items():
        (edition_dir / filename).write_text(
            json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8"
        )


def main():
    root = Path(__file__).resolve().parents[1]
    fixtures_dir = root / "tests" / "fixtures"
    write_fixtures(fixtures_dir)
    print(f"Fixtures générées dans : {fixtures_dir}")


if __name__ == "__main__":
    main()
