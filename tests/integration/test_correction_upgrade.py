"""Migration d’une décision synthétique préexistante au schéma de corrections."""

import json
from uuid import uuid4

from telegram_data.corrections import CorrectionRepository
from telegram_data.extraction import IMPACT_FIELDS
from telegram_data.migrations import load_migrations, run_migrations
from test_review import ReviewFixture


class CorrectionUpgradeTests(ReviewFixture):
    def setUp(self):
        self.migration_catalog = tuple(x for x in load_migrations() if x.version <= 5)
        super().setUp()

    def test_upgrade_backfills_assignments_and_preserves_preexisting_decision(self):
        case = self.candidate(2)
        action_id = str(uuid4())
        # Écriture du contrat historique 0005 dans cette seule base jetable.
        with self.review.transaction() as connection:
            candidate = connection.execute("SELECT * FROM staging.event_candidates WHERE candidate_id=%s",
                                           (case["candidate_id"],)).fetchone()
            payload = candidate["normalized_json"]
            event_id = self.review._create_event(connection,candidate,payload)
            connection.execute("INSERT INTO audit.review_actions "
                "(action_id,review_case_id,case_version,candidate_id,action,operator_id,reason,event_id,processing_run_id) "
                "VALUES (%s,%s,1,%s,'CREATE_EVENT','legacy-synthetic','Décision synthétique avant migration.',%s,%s)",
                (action_id,case["review_case_id"],candidate["candidate_id"],event_id,candidate["processing_run_id"]))
            revision = connection.execute("INSERT INTO core.event_revisions (event_id,revision_no,after_json,action_id) "
                "VALUES (%s,1,%s::jsonb,%s) RETURNING revision_id",(event_id,json.dumps(payload),action_id)).fetchone()["revision_id"]
            connection.execute("UPDATE core.events SET current_revision_id=%s WHERE event_id=%s",(revision,event_id))
            connection.execute("INSERT INTO core.event_impacts (event_id,revision_id,death_count) VALUES (%s,%s,2)",(event_id,revision))
            self.review._mention(connection,event_id,candidate,payload,action_id)
            self.review._embeddings(connection,event_id,1,candidate_embedding_id=case["proposal"]["candidate_embedding_id"])
            connection.execute("UPDATE staging.event_candidates SET quality_status='HUMAN_VALIDATED' WHERE candidate_id=%s",(candidate["candidate_id"],))
            connection.execute("UPDATE staging.review_cases SET status='RESOLVED',case_version=2 WHERE review_case_id=%s",(case["review_case_id"],))
            self.review._finish_apply(connection,candidate,"CREATE_EVENT",event_id,action_id)
        actions = self.query("SELECT * FROM audit.review_actions")
        old_revisions = self.query("SELECT revision_id,event_id,revision_no,after_json,action_id FROM core.event_revisions")
        result = run_migrations(self.settings,apply=True,migrations=tuple(x for x in load_migrations() if x.version <= 6))
        self.assertEqual(result["applied"],["0006_canonical_corrections.sql"])
        self.assertEqual(self.query("SELECT * FROM audit.review_actions"),actions)
        self.assertEqual(self.query("SELECT revision_id,event_id,revision_no,after_json,action_id FROM core.event_revisions"),old_revisions)
        mention_id, assigned = self.query("SELECT mention_id,event_id FROM core.event_mention_assignments")[0]
        self.assertEqual(assigned,event_id)
        plan = {"operation":"CORRECT_EVENT","events":[{"event_id":event_id,"expected_revision":1}],
            "outputs":[{"event_id":event_id,"mention_ids":[mention_id],"identity_mention_id":mention_id,
                        "impacts":{key:None for key in IMPACT_FIELDS}}]}
        CorrectionRepository(self.settings).correct(plan,operator_id="synthetic-corrector",reason="Bilan remis explicitement à inconnu.",apply=True)
        self.assertEqual(self.query("SELECT death_count FROM core.event_impacts"),[(None,)])
        self.assertEqual(len(self.review.show_event(event_id)["revisions"]),2)
