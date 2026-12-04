from __future__ import annotations

import json
from pathlib import Path
from threading import Thread
import unittest
from http.server import ThreadingHTTPServer
from urllib.request import urlopen

from telegram_data.admin_server import (
    AdminStore,
    _extract_evidence_quotes,
    _location_key,
    make_admin_handler,
    parse_nullable_int,
)
from telegram_data.jobs import canonical_sha256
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

    def test_items_filters_and_restore_route_dispatch(self) -> None:
        from urllib.request import Request

        captured: dict[str, object] = {}

        class FakeStore(AdminStore):
            def list_items(self, **kwargs):  # type: ignore[override]
                captured["list"] = kwargs
                return {"tab": kwargs["tab"], "items": [], "total": 0, "has_more": False}

            def restore_event(self, event_id: int):  # type: ignore[override]
                captured["restore"] = event_id
                return {"status": "OK", "event_id": event_id, "counts": {"pending": 0, "published": 1, "rejected": 0}}

        handler = make_admin_handler(FakeStore(self.settings), Path("/tmp"))
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = server.server_address[1]
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen(
                f"http://127.0.0.1:{port}/api/items?tab=published&q=douala&region=Littoral&event_type=CRIME&geo_issue=1&limit=50&offset=50",
                timeout=3,
            ) as resp:
                payload = json.loads(resp.read().decode())
                self.assertEqual(payload["total"], 0)
                self.assertFalse(payload["has_more"])
            self.assertEqual(
                captured["list"],
                {
                    "tab": "published",
                    "query": "douala",
                    "region": "Littoral",
                    "event_type": "CRIME",
                    "geo_issue": True,
                    "limit": 50,
                    "offset": 50,
                },
            )

            req = Request(
                f"http://127.0.0.1:{port}/api/items/event/42/restore",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(req, timeout=3) as resp:
                restored = json.loads(resp.read().decode())
                self.assertEqual(restored["event_id"], 42)
            self.assertEqual(captured["restore"], 42)
        finally:
            server.shutdown()
            server.server_close()

    def test_evidence_extraction_and_canonical_location_key(self) -> None:
        self.assertEqual(
            _extract_evidence_quotes({"evidence": [{"field": "event_type", "quote": "braquage"}]}),
            ["braquage"],
        )
        self.assertEqual(
            _extract_evidence_quotes({"evidence_quotes": ["fallback quote"]}),
            ["fallback quote"],
        )
        cleaned = self.store._validate_fields(
            {
                "event_type": "CRIME",
                "event_subtype": "THEFT",
                "city": "Douala",
                "factual_summary": "Vol à Douala.",
            }
        )
        loc = cleaned["loc"]
        expected_key = canonical_sha256(
            {
                "city": loc.city,
                "country": loc.country,
                "department": cleaned["department"],
                "district": loc.district,
                "geo_ref_version": loc.geo_ref_version,
                "latitude": loc.latitude,
                "location_precision": loc.location_precision,
                "locality": loc.locality,
                "longitude": loc.longitude,
                "neighborhood": loc.neighborhood,
                "region": loc.region,
            }
        )
        self.assertEqual(_location_key(loc, cleaned["department"]), expected_key)

    def test_save_item_link_existing_and_revision_trail_and_reject_uses_decide(self) -> None:
        from unittest.mock import patch

        executed: list[tuple[str, tuple]] = []

        class FakeCursor:
            def __init__(self) -> None:
                self._next: list[tuple] = []

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, sql: str, params=None) -> None:
                executed.append((sql.strip(), tuple(params or ())))
                if "SELECT current_revision_no FROM core.events" in sql:
                    self._next = [(3,)]
                elif "SELECT e.current_revision_no, r.after_json" in sql:
                    self._next = [(3, {"impact": {"death_count": 1}, "impact_sources": {"death_count": 99}})]
                elif "INSERT INTO core.event_revisions" in sql:
                    self._next = [(44,)]
                elif "INSERT INTO core.locations" in sql:
                    self._next = [(12,)]
                elif "SELECT count(*)" in sql:
                    self._next = [(0,)]

            def fetchone(self):
                return self._next.pop(0) if self._next else (0,)

        class FakeConn:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def cursor(self):
                return FakeCursor()

            def commit(self) -> None:
                pass

        decide_calls: list[tuple[tuple, dict]] = []

        class FakeReviewRepo:
            def __init__(self, settings) -> None:
                pass

            def decide(self, *args, **kwargs):
                decide_calls.append((args, kwargs))
                return {"status": "APPLIED", "event_id": kwargs.get("event_id") or 7}

        store = AdminStore(self.settings)
        with patch.object(store, "_connect", return_value=FakeConn()), patch(
            "telegram_data.review.ReviewRepository", FakeReviewRepo
        ):
            res = store.save_item(
                "review_case",
                15,
                {
                    "case_version": 2,
                    "decision": "LINK_EXISTING",
                    "target_event_id": 7,
                    "reason": "Rattachement admin",
                    "fields": {
                        "event_type": "CRIME",
                        "event_subtype": "THEFT",
                        "city": "Yaoundé",
                        "death_count": 2,
                        "factual_summary": "Fait mis à jour.",
                    },
                },
            )
            store.reject_item("review_case", 16, {"case_version": 4, "reason": "Hors sujet"})

        self.assertEqual(res["event_id"], 7)
        self.assertEqual(res["revision_no"], 4)
        self.assertEqual(decide_calls[0][0], (15,))
        self.assertEqual(decide_calls[0][1]["action"], "LINK_EXISTING")
        self.assertEqual(decide_calls[0][1]["expected_version"], 2)
        self.assertEqual(decide_calls[0][1]["event_id"], 7)
        self.assertEqual(decide_calls[0][1]["expected_event_revision"], 3)
        self.assertEqual(decide_calls[1][0], (16,))
        self.assertEqual(decide_calls[1][1]["action"], "REJECT_CANDIDATE")
        self.assertEqual(decide_calls[1][1]["expected_version"], 4)

        rev_inserts = [p for sql, p in executed if "INSERT INTO core.event_revisions" in sql]
        self.assertEqual(len(rev_inserts), 1)
        after_json = json.loads(rev_inserts[0][3])
        self.assertEqual(after_json["impact"]["death_count"], 2)
        self.assertEqual(after_json["impact_sources"]["death_count"], "admin:diiblo")
        self.assertTrue(any("INSERT INTO audit.canonical_corrections" in sql for sql, _ in executed))
        self.assertTrue(any("INSERT INTO core.event_impacts" in sql for sql, _ in executed))


if __name__ == "__main__":
    unittest.main()
