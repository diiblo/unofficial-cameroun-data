"""Validation des plans et séparation explicite aperçu/application."""

from contextlib import redirect_stdout, redirect_stderr
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from telegram_data.cli import main
from telegram_data.corrections import CorrectionRepository, read_correction_plan, validate_plan
from telegram_data.extraction import IMPACT_FIELDS
from telegram_data.review import ReviewConflict, ReviewError
from telegram_data.settings import Settings


class CorrectionPlanTests(unittest.TestCase):
    def setUp(self):
        self.plan = {"operation":"CORRECT_EVENT","events":[{"event_id":1,"expected_revision":2}],
            "outputs":[{"event_id":1,"mention_ids":[1,2],"identity_mention_id":2,
                        "impacts":{field:{"source_mention_id":2} if field=="death_count" else None for field in IMPACT_FIELDS}}]}

    def test_plan_rejects_ambiguous_sources_partitions_and_missing_impact_choices(self):
        validate_plan(self.plan)
        invalid = []
        for key,value in (("event_id",99),("mention_ids",[1,1,2]),("identity_mention_id",3),
                          ("impacts",{"death_count":{"source_mention_id":2}})):
            plan = deepcopy(self.plan)
            plan["outputs"][0][key] = value
            invalid.append(plan)
        for value in (3,{}, {"source_mention_id":3}, {"source_mention_id":True}):
            plan = deepcopy(self.plan)
            plan["outputs"][0]["impacts"]["death_count"] = value
            invalid.append(plan)
        invalid.extend([[],{**self.plan,"unexpected":1},{**self.plan,"operation":"MERGE_EVENTS"},
                        {**self.plan,"events":[{"event_id":True,"expected_revision":2}]}])
        for plan in invalid:
            with self.subTest(plan=plan),self.assertRaises(ReviewError):
                validate_plan(plan)

    def test_split_merge_and_reassignment_shapes_are_explicit(self):
        output = self.plan["outputs"][0]
        split = {**self.plan,"operation":"SPLIT_EVENT","outputs":[{**output,"event_id":None,"mention_ids":[1],"identity_mention_id":1,
                 "impacts":{field:None for field in IMPACT_FIELDS}}, {**output,"event_id":None,"mention_ids":[2]}]}
        validate_plan(split)
        merge = {**self.plan,"operation":"MERGE_EVENTS","events":self.plan["events"]+[{"event_id":2,"expected_revision":1}]}
        validate_plan(merge)
        reassignment = {**merge,"operation":"REASSIGN_MENTIONS","outputs":[{**split["outputs"][0],"event_id":1},
                                                                                 {**split["outputs"][1],"event_id":2}]}
        validate_plan(reassignment)
        reassignment["outputs"][0]["event_id"] = None
        with self.assertRaises(ReviewError):
            validate_plan(reassignment)

    def test_plan_reader_bounds_size_and_rejects_duplicate_keys_without_echoing_input(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"plan.json"
            path.write_text(json.dumps(self.plan))
            self.assertEqual(read_correction_plan(path),self.plan)
            for content in ('{"operation":"secret-canary","operation":"CORRECT_EVENT"}',"secret-canary", " "*65537):
                path.write_text(content)
                with self.assertRaises(ReviewError) as error:
                    read_correction_plan(path)
                self.assertNotIn("secret-canary",str(error.exception))

    def test_application_requires_real_actor_and_reason_before_connecting(self):
        repository = CorrectionRepository(Settings(database_url="postgresql://test:secret-canary@db/app"))
        with patch("psycopg.connect") as connect:
            for kwargs in ({},{"operator_id":" " ,"reason":"test"},{"operator_id":"test","reason":" "}):
                with self.assertRaises(ReviewError):
                    repository.correct(self.plan,apply=True,**kwargs)
            connect.assert_not_called()

    def test_cli_previews_by_default_and_returns_version_conflicts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"plan.json"
            path.write_text(json.dumps(self.plan))
            env = {"DATABASE_URL":"postgresql://test:secret-canary@db/app"}
            args = ["review","correct","--plan",str(path),"--json"]
            with patch.dict("os.environ",env,clear=True),redirect_stdout(StringIO()), \
                    patch.object(CorrectionRepository,"correct",return_value={"status":"PREVIEW"}) as correct:
                self.assertEqual(main(args),0)
                self.assertFalse(correct.call_args.kwargs["apply"])
                self.assertIsNone(correct.call_args.kwargs["operator_id"])
            with patch.dict("os.environ",env,clear=True),redirect_stdout(StringIO()), \
                    patch.object(CorrectionRepository,"correct",side_effect=ReviewConflict("Version obsolète.")) as correct:
                self.assertEqual(main(args+["--apply","--operator","test","--reason","test"]),3)
                self.assertTrue(correct.call_args.kwargs["apply"])
            with redirect_stderr(StringIO()),self.assertRaises(SystemExit):
                main(["review","list","--apply"])
