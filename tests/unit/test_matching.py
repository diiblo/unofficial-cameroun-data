"""Politique conservatrice et validation des arguments de revue, sans services."""

from contextlib import redirect_stdout, redirect_stderr
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"src"))
try:
    from telegram_data.cli import main
    from telegram_data.matching import blocking_reasons, propose_match
    from telegram_data.review import ReviewRepository, ReviewConflict, ReviewError
    from telegram_data.settings import Settings
finally:
    sys.path.pop(0)


class MatchingTests(unittest.TestCase):
    def setUp(self):
        self.candidate = dict(event_type="ACCIDENT",event_subtype="ROAD",event_date="2026-03-10",temporal_precision="DAY",
            location=dict(country="Cameroun",region="Littoral",city="Douala",location_precision="CITY"),impact={"death_count":3})
        self.neighbor = dict(event_id=1,event_type="ACCIDENT",event_subtype="ROAD",event_date="2026-03-10",temporal_precision="DAY",
            country="Cameroun",region="Littoral",city="Douala",signature_hash="same",current_revision_id=1,
            current_revision_no=1,impact={"death_count":2},cosine_similarity=1.0)

    def test_four_decisions_are_proposals_and_always_require_human_review(self):
        self.assertEqual(propose_match(self.candidate,[],signature_hash="same")["decision"],"NEW_EVENT")
        proposal = propose_match(self.candidate,[self.neighbor],signature_hash="same")
        self.assertEqual(proposal["decision"],"UPDATE_PROPOSED")
        same = deepcopy(self.candidate)
        same["impact"]["death_count"] = 2
        self.assertEqual(propose_match(same,[self.neighbor],signature_hash="same")["decision"],"SAME_EVENT")
        self.assertEqual(propose_match(same,[self.neighbor],signature_hash="different")["decision"],"REVIEW_REQUIRED")
        for candidate in (same,self.candidate):
            for neighbors in ([],[self.neighbor],[self.neighbor,self.neighbor]):
                self.assertTrue(propose_match(candidate,neighbors,signature_hash="same")["requires_review"])

    def test_blockers_override_identical_vectors_and_are_preserved(self):
        other = {**self.neighbor,"event_date":"2026-03-11","city":"Yaoundé","event_subtype":"OTHER_ACCIDENT"}
        result = propose_match(self.candidate,[other],signature_hash="same")
        self.assertEqual(result["decision"],"NEW_EVENT")
        self.assertEqual(set(result["neighbors"][0]["blockers"]),{"DATE_CONFLICT","CITY_CONFLICT","EVENT_SUBTYPE_CONFLICT"})
        exact = {**self.candidate,"temporal_precision":"EXACT","event_time":"10:00"}
        neighbor = {**self.neighbor,"temporal_precision":"EXACT","event_time":"11:00:00"}
        self.assertIn("TIME_CONFLICT",blocking_reasons(exact,neighbor))

    def test_missing_time_or_location_and_ambiguous_neighbors_never_create_automatically(self):
        for field in ("event_date","temporal_precision","location"):
            candidate = {**self.candidate,field:None}
            self.assertEqual(propose_match(candidate,[],signature_hash="same")["decision"],"REVIEW_REQUIRED")
        result = propose_match(self.candidate,[self.neighbor,{**self.neighbor,"event_id":2}],signature_hash="same")
        self.assertEqual(result["reason_code"],"AMBIGUOUS_NEIGHBORS")

    def test_unknown_impact_is_not_a_zero_or_an_update(self):
        self.candidate["impact"]["death_count"] = None
        self.assertEqual(propose_match(self.candidate,[self.neighbor],signature_hash="same")["decision"],"SAME_EVENT")
        self.candidate["impact"]["death_count"] = 0
        self.assertEqual(propose_match(self.candidate,[self.neighbor],signature_hash="same")["decision"],"UPDATE_PROPOSED")

    def test_review_requires_actor_reason_and_versions_before_connecting(self):
        repository = ReviewRepository(Settings(database_url="postgresql://test:secret-canary@db/app"))
        valid = dict(action="CREATE_EVENT",operator_id="synthetic-operator",reason="test",expected_version=1)
        with patch("psycopg.connect") as connect:
            for bad in ({"operator_id":None},{"reason":" "},{"expected_version":None},
                        {"action":"MERGE_EVENTS"},{"action":"LINK_EXISTING"},{"event_id":1}):
                with self.assertRaises(ReviewError):
                    repository.decide(1,**{**valid,**bad})
            connect.assert_not_called()

    def test_review_cli_returns_conflicts_and_does_not_invent_an_operator(self):
        env = {"DATABASE_URL":"postgresql://test:secret-canary@db/app"}
        output = StringIO()
        with patch.dict("os.environ",env,clear=True),redirect_stdout(output), \
                patch.object(ReviewRepository,"decide",side_effect=ReviewConflict("Version obsolète.")) as decide:
            self.assertEqual(main(["review","decide","1","--action","DEFER","--reason","test","--expected-version","1","--json"]),3)
            self.assertIsNone(decide.call_args.kwargs["operator_id"])
        self.assertEqual(json.loads(output.getvalue())["status"],"CONFLICT")
        self.assertNotIn("secret-canary",output.getvalue())
        with patch.dict("os.environ",{},clear=True),redirect_stderr(StringIO()):
            self.assertEqual(main(["review","list"]),2)


if __name__ == "__main__":
    unittest.main()
