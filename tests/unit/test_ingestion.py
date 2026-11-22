"""Contrôles unitaires de l’adaptateur historique RAW, du hash sémantique et des anomalies."""

from contextlib import redirect_stderr, redirect_stdout
import copy
from io import StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))
try:
    from telegram_data.cli import main
    from telegram_data import ingestion, migrations as db
    from telegram_data.settings import Settings
finally:
    sys.path.pop(0)

FIXTURES = ROOT / "tests" / "fixtures"


class RawIngestionUnitTests(unittest.TestCase):
    def test_migration_0002_is_packaged_and_defines_raw_tables(self):
        catalog = db.load_migrations()
        self.assertGreaterEqual(len(catalog), 2)
        self.assertEqual(catalog[1].name, "0002_raw_ingestion.sql")
        sql_text = catalog[1].content.decode("utf-8")
        for expected in ("CREATE TABLE raw.ingestion_log", "CREATE TABLE raw.ingestion_anomalies",
                         "CREATE TABLE raw.source_messages", "raw_source_messages_immutable_trg"):
            self.assertIn(expected, sql_text)

    def test_all_published_fixtures_parse_without_anomaly(self):
        for fixture_path in (FIXTURES / "source_shapes" / "export.json", FIXTURES / "export_cases.json"):
            with self.subTest(path=str(fixture_path)), fixture_path.open("r", encoding="utf-8") as stream:
                items = list(ingestion.stream_export_items(stream))
            metadata = dict(val for kind, val in items if kind == "metadata")
            channel_id, _, channel_type = ingestion.validate_root_metadata(metadata)
            self.assertTrue(channel_id.isdigit())
            self.assertEqual(channel_type, "public_channel")
            seen_ids: set[int] = set()
            messages = [val for kind, val in items if kind == "message"]
            for index, raw_msg in enumerate(messages):
                parsed = ingestion.parse_message_record(index, raw_msg, seen_ids)
                self.assertIsInstance(parsed, ingestion.NormalizedSourceMessage)
                self.assertEqual(parsed.message_id, raw_msg["id"])
                self.assertEqual(len(parsed.source_revision_hash), 64)
                self.assertEqual(len(parsed.payload_sha256), 64)
                self.assertEqual(len(parsed.clean_text_hash), 64)

    def test_semantic_hash_distinguishes_text_and_link_edits_from_volatile_metadata(self):
        editions = FIXTURES / "edition"
        v1 = json.loads((editions / "v1_initial.json").read_text(encoding="utf-8"))
        v2_ident = json.loads((editions / "v2_identical.json").read_text(encoding="utf-8"))
        v2_text = json.loads((editions / "v2_edited_text.json").read_text(encoding="utf-8"))
        v2_meta = json.loads((editions / "v2_metadata_change_only.json").read_text(encoding="utf-8"))
        v1_link = json.loads((editions / "v1_link.json").read_text(encoding="utf-8"))
        v2_link = json.loads((editions / "v2_edited_link.json").read_text(encoding="utf-8"))

        def parse_one(msg):
            res = ingestion.parse_message_record(0, msg, set())
            self.assertIsInstance(res, ingestion.NormalizedSourceMessage)
            return res

        # 1. Identique
        for m1, m2 in zip(v1["messages"], v2_ident["messages"]):
            p1, p2 = parse_one(m1), parse_one(m2)
            self.assertEqual(p1.source_revision_hash, p2.source_revision_hash)
            self.assertEqual(p1.payload_sha256, p2.payload_sha256)

        # 2. Texte modifié sur message 2
        p_m2_v1 = parse_one(v1["messages"][1])
        p_m2_v2 = parse_one(v2_text["messages"][1])
        self.assertNotEqual(p_m2_v1.source_revision_hash, p_m2_v2.source_revision_hash)
        self.assertNotEqual(p_m2_v1.clean_text_hash, p_m2_v2.clean_text_hash)

        # 3. Réactions et métadonnées volatiles seules modifiées sur message 3
        p_m3_v1 = parse_one(v1["messages"][2])
        p_m3_v2 = parse_one(v2_meta["messages"][2])
        self.assertEqual(p_m3_v1.source_revision_hash, p_m3_v2.source_revision_hash)
        self.assertNotEqual(p_m3_v1.payload_sha256, p_m3_v2.payload_sha256)

        # Ajout de edited/edited_unixtime, price_stars ou décalage de chaîne date locale sans changement sémantique
        volatile_copy = copy.deepcopy(v1["messages"][2])
        volatile_copy["edited"] = "2026-01-10T12:00:00"
        volatile_copy["edited_unixtime"] = "1768046400"
        volatile_copy["date"] = "2026-01-10T10:00:00"  # fuseau d'export différent mais même date_unixtime
        volatile_copy["price_stars"] = 5
        volatile_copy["is_broadcast_messages_allowed"] = True
        p_m3_volatile = parse_one(volatile_copy)
        self.assertEqual(p_m3_v1.source_revision_hash, p_m3_volatile.source_revision_hash)

        # 4. Destination href modifiée sans changement du texte visible
        p_link_v1 = parse_one(v1_link["messages"][1])
        p_link_v2 = parse_one(v2_link["messages"][1])
        self.assertEqual(p_link_v1.raw_text, p_link_v2.raw_text)
        self.assertEqual(p_link_v1.clean_text, p_link_v2.clean_text)
        self.assertNotEqual(p_link_v1.source_revision_hash, p_link_v2.source_revision_hash)

    def test_unicode_nfc_and_line_endings_normalize_clean_text_while_preserving_raw_text(self):
        decomposed = "Événement".encode("utf-8").decode("utf-8")
        nfd = "E\u0301ve\u0301nement\r\nsuite\rfin"
        msg = {
            "id": 10,
            "type": "message",
            "date": "2026-01-10T08:30:00",
            "date_unixtime": "1768033800",
            "text": nfd,
        }
        parsed = ingestion.parse_message_record(0, msg, set())
        self.assertIsInstance(parsed, ingestion.NormalizedSourceMessage)
        self.assertEqual(parsed.raw_text, nfd)
        self.assertEqual(parsed.clean_text, f"{decomposed}\nsuite\nfin")

    def test_root_metadata_after_messages_and_invalid_root_metadata(self):
        with self.assertRaises(ingestion.IngestionError):
            ingestion.validate_root_metadata({"name": "Sans id"})
        with self.assertRaises(ingestion.IngestionError):
            ingestion.validate_root_metadata({"id": True})
        with self.assertRaises(ingestion.IngestionError):
            ingestion.validate_root_metadata({"id": 42, "name": 123})
        self.assertEqual(
            ingestion.validate_root_metadata({"id": 42, "name": "Canal", "type": "public_channel"}),
            ("42", "Canal", "public_channel"),
        )

    def test_anomalies_are_classified_without_silent_skip(self):
        base = {
            "id": 1,
            "type": "message",
            "date": "2026-01-10T08:30:00",
            "date_unixtime": "1768033800",
            "text": "Texte valide",
        }
        cases = [
            ("non_object", 42, set(), "NON_OBJECT_MESSAGE"),
            ("missing_id", {k: v for k, v in base.items() if k != "id"}, set(), "INVALID_MESSAGE_ID"),
            ("bool_id", {**base, "id": True}, set(), "INVALID_MESSAGE_ID"),
            ("only_pin_message_id", {**{k: v for k, v in base.items() if k != "id"}, "message_id": 9}, set(), "INVALID_MESSAGE_ID"),
            ("duplicate_id", base, {1}, "DUPLICATE_MESSAGE_ID_IN_EXPORT"),
            ("unknown_field", {**base, "unexpected_field": "x"}, set(), "UNKNOWN_MESSAGE_FIELDS"),
            ("bad_type", {**base, "type": "unknown"}, set(), "INVALID_MESSAGE_TYPE"),
            ("service_without_action", {**base, "type": "service"}, set(), "INVALID_SERVICE_ACTION"),
            ("message_with_action", {**base, "action": "pin_message"}, set(), "INVALID_SERVICE_ACTION"),
            ("bad_unixtime", {**base, "date_unixtime": "invalid"}, set(), "INVALID_TIMESTAMP"),
            ("partial_edited", {**base, "edited": "2026-01-10T09:00:00"}, set(), "INVALID_TIMESTAMP"),
            ("missing_text", {k: v for k, v in base.items() if k != "text"}, set(), "UNSUPPORTED_TEXT_FORMAT"),
            ("bad_text_list_item", {**base, "text": [123]}, set(), "UNSUPPORTED_TEXT_FORMAT"),
            ("unknown_entity_type", {**base, "text": [{"type": "spoiler_unknown", "text": "x"}]}, set(), "UNSUPPORTED_TEXT_FORMAT"),
            ("entity_mismatch", {**base, "text": [{"type": "bold", "text": "a"}], "text_entities": [{"type": "italic", "text": "a"}]}, set(), "UNSUPPORTED_TEXT_FORMAT"),
            ("bad_width_type", {**base, "width": "1280"}, set(), "INVALID_METADATA_TYPES"),
            ("bad_reaction_count", {**base, "reactions": [{"type": "emoji", "count": True, "emoji": "🔥"}]}, set(), "INVALID_METADATA_TYPES"),
        ]
        for label, item, seen, expected_code in cases:
            with self.subTest(case=label):
                result = ingestion.parse_message_record(0, item, set(seen))
                self.assertIsInstance(result, ingestion.AnomalyRecord)
                self.assertEqual(result.anomaly_code, expected_code)

    def test_cli_ingest_validates_arguments_and_reports_status_without_secret_leaks(self):
        with patch.dict("os.environ", {}, clear=True), redirect_stderr(StringIO()):
            self.assertEqual(main(["ingest", "--file", "export.json"]), 2)
        with redirect_stderr(StringIO()):
            for invalid_args in (
                ["ingest", "--file", "export.json", "--source-name", "   "],
                ["ingest", "--file", "export.json", "--batch-size", "0"],
                ["ingest", "--file", "export.json", "--timeout", "0"],
            ):
                with self.assertRaises(SystemExit) as caught:
                    main(invalid_args)
                self.assertEqual(caught.exception.code, 2)

        env = {"DATABASE_URL": "postgresql://telegram:secret-canary@db:5432/telegram_data"}
        completed_report = {
            "status": "COMPLETED",
            "total_records": 3,
            "inserted_versions": 3,
            "reused_versions": 0,
            "anomaly_count": 0,
        }
        stdout = StringIO()
        with patch.dict("os.environ", env, clear=True), \
                patch.object(ingestion.HistoricalAdapter, "ingest_file", return_value=completed_report), \
                redirect_stdout(stdout):
            self.assertEqual(main(["ingest", "--file", "export.json", "--json"]), 0)
        self.assertEqual(json.loads(stdout.getvalue())["status"], "COMPLETED")

        anomaly_report = {**completed_report, "status": "COMPLETED_WITH_ANOMALIES", "anomaly_count": 1}
        stdout = StringIO()
        with patch.dict("os.environ", env, clear=True), \
                patch.object(ingestion.HistoricalAdapter, "ingest_file", return_value=anomaly_report), \
                redirect_stdout(stdout):
            self.assertEqual(main(["ingest", "--file", "export.json", "--json"]), 1)

        stdout = StringIO()
        with patch.dict("os.environ", env, clear=True), \
                patch.object(ingestion.HistoricalAdapter, "ingest_file",
                             side_effect=ingestion.IngestionError("Fichier d’export introuvable ou inaccessible.")), \
                redirect_stdout(stdout):
            self.assertEqual(main(["ingest", "--file", "missing.json", "--json"]), 1)
        self.assertNotIn("secret-canary", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
