"""Shared memory/PostgreSQL persistence contract; SQL integration is opt-in."""

import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from contextlib import nullcontext
from uuid import uuid4

from app.storage import MemoryRepository, PostgresRepository, SessionConflict


class StorageContract:
    def test_code_denominator_is_derived_from_checked_matches_after_reopen(self):
        from datetime import datetime, timedelta, timezone
        now=datetime.now(timezone.utc)
        texts=['Built a company cache','Built a project cache','Wrote project tests','Created an unmapped project']
        code={'scope_version':2,'claims':[
            {'claim':texts[0],'status':'not_checked','checked':False,'section':'experience'},
            {'claim':texts[1],'status':'in_code','checked':True},
            {'claim':texts[2],'status':'not_found','checked':True},
            {'claim':texts[3],'status':'not_checked','checked':False}]}
        report={'final':{'findings':[]},'claim_contexts':[{'id':'claim_1','section':'experience'}],
                'projects':[{'id':'project_1','name':'Synthetic project','repo':'https://github.com/example/alpha'}]}
        self.repository.save_run(self.run_id,'post_interview_review','synthetic',report,owner_id='alice')
        item={'id':str(uuid4()),'run_id':self.run_id,'resume_text':'synthetic','transcript':'synthetic',
              'claims':texts,'code':code,'interview_backed':0,'interview_total':4,'code_found':99,'code_total':4,
              'demo':True,'expires_at':now+timedelta(days=30)}
        try:
            saved=self.repository.save_claim_check(item,'Synthetic scoped '+str(uuid4()),'alice')
            self.assertEqual(saved['code'],{'found':1,'total':2})
            reopened=self.reopened()
            self.assertEqual(reopened.get_claim_check(saved['id'],'alice',now)['code'],{'found':1,'total':2})
            self.assertEqual(reopened.get_run(self.run_id,'alice')['result']['projects'],report['projects'])
        finally:
            self.repository.delete_claim_check(item['id'],'alice')

    def test_report_feedback_survives_reopen_and_replaces_previous_response(self):
        kind = 'post_interview_review'
        feedback = {'usefulness': 4, 'evidence_clarity': 5, 'would_use_again': True,
                    'respondent_role': 'developer', 'comment': 'Useful sources.', 'updated_at': '2026-01-01T00:00:00Z'}
        self.repository.save_run(self.run_id, kind, 'private', {'demo': False, 'corrections': []}, owner_id='alice')
        self.assertIsNone(self.repository.save_review_feedback(self.run_id, kind, feedback, owner_id='bob'))
        self.repository.save_review_feedback(self.run_id, kind, feedback, owner_id='alice')
        reopened = self.reopened()
        self.assertEqual(reopened.get_run(self.run_id, 'alice')['result']['feedback'], feedback)
        reopened.save_review_feedback(self.run_id, kind, {**feedback, 'usefulness': 2}, owner_id='alice')
        responses = [r for r in reopened.list_review_feedback(kind, 'alice') if r['run_id'] == self.run_id]
        self.assertEqual(len(responses), 1)
        self.assertEqual(responses[0]['feedback']['usefulness'], 2)
        self.assertEqual(reopened.list_review_feedback(kind, 'bob'), [])
        self.assertEqual(reopened.get_run(self.run_id, 'alice')['result']['corrections'], [])

    def test_google_grant_reopen_and_generation_guard(self):
        self.google_user_id = "google-test-" + str(uuid4())
        self.repository.create_user(self.google_user_id, self.google_user_id, "test-hash")
        self.repository.save_google_connection(self.google_user_id, "encrypted-fixture", "generation-a", ["readonly-fixture"])
        reopened = self.reopened()
        self.assertIsNone(reopened.get_google_connection("another-owner"))
        self.assertEqual(reopened.get_google_connection(self.google_user_id)["encrypted_tokens"], "encrypted-fixture")
        self.assertFalse(reopened.refresh_google_connection(self.google_user_id, "stale-generation", "must-not-save"))
        self.assertTrue(reopened.refresh_google_connection(self.google_user_id, "generation-a", "updated-encrypted-fixture"))
        reopened.save_google_connection(self.google_user_id, "new-authorization", "generation-b", ["readonly-fixture"])
        reopened.delete_google_connection(self.google_user_id, "generation-a")
        self.assertEqual(reopened.get_google_connection(self.google_user_id)["encrypted_tokens"], "new-authorization")
        reopened.delete_google_connection(self.google_user_id, "generation-b")
        self.assertIsNone(reopened.get_google_connection(self.google_user_id))

    def test_import_leases_survive_reopen_and_completion_creates_one_notebook(self):
        self.job_id = str(uuid4())
        record_name = "conferenceRecords/test-" + str(uuid4())
        created = self.repository.create_meet_import(self.job_id, None, "demo", record_name, 1)
        duplicate = self.repository.create_meet_import(str(uuid4()), None, "demo", record_name, 1)
        self.assertEqual(created["id"], duplicate["id"])
        self.assertIsNone(self.repository.get_meet_import(self.job_id, "another-owner"))
        lease = self.repository.claim_meet_import(1)
        self.assertEqual(lease["id"], self.job_id)
        reopened = self.reopened()
        self.assertIsNone(reopened.claim_meet_import(2))
        new_lease = reopened.claim_meet_import(242)
        self.assertNotEqual(lease["lease_token"], new_lease["lease_token"])
        self.assertFalse(reopened.finish_meet_import(self.job_id, lease["lease_token"], "needs_speakers", now=243, message="stale"))
        self.assertTrue(reopened.finish_meet_import(self.job_id, new_lease["lease_token"], "needs_speakers", now=243,
            message="Ready", payload={"private":"original source"}, reads=5))
        document = {"title":"Synthetic imported notebook", "source_hash":"immutable-source", "notes":[]}
        self.notebook_id, reused = reopened.complete_meet_import(self.job_id, None, document)
        again, reused_again = reopened.complete_meet_import(self.job_id, None, {**document, "title":"Must not overwrite"})
        self.assertFalse(reused)
        self.assertTrue(reused_again)
        self.assertEqual(again, self.notebook_id)
        self.assertEqual(reopened.get_notebook(again)["document"], document)
        job = reopened.get_meet_import(self.job_id, None)
        self.assertEqual(job["status"], "complete")
        self.assertEqual(job["google_requests"], 5)
        self.assertEqual(job["payload"], {})
        self.assertEqual(len(reopened.notebook_history(again)), 1)

    def test_notebook_history_survives_reopen_and_rejects_stale_writes(self):
        self.notebook_id = str(uuid4())
        original = {"title": "Private notebook", "source_hash": "unchanged-source", "notes": [{"body": "Original note"}]}
        self.repository.create_notebook(self.notebook_id, original)
        self.assertIsNone(self.repository.get_notebook(self.notebook_id, owner_id="another-owner"))
        self.assertEqual(self.repository.notebook_history(self.notebook_id, owner_id="another-owner"), [])
        updated = {**original, "title": "Edited title"}
        self.repository.update_notebook(self.notebook_id, updated, 0, [{"field":"title","before":"Private notebook","after":"Edited title"}])
        reopened = self.reopened()
        record = reopened.get_notebook(self.notebook_id)
        self.assertEqual(record["revision"], 1)
        self.assertEqual(record["document"]["source_hash"], "unchanged-source")
        self.assertEqual([row["revision"] for row in reopened.notebook_history(self.notebook_id)], [1, 0])
        self.assertTrue(any(row["id"] == self.notebook_id for row in reopened.list_notebooks()))
        with self.assertRaises(SessionConflict):
            reopened.update_notebook(self.notebook_id, original, 0, [])
        self.assertEqual(reopened.get_notebook(self.notebook_id)["document"]["title"], "Edited title")

    def test_ownership_filters_runs(self):
        self.repository.save_run(self.run_id, "research", "private", {"status": "partial"}, owner_id="alice")
        self.assertIsNone(self.repository.get_run(self.run_id, owner_id="bob"))
        self.assertIsNotNone(self.repository.get_run(self.run_id, owner_id="alice"))

    def test_claim_checks_group_by_candidate_expire_and_delete(self):
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        name = "Candidate " + str(uuid4())
        def check(run, days):
            return {"id": str(uuid4()), "run_id": run, "resume_text": "Built X", "transcript": "Candidate: hi",
                    "claims": ["Built X"], "code": None, "interview_backed": 1, "interview_total": 1,
                    "code_found": None, "code_total": None, "demo": False, "expires_at": now + timedelta(days=days)}
        self.repository.save_run(self.run_id, "post_interview_review", "t", {
            "status": "complete", "final": {"findings": [{"criterion_id": "claim_1", "status": "demonstrated"}]}}, owner_id="alice")
        kept = self.repository.save_claim_check(check(self.run_id, 30), name, "alice")
        old_run = "storage-test-" + str(uuid4())
        self.repository.save_run(old_run, "post_interview_review", "t", {}, owner_id="alice")
        old = self.repository.save_claim_check(check(old_run, -1), name, "alice")
        listed = self.repository.list_claim_checks("alice", now)
        self.assertEqual([c["id"] for c in listed if c["candidate"] == name], [kept["id"]])  # Expired one purged.
        self.assertIsNone(self.repository.get_run(old_run, owner_id="alice"))  # Its report went too.
        self.assertIsNone(self.repository.get_claim_check(old["id"], "alice", now))
        self.assertIsNone(self.repository.get_claim_check(kept["id"], "bob", now))
        self.assertEqual(self.repository.get_claim_check(kept["id"], "alice", now)["interview"], {"backed": 1, "total": 1})
        self.assertIsNone(self.repository.delete_claim_check(kept["id"], "bob"))
        self.assertEqual(self.repository.delete_claim_check(kept["id"], "alice"), self.run_id)
        self.assertEqual([c for c in self.repository.list_claim_checks("alice", now) if c["candidate"] == name], [])

    def test_legacy_check_scores_are_recomputed_from_report_without_a_migration(self):
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        name = 'Legacy candidate ' + str(uuid4())
        report = {'status': 'complete', 'final': {'findings': [
            {'criterion_id': f'claim_{i}', 'status': status} for i, status in enumerate(
                ['demonstrated', 'demonstrated', 'needs_verification', 'not_assessed'], 1)]}}
        self.repository.save_run(self.run_id, 'post_interview_review', 'transcript', report, owner_id='alice')
        check = {'id': str(uuid4()), 'run_id': self.run_id, 'resume_text': 'resume', 'transcript': 'transcript',
                 'claims': ['Built A', 'Built B', 'Built C', 'Built D'], 'code': None,
                 'interview_backed': 2, 'interview_total': 4, 'code_found': None, 'code_total': None,
                 'demo': True, 'expires_at': now + timedelta(days=30)}
        try:
            saved = self.repository.save_claim_check(check, name, 'alice')
            self.assertEqual(saved['interview'], {'backed': 2, 'total': 3})
            reopened = self.reopened()
            item = next(c for c in reopened.list_claim_checks('alice', now) if c['id'] == saved['id'])
            self.assertEqual(item['interview'], {'backed': 2, 'total': 3})
            self.assertEqual(item['assessment'], {'assessed': 3, 'total': 4})
            record = reopened.get_claim_check(saved['id'], 'alice', now)
            self.assertEqual(record['interview'], item['interview'])
            self.assertEqual(record['assessment'], item['assessment'])
            self.assertIsNone(reopened.get_claim_check(saved['id'], 'bob', now))
        finally:
            self.repository.delete_claim_check(check['id'], 'alice')

    def test_corrections_append_and_delete_are_owner_and_kind_scoped(self):
        kind = "post_interview_review"
        self.repository.save_run(self.run_id, kind, "private", {"status": "complete"}, owner_id="alice")
        first, second = {"criterion_id": "c1", "human_status": "not_assessed"}, {"criterion_id": "c1", "human_status": "demonstrated"}
        self.assertIsNone(self.repository.add_correction(self.run_id, kind, first, owner_id="bob"))
        self.assertIsNone(self.repository.add_correction(self.run_id, "research", first, owner_id="alice"))
        self.repository.add_correction(self.run_id, kind, first, owner_id="alice")
        result = self.repository.add_correction(self.run_id, kind, second, owner_id="alice")
        self.assertEqual(result["corrections"], [first, second])
        self.assertEqual(self.reopened().get_run(self.run_id, owner_id="alice")["result"]["corrections"], [first, second])
        self.assertFalse(self.repository.delete_run(self.run_id, kind, owner_id="bob"))
        self.assertTrue(self.repository.delete_run(self.run_id, kind, owner_id="alice"))
        self.assertIsNone(self.repository.get_run(self.run_id, owner_id="alice"))

    def setUp(self):
        self.repository = self.make_repository()
        self.run_id = "storage-test-" + str(uuid4())

    def test_run_roundtrip_and_missing_records(self):
        result = {"status": "partial", "events": [{"tool": "search_evidence"}], "run_id": self.run_id}
        self.repository.save_run(self.run_id, "research", "Unicode \u0939\u093f\u0902\u0926\u0940 and SQL ' quotes", result)
        stored = self.reopened().get_run(self.run_id)
        self.assertEqual(stored["result"], result)
        self.assertEqual(stored["kind"], "research")
        self.assertIsNone(self.repository.get_run("missing-" + str(uuid4())))


