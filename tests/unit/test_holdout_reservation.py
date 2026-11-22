"""Réservation de candidats à l'évaluation sur des textes fabriqués."""

import hashlib
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
SPEC = importlib.util.spec_from_file_location("reserve_holdout", SCRIPTS / "reserve_holdout.py")
MODULE = importlib.util.module_from_spec(SPEC)
sys.path.insert(0, str(SCRIPTS))
try:
    SPEC.loader.exec_module(MODULE)
finally:
    sys.path.pop(0)


def row(identity, date, text):
    dt = datetime.fromisoformat(date).replace(tzinfo=timezone.utc)
    epoch = int(dt.timestamp())
    return {"message_id": identity, "text_sha256": MODULE.digest(text), "has_text": bool(text.strip()),
            "source_type": "message", "published_unixtime": epoch, "day_utc": epoch // 86400,
            "year_utc": dt.year, "week_start_day_utc": epoch // 86400 - dt.weekday(), "text_format": "string"}


class HoldoutReservationTests(unittest.TestCase):
    def test_exact_copies_expand_temporal_guard_inclusively(self):
        rows = [row(1, "2023-01-10", "Connu"), row(2, "2023-03-10", "Connu"),
                row(3, "2023-03-11", "Voisin de copie"), row(4, "2023-01-17", "À sept jours"),
                row(5, "2023-01-18", "À huit jours")]
        picked, _, result = MODULE.choose(rows, {1}, set(), weeks_per_year=1, per_week=1)
        self.assertEqual([item["message_id"] for item in picked], [5])
        self.assertEqual(result["protected_messages_with_exact_copies"], 2)

    def test_selection_is_stable_when_source_order_changes(self):
        rows = [row(i, f"2024-0{i}-10", f"Texte {i}") for i in range(1, 5)]
        first = MODULE.choose(rows, set(), set(), weeks_per_year=2, per_week=1)
        self.assertEqual(first, MODULE.choose(list(reversed(rows)), set(), set(), weeks_per_year=2, per_week=1))
        self.assertEqual(len(first[0]), 2)

    def test_selected_exact_duplicates_do_not_count_twice(self):
        rows = [row(1, "2024-01-10", "Identique"), row(2, "2024-02-10", "Identique")]
        picked, _, result = MODULE.choose(rows, set(), set(), weeks_per_year=2, per_week=1)
        self.assertEqual(len(picked), 1)
        self.assertEqual(result["missing_weeks_by_year"], {"2024": 1})

    def test_no_eligible_week_is_reported_as_a_shortfall(self):
        rows = [row(1, "2024-01-10", "Connu")]
        picked, groups, result = MODULE.choose(rows, {1}, set())
        self.assertEqual((picked, groups), ([], []))
        self.assertEqual(result["missing_weeks_by_year"], {"2024": 2})

    def test_empty_and_service_messages_are_not_selected(self):
        rows = [row(1, "2024-01-10", ""), dict(row(2, "2024-02-10", "Service"), source_type="service"),
                row(3, "2024-03-10", "Récit")]
        picked, _, _ = MODULE.choose(rows, set(), set())
        self.assertEqual([item["message_id"] for item in picked], [3])

    def test_invalid_exclusions_and_parameters_are_rejected(self):
        rows = [row(1, "2024-01-10", "Récit")]
        for ids, options in (({99}, {}), (set(), {"guard_days": -1}), (set(), {"per_week": True}),
                             (set(), {"weeks_per_year": 0})):
            with self.assertRaises(ValueError):
                MODULE.choose(rows, ids, set(), **options)

    def export(self, folder):
        path = Path(folder) / "synthetic.json"
        messages = []
        for r in [row(1, "2023-01-10", "Connu"), row(2, "2024-02-10", "CANARY-HOLDOUT-SECRET")]:
            messages.append({"id": r["message_id"], "type": "message", "date_unixtime": str(r["published_unixtime"]),
                             "date": "2024-02-10T00:00:00", "text": "Connu" if r["message_id"] == 1 else "CANARY-HOLDOUT-SECRET"})
        path.write_text(json.dumps({"id": 42, "messages": messages}))
        fingerprint = hashlib.sha256(path.read_bytes()).hexdigest()
        manifest = {"source_export_sha256": fingerprint, "memberships": [
            {"channel_id": 42, "split": "CALIBRATION", "message_id": 1, "text_sha256": MODULE.digest("Connu")}]}
        log = {"source_export_sha256": fingerprint, "message_ids": []}
        return path, manifest, log

    def test_reserved_packet_is_unannotated_and_not_a_frozen_holdout(self):
        with tempfile.TemporaryDirectory() as directory:
            path, manifest, log = self.export(directory)
            original = path.read_bytes()
            result, sources, packet = MODULE.reserve(path, MODULE.encoded(manifest).encode(), MODULE.encoded(log).encode(), weeks_per_year=1, per_week=1)
            self.assertEqual(result["status"], "RESERVATION_ONLY")
            self.assertEqual(result["independence_status"], "NOT_ESTABLISHED")
            self.assertEqual(result["summary"]["holdout_references"], 0)
            self.assertEqual(sources[0]["annotation"]["status"], "UNANNOTATED")
            self.assertIsNone(sources[0]["annotation"]["split"])
            self.assertNotIn("CANARY-HOLDOUT-SECRET", MODULE.encoded(result["summary"]))
            self.assertIn("CANARY-HOLDOUT-SECRET", packet)
            self.assertEqual(original, path.read_bytes())

    def test_source_fingerprint_channel_and_calibration_hash_are_verified(self):
        with tempfile.TemporaryDirectory() as directory:
            path, manifest, log = self.export(directory)
            for key, value in (("channel_id", 99), ("text_sha256", "wrong"), ("split", "HOLDOUT")):
                old = manifest["memberships"][0][key]
                manifest["memberships"][0][key] = value
                with self.assertRaises(ValueError):
                    MODULE.reserve(path, MODULE.encoded(manifest).encode(), MODULE.encoded(log).encode())
                manifest["memberships"][0][key] = old
            log["source_export_sha256"] = "wrong"
            with self.assertRaisesRegex(ValueError, "Empreinte"):
                MODULE.reserve(path, MODULE.encoded(manifest).encode(), MODULE.encoded(log).encode())


if __name__ == "__main__":
    unittest.main()
