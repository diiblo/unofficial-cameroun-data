"""Contrôles du lecteur exploratoire, sur données synthétiques uniquement."""

import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[2] / "scripts/profile_telegram_export.py"
SPEC = importlib.util.spec_from_file_location("profile_telegram_export", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class BoundedRead(io.StringIO):
    def read(self, size=-1):
        if size < 0 or size > 7:
            raise AssertionError("Lecture non bornée")
        return super().read(size)


class ExportProfileTests(unittest.TestCase):
    def test_streaming_unicode_boundaries_and_metadata_after_messages(self):
        message = {"id": 1, "text": 'Événement 😀 \\" cité\n' * 20}
        payload = json.dumps({"messages": [message], "id": 1942777860}, ensure_ascii=False)
        records = list(MODULE.export_records(BoundedRead(payload), chunk_size=7))
        self.assertEqual(records, [("message", message), ("metadata", ("id", 1942777860))])

    def test_mixed_text_reconstruction_preserves_quotes_and_offsets(self):
        message = {"text": ["Début ", {"type": "bold", "text": "é😀"}, "\nfin"]}
        self.assertEqual(MODULE.extract_text(message), ("Début é😀\nfin", "list"))
        self.assertEqual(MODULE.extract_text({"text": ["avant", {"url": "x"}]}),
                         (None, "unsupported_list"))

    def test_invalid_exports_fail_instead_of_silently_skipping(self):
        invalid = [
            '{"messages": [{"id": 1}', '{"messages": [1]}',
            '{"messages": [],}', '{"messages": [], "messages": []}',
            '{"messages": [{"id": 1, "id": 2}]}', '{"id": 1}',
            '{"messages": []} trailing', '{"messages": [{"id": NaN}]}',
        ]
        for payload in invalid:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                list(MODULE.export_records(io.StringIO(payload), chunk_size=7))

    def test_trailing_comma_in_array_fails(self):
        with self.assertRaises(ValueError):
            list(MODULE.export_records(io.StringIO('{"messages": [{},]}')))

    def test_sample_repeatable_private_and_unannotated(self):
        messages = [{"id": i, "type": "message", "date": "2026-01-01T10:00:00",
                     "date_unixtime": "1767261600", "text": f"Exemple synthétique {i}"}
                    for i in range(120)]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "export.json"
            path.write_text(json.dumps({"id": 42, "type": "public_channel", "messages": messages}))
            report, sample = MODULE.profile(path, 100, 20261120)
            other_report, other_sample = MODULE.profile(path, 100, 20261120)
        self.assertEqual(report, other_report)
        self.assertEqual(sample, other_sample)
        self.assertEqual(report["message_count"], 120)
        self.assertEqual(len({item["sample_id"] for item in sample}), 100)
        self.assertTrue(all(item["annotation"]["events"] is None for item in sample))
        self.assertTrue(all(item["annotation"]["status"] == "UNANNOTATED" for item in sample))
        self.assertTrue(all(item["channel_id"] == 42 for item in sample))

    def test_oversized_value_fails_explicitly(self):
        reader = MODULE.JsonStream(io.StringIO('"' + 'x' * 100 + '"'),
                                   chunk_size=7, max_value_chars=20)
        with self.assertRaises(ValueError):
            reader.value()

    def test_mixed_text_and_empty_media_are_not_invented_content(self):
        text, shape = MODULE.extract_text({"text": ["Avant ",
            {"type": "bold", "text": "un fait 🧭"}, " après"]})
        self.assertEqual(text, "Avant un fait 🧭 après")
        self.assertEqual(shape, "list")
        self.assertEqual(MODULE.extract_text({"text": "", "photo": "missing"}), ("", "string"))
        self.assertEqual(MODULE.extract_text({"text": [42]}), (None, "unsupported_list"))

    def test_metadata_after_messages_and_numeric_block_boundary(self):
        payload = '{"messages":[{"id":123456789,"text":"é\\n🧭"}],"id":123456789}'
        records = list(MODULE.export_records(BoundedRead(payload), chunk_size=7))
        self.assertEqual(records[0], ("message", {"id": 123456789, "text": "é\n🧭"}))
        self.assertEqual(records[1], ("metadata", ("id", 123456789)))

    def test_pairs_are_suggestions_with_no_truth_label(self):
        sample = [{"sample_id": "a", "source_type": "message", "raw_text": "Accident près du marché"},
                  {"sample_id": "b", "source_type": "message", "raw_text": "Autre accident près du marché"}]
        pairs = MODULE.suggested_pairs(sample)
        self.assertEqual(len(pairs), 1)
        self.assertIsNone(pairs[0]["label"])
        self.assertEqual(pairs[0]["status"], "UNANNOTATED")

    def test_rerun_preserves_annotation_work(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.json"
            target = Path(directory) / "output"
            path.write_text(json.dumps({"id": 42, "messages": [{"id": 1, "text": "Exemple"}]}))
            arguments = [str(SCRIPT), "--file", str(path), "--output-dir", str(target)]
            with mock.patch("sys.argv", arguments), mock.patch("sys.stdout", new_callable=io.StringIO):
                MODULE.main()
                MODULE.main()
            sample_path = target / "extraction_sample.json"
            sample = json.loads(sample_path.read_text())
            sample[0]["annotation"]["notes"] = "Travail de revue à conserver"
            saved = json.dumps(sample, ensure_ascii=False)
            sample_path.write_text(saved)
            with mock.patch("sys.argv", arguments), mock.patch("sys.stderr", new_callable=io.StringIO):
                with self.assertRaises(SystemExit) as error:
                    MODULE.main()
            self.assertEqual(error.exception.code, 2)
            self.assertEqual(sample_path.read_text(), saved)


if __name__ == "__main__":
    unittest.main()
