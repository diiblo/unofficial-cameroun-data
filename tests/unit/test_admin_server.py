from __future__ import annotations

import json
from pathlib import Path
from threading import Thread
import unittest
from http.server import ThreadingHTTPServer
from urllib.request import urlopen

from telegram_data.admin_server import AdminStore, make_admin_handler, parse_nullable_int
from telegram_data.settings import Settings


class AdminServerUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = Settings(database_url="postgresql://user:pass@db:5432/app", operator_id="diiblo")
        self.store = AdminStore(self.settings)

    def test_parse_nullable_int_preserves_none_and_zero_and_rejects_negative_or_bool(self) -> None:
        self.assertIsNone(parse_nullable_int(None))
        self.assertIsNone(parse_nullable_int(""))
        self.assertEqual(parse_nullable_int(0), 0)
        self.assertEqual(parse_nullable_int("3"), 3)
        with self.assertRaises(ValueError):
            parse_nullable_int(-1)
        with self.assertRaises(ValueError):
            parse_nullable_int(True)

    def test_validate_fields_normalizes_cameroon_geo_and_rejects_invalid_taxonomy(self) -> None:
        cleaned = self.store._validate_fields(
            {
                "event_type": "CRIME",
                "event_subtype": "FEMICIDE",
                "weapon_raw": "Arme blanche",
                "context_tags": ["GENDER_BASED", "UNKNOWN_IGNORED"],
                "city": "Yaoundé, Santa Barbara",
                "event_date": "2023-08-22",
                "event_time": "17:07",
                "temporal_precision": "DAY",
                "death_count": "1",
                "injured_count": "",
                "factual_summary": "Incident mortel signalé à Santa Barbara.",
            }
        )
        self.assertEqual(cleaned["event_subtype"], "FEMICIDE")
        self.assertEqual(cleaned["context_tags"], ["GENDER_BASED"])
        self.assertEqual(cleaned["loc"].region, "Centre")
        self.assertEqual(cleaned["loc"].city, "Yaoundé")
        self.assertEqual(cleaned["loc"].neighborhood, "Santa Barbara")
        self.assertEqual(cleaned["impacts"]["death_count"], 1)
        self.assertIsNone(cleaned["impacts"]["injured_count"])

        with self.assertRaises(ValueError):
            self.store._validate_fields(
                {
                    "event_type": "ACCIDENT",
                    "event_subtype": "FEMICIDE",
                    "factual_summary": "Incompatible",
                }
            )

    def test_healthz_endpoint_responds_ok(self) -> None:
        handler = make_admin_handler(self.store, Path("/tmp"))
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = server.server_address[1]
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen(f"http://127.0.0.1:{port}/healthz", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.read().decode().strip(), "ok")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
