"""Corrections, fusions et séparations auditées sur données synthétiques."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from unittest.mock import patch

import psycopg

from telegram_data.corrections import CorrectionRepository
from telegram_data.extraction import IMPACT_FIELDS
from telegram_data.review import ReviewConflict, ReviewError
from test_review import ReviewFixture


class CanonicalCorrectionTests(ReviewFixture):
    def setUp(self):
        super().setUp()
        self.corrections = CorrectionRepository(self.settings)

    def mention(self, case):
        return self.query("SELECT mention_id FROM core.event_mentions WHERE candidate_id=%s", (case["candidate_id"],))[0][0]

    def output(self, target, mentions, identity, **sources):
        return {"event_id":target,"mention_ids":mentions,"identity_mention_id":identity,
                "impacts":{field:{"source_mention_id":sources[field]} if field in sources else None for field in IMPACT_FIELDS}}

    def plan(self, operation, events, outputs):
        return {"operation":operation,"events":[{"event_id":event_id,"expected_revision":revision} for event_id,revision in events],
                "outputs":outputs}

    def apply(self, plan):
        return self.corrections.correct(plan,operator_id="synthetic-corrector",reason="Correction synthétique vérifiée.",apply=True)

    def two_events(self):
        a, b = self.candidate(2), self.candidate(3)
        first = self.decide(a,"CREATE_EVENT")["event_id"]
        second = self.decide(b,"CREATE_EVENT")["event_id"]
        ma, mb = self.mention(a), self.mention(b)
        return first,second,ma,mb

    def merge_plan(self):
        first, second, ma, mb = self.two_events()
        return self.plan("MERGE_EVENTS",[(first,1),(second,1)],
                         [self.output(first,[ma,mb],ma,death_count=mb)]),first,second,ma,mb

    def test_preview_and_identity_correction_preserve_history_and_update_vector(self):
        a = self.candidate(2,neighborhood="Akwa",injured=7)
        event_id = self.decide(a,"CREATE_EVENT")["event_id"]
        b = self.candidate(3,neighborhood="Makepe Missoke")
        self.decide(b,"LINK_EXISTING",event_id=event_id,expected_event_revision=1)
        ma, mb = self.mention(a), self.mention(b)
        plan = self.plan("CORRECT_EVENT",[(event_id,1)],
            [self.output(event_id,[ma,mb],mb,death_count=mb,injured_count=ma)])
        before = self.query("SELECT count(*) FROM core.locations")[0][0]
        self.assertEqual(self.corrections.correct(plan)["status"],"PREVIEW")
        self.assertEqual(self.query("SELECT count(*) FROM core.locations"),[(before,)])
        self.assertEqual(self.query("SELECT count(*) FROM audit.canonical_corrections"),[(0,)])
        result = self.apply(plan)
        self.assertEqual(result["status"],"APPLIED")
        self.assertEqual(self.query("SELECT neighborhood,current_revision_no FROM core.events"),[("Makepe Missoke",2)])
        self.assertEqual(self.query("SELECT death_count,injured_count FROM core.event_impacts"),[(3,7)])
        view = self.review.show_event(event_id)
        self.assertEqual(len(view["revisions"]),2)
        self.assertEqual(view["revisions"][1]["operator_id"],"synthetic-corrector")
        self.assertEqual(view["revisions"][0]["after_json"]["location"]["neighborhood"],"Akwa")
        self.assertEqual(self.query("SELECT count(*) FROM core.event_embeddings WHERE is_current"),[(1,)])
        self.assertEqual(self.query("SELECT count(DISTINCT signature_hash) FROM core.event_embeddings"),[(2,)])
        self.assertEqual(len(view["corrections"]),1)
        for table in ("audit.canonical_corrections","audit.correction_events"):
            with self.assertRaises(psycopg.Error) as error:
                self.query(f"DELETE FROM {table}")
            self.assertEqual(error.exception.sqlstate,"55000")
        # Une recherche ultérieure présente l’identité et les compteurs corrigés.
        case = self.candidate(3,neighborhood="Makepe Missoke")
        self.assertEqual(case["proposal"]["decision"],"SAME_EVENT")
        later = self.candidate(4,neighborhood="Makepe Missoke")
        self.decide(later,"ACCEPT_UPDATE",event_id=event_id,expected_event_revision=2)
        current = self.review.show_event(event_id)["after_json"]
        self.assertEqual(current["impact_source_mentions"]["death_count"],self.mention(later))
        self.assertEqual(current["impact_source_mentions"]["injured_count"],ma)
        self.assertEqual(current["impact"]["injured_count"],7)

    def test_merge_retains_original_mentions_and_chooses_three_without_summing(self):
        plan, first, second, ma, mb = self.merge_plan()
        self.apply(plan)
        self.assertEqual(self.query("SELECT event_id,status FROM core.events ORDER BY event_id"),[(first,"ACTIVE"),(second,"MERGED")])
        self.assertEqual(self.query("SELECT death_count FROM core.event_impacts WHERE event_id=%s",(first,)),[(3,)])
        self.assertEqual(self.query("SELECT mention_id,event_id FROM core.event_mentions ORDER BY mention_id"),[(ma,first),(mb,second)])
        self.assertEqual(self.query("SELECT event_id FROM core.event_mention_assignments ORDER BY mention_id"),[(first,),(first,)])
        self.assertEqual(len(self.review.show_event(first)["observations"]),self.query(
            "SELECT count(*) FROM core.event_observations WHERE mention_id=ANY(%s)",([ma,mb],))[0][0])
        archived = self.review.show_event(second)
        self.assertEqual(archived["after_json"]["successor_event_ids"],[first])
        self.assertEqual(len(archived["corrections"]),1)
        self.assertEqual(len(archived["reassignments"]),1)
        self.assertEqual(archived["observations"],[])
        self.assertTrue(archived["historical_observations"])
        case = self.candidate(3)
        self.assertEqual([row["event_id"] for row in case["proposal"]["neighbors"]],[first])
        with self.assertRaises(psycopg.Error) as error:
            self.query("DELETE FROM audit.mention_reassignments")
        self.assertEqual(error.exception.sqlstate,"55000")

    def test_split_partitions_sources_archives_parent_and_reconciles_each_impact(self):
        a = self.candidate(2,neighborhood="Akwa")
        parent = self.decide(a,"CREATE_EVENT")["event_id"]
        b = self.candidate(3,neighborhood="Makepe Missoke")
        self.decide(b,"LINK_EXISTING",event_id=parent,expected_event_revision=1)
        ma, mb = self.mention(a), self.mention(b)
        plan = self.plan("SPLIT_EVENT",[(parent,1)],
            [self.output(None,[ma],ma,death_count=ma),self.output(None,[mb],mb,death_count=mb)])
        result = self.apply(plan)
        children = [row["event_id"] for row in result["outputs"]]
        self.assertEqual(len(set(children)),2)
        self.assertNotIn(parent,children)
        self.assertEqual(self.query("SELECT status FROM core.events WHERE event_id=%s",(parent,)),[("SPLIT_ARCHIVED",)])
        self.assertEqual(self.query("SELECT p.death_count FROM core.event_impacts p JOIN core.events e USING(event_id) "
                                   "WHERE e.status='ACTIVE' ORDER BY e.event_id"),[(2,),(3,)])
        self.assertEqual(self.query("SELECT event_id FROM core.event_mention_assignments ORDER BY mention_id"),[(children[0],),(children[1],)])
        self.assertEqual(self.query("SELECT count(*) FROM core.event_embeddings WHERE is_current"),[(2,)])
        self.assertEqual(self.review.show_event(parent)["after_json"]["successor_event_ids"],children)

    def test_reassign_keeps_each_event_and_records_a_new_revision_for_both(self):
        first, second, ma, mb = self.two_events()
        c = self.candidate(4)
        self.decide(c,"LINK_EXISTING",event_id=first,expected_event_revision=1)
        mc = self.mention(c)
        plan = self.plan("REASSIGN_MENTIONS",[(first,1),(second,1)],
            [self.output(first,[ma],ma,death_count=ma),self.output(second,[mb,mc],mb,death_count=mc)])
        self.apply(plan)
        self.assertEqual(self.query("SELECT current_revision_no,status FROM core.events ORDER BY event_id"),[(2,"ACTIVE")]*2)
        self.assertEqual(self.query("SELECT death_count FROM core.event_impacts ORDER BY event_id"),[(2,),(4,)])
        self.assertEqual(self.query("SELECT from_event_id,to_event_id FROM audit.mention_reassignments"),[(first,second)])
        self.assertEqual(self.query("SELECT count(*) FROM audit.review_actions"),[(3,)])
        self.assertEqual(len(self.review.show_event(second)["mentions"]),2)

    def test_incomplete_partition_and_unsupported_impact_have_no_effect(self):
        plan, first, second, ma, mb = self.merge_plan()
        missing = deepcopy(plan)
        missing["outputs"][0]["mention_ids"] = [ma]
        missing["outputs"][0]["impacts"]["death_count"] = {"source_mention_id":ma}
        with self.assertRaises(ReviewConflict):
            self.apply(missing)
        unsupported = deepcopy(plan)
        unsupported["outputs"][0]["impacts"]["injured_count"] = {"source_mention_id":ma}
        with self.assertRaises(ReviewError):
            self.apply(unsupported)
        self.assertEqual(self.query("SELECT status,current_revision_no FROM core.events"),[("ACTIVE",1)]*2)
        self.assertEqual(self.query("SELECT count(*) FROM audit.canonical_corrections"),[(0,)])

    def test_concurrent_plans_conflict_without_partial_changes(self):
        plan, first, second, ma, mb = self.merge_plan()
        def apply():
            try:
                return self.apply(plan)["status"]
            except ReviewConflict:
                return "CONFLICT"
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _:apply(),range(2)))
        self.assertCountEqual(results,["APPLIED","CONFLICT"])
        self.assertEqual(self.query("SELECT count(*) FROM audit.canonical_corrections"),[(1,)])

    def test_new_mention_after_preview_invalidates_plan_without_revision_change(self):
        plan, first, second, ma, mb = self.merge_plan()
        self.corrections.correct(plan)
        self.decide(self.candidate(3),"LINK_EXISTING",event_id=second,expected_event_revision=1)
        with self.assertRaises(ReviewConflict):
            self.apply(plan)
        self.assertEqual(self.query("SELECT status,current_revision_no FROM core.events"),[("ACTIVE",1)]*2)

    def test_changed_source_is_refused_and_current_revision_is_preserved(self):
        plan, first, second, ma, mb = self.merge_plan()
        self.query("UPDATE staging.event_candidates SET normalized_json=jsonb_set(normalized_json,'{impact,death_count}','99') "
                   "WHERE candidate_id=(SELECT candidate_id FROM core.event_mentions WHERE mention_id=%s)",(ma,))
        with self.assertRaises(ReviewConflict):
            self.apply(plan)
        self.assertEqual(self.query("SELECT count(*) FROM audit.canonical_corrections"),[(0,)])

    def test_failure_after_reassignment_rolls_back_every_projection_and_audit(self):
        plan, first, second, ma, mb = self.merge_plan()
        original = self.corrections._revision
        calls = []
        def failing(*args,**kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise ReviewError("Échec synthétique après réaffectation.")
            return original(*args,**kwargs)
        with patch.object(self.corrections,"_revision",side_effect=failing):
            with self.assertRaises(ReviewError):
                self.apply(plan)
        self.assertEqual(self.query("SELECT count(*) FROM audit.mention_reassignments"),[(0,)])
        self.assertEqual(self.query("SELECT event_id FROM core.event_mention_assignments ORDER BY mention_id"),[(first,),(second,)])
        self.assertEqual(self.query("SELECT status,current_revision_no FROM core.events ORDER BY event_id"),[("ACTIVE",1)]*2)
        self.assertEqual(self.query("SELECT count(*) FROM core.event_revisions"),[(2,)])
        self.assertEqual(self.query("SELECT count(*) FROM core.event_embeddings WHERE is_current"),[(2,)])
        self.apply(plan)