class MemoryTests(StorageContract, unittest.TestCase):
    def make_repository(self):
        return MemoryRepository()

    def reopened(self):
        return self.repository  # Memory mode is intentionally not restart durable.


@unittest.skipUnless(os.environ.get("RUN_POSTGRES_TESTS") == "1", "Opt in with RUN_POSTGRES_TESTS=1")
class PostgresTests(StorageContract, unittest.TestCase):
    def test_accounts_and_revocable_tokens_persist_in_postgres(self):
        user_id = "auth-test-" + str(uuid4())
        username = "auth-test-" + str(uuid4())
        token = "test-token-" + str(uuid4())
        try:
            self.assertTrue(self.repository.create_user(user_id, username, "test-hash"))
            self.assertFalse(self.repository.create_user("other", username, "other-hash"))
            self.repository.save_auth(token, user_id, 200)
            another = self.reopened()
            self.assertEqual(another.auth_user(token, 100)["id"], user_id)
            self.assertIsNone(another.auth_user(token, 200))
            another.revoke_auth(token)
            self.assertIsNone(self.repository.auth_user(token, 100))
        finally:
            self.repository._execute(lambda conn: conn.execute("DELETE FROM app_users WHERE id=%s", (user_id,)))

    def make_repository(self):
        from dotenv import dotenv_values
        self.dsn = os.environ.get("DEBATEBOT_TEST_DATABASE_URL") or dotenv_values(
            Path(__file__).resolve().parent.parent / ".env").get("DATABASE_URL")
        if not self.dsn:
            self.skipTest("No test PostgreSQL DSN configured")
        repository = PostgresRepository(self.dsn)
        repository.migrate()
        repository.migrate()  # Applying the same migration twice must be safe.
        return repository

    def reopened(self):
        return PostgresRepository(self.dsn)

    def tearDown(self):
        # Remove only records whose unique IDs this test created, never user data.
        self.repository._execute(lambda conn: conn.execute("DELETE FROM analysis_runs WHERE id=%s", (self.run_id,)))
        if hasattr(self, "notebook_id"):
            self.repository._execute(lambda conn: conn.execute("DELETE FROM interview_notebooks WHERE id=%s", (self.notebook_id,)))
        if hasattr(self, "job_id"):
            self.repository._execute(lambda conn: conn.execute("DELETE FROM meet_import_jobs WHERE id=%s", (self.job_id,)))
        if hasattr(self, "google_user_id"):
            self.repository._execute(lambda conn: conn.execute("DELETE FROM app_users WHERE id=%s", (self.google_user_id,)))
