"""Contrôles unitaires des fixtures synthétiques et des scénarios d'édition."""

import hashlib
import importlib.util
import json
from pathlib import Path
import unittest


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
PROFILE_SCRIPT = SCRIPTS / "profile_telegram_export.py"
SPEC = importlib.util.spec_from_file_location("profile_telegram_export", PROFILE_SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
GENERATOR_SPEC = importlib.util.spec_from_file_location("generate_fixtures", SCRIPTS / "generate_fixtures.py")
GENERATOR = importlib.util.module_from_spec(GENERATOR_SPEC)
GENERATOR_SPEC.loader.exec_module(GENERATOR)

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"


class FixturesValidationTests(unittest.TestCase):
    def setUp(self):
        self.export_cases_path = FIXTURES_DIR / "export_cases.json"
        self.edition_dir = FIXTURES_DIR / "edition"

    def test_export_cases_streaming_parse_and_metadata(self):
        self.assertTrue(self.export_cases_path.exists())
        with self.export_cases_path.open("r", encoding="utf-8") as stream:
            records = list(MODULE.export_records(stream))

        messages = [val for kind, val in records if kind == "message"]
        metadata = dict([val for kind, val in records if kind == "metadata"])

        self.assertEqual(metadata["type"], "public_channel")
        self.assertEqual(metadata["id"], 999999999)
        self.assertEqual(len(messages), 13)

        # Vérifier l'unicité des identifiants
        ids = [m["id"] for m in messages]
        self.assertEqual(len(ids), len(set(ids)))

    def test_export_cases_covers_all_expected_patterns(self):
        with self.export_cases_path.open("r", encoding="utf-8") as stream:
            records = list(MODULE.export_records(stream))
        messages = [val for kind, val in records if kind == "message"]

        # 1. Services
        service_types = {m.get("action") for m in messages if m.get("type") == "service"}
        self.assertIn("create_channel", service_types)
        self.assertIn("edit_group_photo", service_types)
        self.assertIn("pin_message", service_types)

        pin_msg = next(m for m in messages if m.get("action") == "pin_message")
        self.assertEqual(pin_msg.get("message_id"), 3)

        # 2. Textes simples et médias
        msg3 = next(m for m in messages if m["id"] == 3)
        self.assertIn("Accident de la circulation", msg3["text"])
        self.assertIn("reactions", msg3)
        self.assertIn("photo", msg3)

        # 3. Auteur, réponses et transferts
        authors = [m["author"] for m in messages if "author" in m]
        self.assertIn("Officier de permanence", authors)

        replies = [m["reply_to_message_id"] for m in messages if "reply_to_message_id" in m]
        self.assertIn(3, replies)

        forwards = [m["forwarded_from"] for m in messages if "forwarded_from" in m]
        self.assertIn("Service Départemental Incendie", forwards)

        # 4. Vidéos et documents
        media_types = {m.get("media_type") for m in messages if "media_type" in m}
        self.assertIn("video_file", media_types)
        file_other = next(m for m in messages if m["id"] == 5)
        self.assertNotIn("media_type", file_other)
        self.assertEqual(file_other["mime_type"], "image/jpeg")
        paid = next(m for m in messages if m["id"] == 11)
        self.assertEqual(paid["price_stars"], 0)
        self.assertIs(paid["is_broadcast_messages_allowed"], True)
        self.assertNotIn("paid_media", paid)

        # 5. Texte long (> 4000 caractères)
        msg12 = next(m for m in messages if m["id"] == 12)
        text12, shape12 = MODULE.extract_text(msg12)
        self.assertEqual(shape12, "string")
        self.assertGreater(len(text12), 4000)

        # 6. Entités textuelles mixtes
        msg13 = next(m for m in messages if m["id"] == 13)
        text13, shape13 = MODULE.extract_text(msg13)
        self.assertEqual(shape13, "list")
        entity_types = {part["type"] for part in msg13["text"] if isinstance(part, dict)}
        expected_entities = {
            "bold", "italic", "link", "text_link", "email",
            "phone", "mention", "hashtag", "bot_command", "code", "pre"
        }
        self.assertTrue(expected_entities.issubset(entity_types))
        self.assertIn("COMMUNIQUÉ OFFICIEL :", text13)
        self.assertIn("contact@securite.example.org", text13)
        self.assertIn("+00000000000", text13)

    def test_synthetic_fixture_uses_test_channel_and_example_addresses(self):
        """Contrôle limité : ce test ne certifie pas un anonymiseur général."""
        content = self.export_cases_path.read_text(encoding="utf-8")
        # Identifiant du canal réel exclu
        self.assertNotIn("1942777860", content)
        # Pas d'emails réels
        self.assertIn("example.org", content)

    def test_link_destination_edit_cannot_be_detected_by_visible_text_only(self):
        initial = json.loads((self.edition_dir / "v1_link.json").read_text())
        edited = json.loads((self.edition_dir / "v2_edited_link.json").read_text())
        before = initial["messages"][1]
        after = edited["messages"][1]
        self.assertEqual(before["id"], after["id"])
        self.assertEqual(MODULE.extract_text(before), MODULE.extract_text(after))
        self.assertNotEqual(before["text"][1]["href"], after["text"][1]["href"])
        self.assertNotEqual(before["text_entities"], after["text_entities"])

    def test_revision_templates_do_not_share_mutable_payloads(self):
        scenarios = GENERATOR.generate_edition_scenarios()
        scenarios["v2_identical.json"]["messages"][1]["reactions"][0]["count"] = 900
        self.assertEqual(scenarios["v1_initial.json"]["messages"][1]["reactions"][0]["count"], 2)
        self.assertEqual(scenarios["v2_edited_text.json"]["messages"][1]["reactions"][0]["count"], 2)

    def test_edition_scenarios(self):
        v1_path = self.edition_dir / "v1_initial.json"
        v2_ident_path = self.edition_dir / "v2_identical.json"
        v2_edit_text_path = self.edition_dir / "v2_edited_text.json"
        v2_meta_path = self.edition_dir / "v2_metadata_change_only.json"
        v2_incr_path = self.edition_dir / "v2_incremental_new_message.json"

        v1 = json.loads(v1_path.read_text(encoding="utf-8"))
        v2_ident = json.loads(v2_ident_path.read_text(encoding="utf-8"))
        v2_edit_text = json.loads(v2_edit_text_path.read_text(encoding="utf-8"))
        v2_meta = json.loads(v2_meta_path.read_text(encoding="utf-8"))
        v2_incr = json.loads(v2_incr_path.read_text(encoding="utf-8"))

        # 1. Identique
        self.assertEqual(v1, v2_ident)
        h1 = hashlib.sha256(v1_path.read_bytes()).hexdigest()
        h2 = hashlib.sha256(v2_ident_path.read_bytes()).hexdigest()
        self.assertEqual(h1, h2)

        # 2. Texte édité (message 2)
        m2_v1 = next(m for m in v1["messages"] if m["id"] == 2)
        m2_v2 = next(m for m in v2_edit_text["messages"] if m["id"] == 2)
        self.assertNotEqual(m2_v1["text"], m2_v2["text"])
        self.assertIn("edited_unixtime", m2_v2)
        self.assertGreater(int(m2_v2["edited_unixtime"]), int(m2_v2["date_unixtime"]))
        # Empreinte du texte seulement ; le hash sémantique RAW sera testé au Gate 3.
        h_text_v1 = hashlib.sha256(m2_v1["text"].encode()).hexdigest()
        h_text_v2 = hashlib.sha256(m2_v2["text"].encode()).hexdigest()
        self.assertNotEqual(h_text_v1, h_text_v2)

        # 3. Métadonnées seules modifiées (message 3)
        m3_v1 = next(m for m in v1["messages"] if m["id"] == 3)
        m3_v2 = next(m for m in v2_meta["messages"] if m["id"] == 3)
        self.assertEqual(m3_v1["text"], m3_v2["text"])
        self.assertNotEqual(m3_v1["reactions"], m3_v2["reactions"])
        # Empreinte du texte inchangée, sans preuve d'idempotence SQL à ce stade.
        h3_v1 = hashlib.sha256(m3_v1["text"].encode()).hexdigest()
        h3_v2 = hashlib.sha256(m3_v2["text"].encode()).hexdigest()
        self.assertEqual(h3_v1, h3_v2)

        # 4. Message incrémental (message 4 ajouté)
        self.assertEqual(len(v1["messages"]), 3)
        self.assertEqual(len(v2_incr["messages"]), 4)
        self.assertEqual(v2_incr["messages"][-1]["id"], 4)


if __name__ == "__main__":
    unittest.main()
