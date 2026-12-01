"""Tests unitaires hors ligne du contrôle et gel aveugle du HOLDOUT (Gate 1)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import freeze_holdout
finally:
    sys.path.pop(0)


class HoldoutFreezeTests(unittest.TestCase):
    def _sample_sources(self):
        t1 = "Accident de la route à Douala faisant 1 blessé."
        t2 = "Bonjour à tous."
        return [
            {
                "message_id": 101,
                "published_unixtime": 1710000000,
                "date_raw": "2026-03-10T08:00:00",
                "reservation_group": "reserved-2026-1",
                "channel_id": 1,
                "raw_text": t1,
                "text_sha256": hashlib.sha256(t1.encode("utf-8")).hexdigest(),
            },
            {
                "message_id": 102,
                "published_unixtime": 1710000100,
                "date_raw": "2026-03-10T09:00:00",
                "reservation_group": "reserved-2026-1",
                "channel_id": 1,
                "raw_text": t2,
                "text_sha256": hashlib.sha256(t2.encode("utf-8")).hexdigest(),
            },
        ]

    def test_blind_check_counts_placeholders_free_text_and_valid_json_without_leaking_text(self):
        sources = self._sample_sources()
        ev = {
            "event_type": "ACCIDENT",
            "event_subtype": "ROAD",
            "event_date_raw": None,
            "event_time_raw": None,
            "location": {
                "country_raw": None,
                "region_raw": None,
                "city_raw": "Douala",
                "district_raw": None,
                "neighborhood_raw": None,
                "locality_raw": None,
            },
            "impact": {
                "death_count": None,
                "injured_count": 1,
                "missing_count": None,
                "displaced_count": None,
                "arrested_count": None,
                "kidnapped_count": None,
                "rescued_count": None,
            },
            "context_tags": [],
            "weapon_raw": None,
            "factual_summary": "Accident routier à Douala.",
            "evidence": [
                {"field": "event_type", "quote": "Accident de la route"},
                {"field": "event_subtype", "quote": "Accident de la route"},
                {"field": "location.city_raw", "quote": "Douala"},
                {"field": "impact.injured_count", "quote": "1 blessé"},
            ],
        }
        md_ready = (
            "# Lot réservé\n\n"
            "## message-101\n\nPublication : 2026-03-10\n\n"
            f"```\n{sources[0]['raw_text']}\n```\n\n"
            "Décision humaine :\n```json\n"
            + json.dumps({"is_relevant": True, "events": [ev]}, ensure_ascii=False)
            + "\n```\n\n"
            "## message-102\n\nPublication : 2026-03-10\n\n"
            f"```\n{sources[1]['raw_text']}\n```\n\n"
            'Décision humaine : {"is_relevant": false, "events": []}\n'
        )
        summary, sample_out, records_out = freeze_holdout.parse_holdout_markdown(md_ready, sources, annotator_id="diiblo")
        self.assertTrue(summary["ready_to_freeze"])
        self.assertEqual(summary["valid_json_decisions"], 2)
        self.assertEqual(summary["relevant_count"], 1)
        self.assertEqual(summary["irrelevant_count"], 1)
        self.assertEqual(len(sample_out), 2)
        self.assertEqual(records_out[0]["annotation"]["split"], "HOLDOUT")

        md_free = (
            "# Lot réservé\n\n"
            "## message-101\n\n"
            f"```\n{sources[0]['raw_text']}\n```\n\n"
            "Décision humaine : accident routier à Douala, 1 blessé.\n\n"
            "## message-102\n\n"
            f"```\n{sources[1]['raw_text']}\n```\n\n"
            "Décision humaine : à renseigner.\n"
        )
        summary_free, _, _ = freeze_holdout.parse_holdout_markdown(md_free, sources)
        self.assertFalse(summary_free["ready_to_freeze"])
        self.assertEqual(summary_free["unchanged_placeholder"], 1)
        self.assertEqual(summary_free["free_text_or_invalid_json_decisions"], 1)
        self.assertNotIn("Douala", json.dumps(summary_free))


if __name__ == "__main__":
    unittest.main()
