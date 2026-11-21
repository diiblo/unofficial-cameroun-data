"""Réécriture des formats sources : canaris synthétiques et fixtures publiées."""

import copy
from datetime import datetime, timezone
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
SPEC = importlib.util.spec_from_file_location("prepare_source_fixtures", SCRIPTS / "prepare_source_fixtures.py")
MODULE = importlib.util.module_from_spec(SPEC)
sys.path.insert(0, str(SCRIPTS))
try:
    SPEC.loader.exec_module(MODULE)
finally:
    sys.path.pop(0)


class SourceFixturesTests(unittest.TestCase):
    def setUp(self):
        self.source = {"id": 77, "type": "message", "date": "2020-04-03T01:02:03",
                       "date_unixtime": "1585875723", "edited": "2020-04-03T01:03:03",
                       "edited_unixtime": "1585875783", "from": "PERSONNE_CANARI",
                       "from_id": "channel777777", "forwarded_from_id": "user666666",
                       "reply_to_message_id": 78, "file_name": "DOSSIER_CANARI.jpg",
                       "text": ["ADRESSE_CANARI contact@personne.example ",
                                {"type": "text_link", "text": "NOM_CANARI", "href": "https://personne.example/TOKEN_CANARI"}],
                       "text_entities": [{"type": "email", "text": "secret@personne.example"}],
                       "reactions": [{"type": "emoji", "count": 999, "emoji": "⚠"}],
                       "is_broadcast_messages_allowed": True, "price_stars": 19}

    def test_all_content_canaries_are_rewritten_without_mutating_source(self):
        before = copy.deepcopy(self.source)
        output = MODULE.rewrite_message(self.source, 1001, {77: 1001, 78: 1002})
        encoded = json.dumps(output, ensure_ascii=False)
        for canary in ("CANARI", "personne.example", "777777", "666666", "2020-04-03"):
            self.assertNotIn(canary, encoded)
        self.assertEqual(MODULE.shape(output), MODULE.shape(self.source))
        self.assertEqual(output["reply_to_message_id"], 1002)
        self.assertEqual(self.source, before)

    def test_unknown_fields_and_nested_entity_fields_are_rejected(self):
        self.source["unknown_private_field"] = "Secret"
        with self.assertRaises(ValueError):
            MODULE.rewrite_message(self.source, 1001, {})
        self.source.pop("unknown_private_field")
        self.source["text"][1]["hidden_personal_data"] = "Secret"
        with self.assertRaises(ValueError):
            MODULE.rewrite_message(self.source, 1001, {})

    def test_unknown_enum_and_invalid_reaction_are_rejected(self):
        self.source["action"] = "unknown_action"
        with self.assertRaises(ValueError):
            MODULE.rewrite_message(self.source, 1001, {})
        self.source.pop("action")
        self.source["reactions"][0]["count"] = True
        with self.assertRaises(ValueError):
            MODULE.rewrite_message(self.source, 1001, {})

    def test_fake_timestamps_keep_offset_and_edit_order(self):
        offsets = set()
        for fixture_id in (1001, 1002):
            output = MODULE.rewrite_message(self.source, fixture_id, {})
            displayed = datetime.fromisoformat(output["date"])
            utc = datetime.fromtimestamp(int(output["date_unixtime"]), timezone.utc).replace(tzinfo=None)
            offsets.add(int((displayed - utc).total_seconds()))
            self.assertGreater(int(output["edited_unixtime"]), int(output["date_unixtime"]))
        self.assertEqual(offsets, {3600, 7200})

    def test_published_manifest_matches_file_and_case_coverage(self):
        folder = ROOT / "tests/fixtures/source_shapes"
        data = (folder / "export.json").read_bytes()
        fixture = json.loads(data)
        manifest = json.loads((folder / "manifest.json").read_bytes())
        self.assertEqual(manifest["fixture_sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(manifest["message_count"], len(fixture["messages"]))
        self.assertEqual(manifest["cases_count"], 27)
        lookup = {message["id"]: message for message in fixture["messages"]}
        self.assertEqual(len(lookup), 23)
        cases = manifest["cases"]
        self.assertTrue(set(cases.values()) <= set(lookup))
        self.assertEqual(lookup[cases["service_photo"]]["action"], "edit_group_photo")
        self.assertNotIn("media_type", lookup[cases["file_other"]])
        self.assertEqual(lookup[cases["file_other"]]["mime_type"], "image/jpeg")
        self.assertIn("price_stars", lookup[cases["paid_media_metadata"]])
        self.assertIs(type(lookup[cases["broadcast_metadata"]]["is_broadcast_messages_allowed"]), bool)
        for kind in ("email", "phone", "link", "text_link", "mention", "hashtag", "bot_command", "bold", "italic", "code", "pre"):
            message = lookup[cases["entity_" + kind]]
            self.assertIn(kind, {part["type"] for part in message["text"] if isinstance(part, dict)})

    def test_rewritten_export_streams_and_reconstructs_all_texts(self):
        path = ROOT / "tests/fixtures/source_shapes/export.json"
        with path.open(encoding="utf-8") as stream:
            records = list(MODULE.export_records(stream, chunk_size=7))
        metadata = dict(value for kind, value in records if kind == "metadata")
        self.assertEqual(metadata["id"], MODULE.CHANNEL_ID)
        messages = [value for kind, value in records if kind == "message"]
        for message in messages:
            text, shape = MODULE.extract_text(message)
            self.assertIsInstance(text, str)
            self.assertIn(shape, ("list", "string"))
        self.assertTrue(any(len(MODULE.extract_text(message)[0]) >= 4000 for message in messages))

    def test_private_provenance_cannot_be_written_outside_private_root(self):
        arguments = ["prepare_source_fixtures", "--file", "unused.json", "--provenance", "/tmp/public-provenance.json"]
        with mock.patch.object(sys, "argv", arguments), mock.patch("sys.stderr", new_callable=io.StringIO):
            with self.assertRaises(SystemExit) as error:
                MODULE.main()
        self.assertEqual(error.exception.code, 2)

    def test_existing_fixture_is_preserved_without_partial_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "synthetic.json"
            path.write_text(json.dumps({"id": 42, "messages": [self.source]}))
            destination = root / "fixtures"
            destination.mkdir()
            existing = destination / "export.json"
            existing.write_text("Travail à conserver")
            provenance = root / "data/private/provenance.json"
            args = ["prepare_source_fixtures", "--file", str(path), "--output-dir", str(destination), "--provenance", str(provenance)]
            with mock.patch.object(MODULE, "__file__", str(root / "scripts/prepare_source_fixtures.py")), mock.patch.object(sys, "argv", args), mock.patch("sys.stderr", new_callable=io.StringIO):
                with self.assertRaises(SystemExit):
                    MODULE.main()
            self.assertEqual(existing.read_text(), "Travail à conserver")
            self.assertFalse(provenance.exists())


if __name__ == "__main__":
    unittest.main()
