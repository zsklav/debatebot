"""Shared memory/PostgreSQL persistence contract; SQL integration is opt-in."""

import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from contextlib import nullcontext
from uuid import uuid4

from app.debate.engine import Debate
from app.storage import MemoryRepository, PostgresRepository, SessionConflict
from test_baseline import completion


class StorageContract:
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

    def test_ownership_filters_reads_updates_and_runs(self):
        self.repository.create_session(self.sid, self.debate, owner_id="alice")
        self.assertIsNone(self.repository.load_session(self.sid, self.client, owner_id="bob"))
        self.assertIsNotNone(self.repository.load_session(self.sid, self.client, owner_id="alice"))
        with self.assertRaises(SessionConflict):
            self.repository.update_session(self.sid, self.debate, 0, owner_id="bob")
        self.repository.save_run(self.run_id, "research", "private", {"status": "partial"}, owner_id="alice")
        self.assertIsNone(self.repository.get_run(self.run_id, owner_id="bob"))
        self.assertIsNotNone(self.repository.get_run(self.run_id, owner_id="alice"))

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
        self.client = Mock()
        self.client.chat.completions.create.return_value = completion("Why?")
        self.sid = "storage-test-" + str(uuid4())
        self.run_id = "storage-test-" + str(uuid4())
        self.debate = Debate(self.client, "socratic", model="stored-model")

    def test_round_trip_preserves_prompt_model_messages_and_tokens(self):
        self.repository.create_session(self.sid, self.debate)
        debate, revision = self.repository.load_session(self.sid, self.client)
        debate.respond("A claim")
        self.repository.update_session(self.sid, debate, revision)
        loaded, revision = self.reopened().load_session(self.sid, self.client)
        self.assertEqual(loaded.model, "stored-model")
        self.assertEqual(loaded.messages[0], self.debate.messages[0])
        self.assertEqual(loaded.turn_count(), 1)
        self.assertEqual(loaded.total_tokens, 12)
        self.assertEqual(revision, 1)

    def test_stale_writer_cannot_overwrite_completed_turn(self):
        self.repository.create_session(self.sid, self.debate)
        first, revision = self.repository.load_session(self.sid, self.client)
        second, stale = self.repository.load_session(self.sid, self.client)
        first.respond("First update")
        self.repository.update_session(self.sid, first, revision)
        second.respond("Stale update")
        with self.assertRaises(SessionConflict):
            self.repository.update_session(self.sid, second, stale)
        loaded, _ = self.repository.load_session(self.sid, self.client)
        self.assertIn("First update", loaded.transcript())
        self.assertNotIn("Stale update", loaded.transcript())

    def test_mutating_loaded_session_does_not_change_saved_snapshot(self):
        self.repository.create_session(self.sid, self.debate)
        loaded, _ = self.repository.load_session(self.sid, self.client)
        loaded.messages.append({"role": "user", "content": "Not committed"})
        saved, _ = self.repository.load_session(self.sid, self.client)
        self.assertEqual(saved.turn_count(), 0)
        self.assertNotIn("Not committed", saved.transcript())

    def test_failed_generation_leaves_saved_session_unchanged(self):
        self.repository.create_session(self.sid, self.debate)
        loaded, _ = self.repository.load_session(self.sid, self.client)
        self.client.chat.completions.create.side_effect = TimeoutError("fake timeout")
        with self.assertRaises(TimeoutError):
            loaded.respond("A claim")
        self.assertEqual(self.repository.load_session(self.sid, self.client)[0].turn_count(), 0)

    def test_run_roundtrip_and_missing_records(self):
        result = {"status": "partial", "events": [{"tool": "search_evidence"}], "run_id": self.run_id}
        self.repository.save_run(self.run_id, "research", "Unicode \u0939\u093f\u0902\u0926\u0940 and SQL ' quotes", result)
        stored = self.reopened().get_run(self.run_id)
        self.assertEqual(stored["result"], result)
        self.assertEqual(stored["kind"], "research")
        self.assertIsNone(self.repository.get_run("missing-" + str(uuid4())))
        self.assertIsNone(self.repository.load_session("missing-" + str(uuid4()), self.client))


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

    def test_new_api_instance_reopens_saved_debate(self):
        from fastapi.testclient import TestClient
        from app.api.application import create_app

        with patch.dict(os.environ, {"DATABASE_URL": self.dsn, "DEBATEBOT_AUTH_REQUIRED": "0"}, clear=True):
            app = create_app(client=self.client, load_environment=False, start_workers=False)
            with TestClient(app) as api:
                created = api.post("/api/debate", json={"persona_key": "socratic"})
                self.sid = created.json()["session_id"]
                self.assertEqual(api.post(f"/api/debate/{self.sid}/turn", json={"message": "Saved claim"}).status_code, 200)
            # New application and repository instance; no session cache is shared.
            restarted = create_app(client=self.client, load_environment=False, start_workers=False)
            self.assertIsNot(app.state.repository, restarted.state.repository)
            with TestClient(restarted) as api:
                restored = api.get(f"/api/debate/{self.sid}")
                self.assertEqual(restored.json()["turn_count"], 1)
                self.assertIn("Saved claim", restored.json()["transcript"])
                self.assertEqual(restored.json()["messages"][0]["role"], "user")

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
        self.repository._execute(lambda conn: conn.execute("DELETE FROM debate_sessions WHERE id=%s", (self.sid,)))
        self.repository._execute(lambda conn: conn.execute("DELETE FROM analysis_runs WHERE id=%s", (self.run_id,)))
        if hasattr(self, "notebook_id"):
            self.repository._execute(lambda conn: conn.execute("DELETE FROM interview_notebooks WHERE id=%s", (self.notebook_id,)))
        if hasattr(self, "job_id"):
            self.repository._execute(lambda conn: conn.execute("DELETE FROM meet_import_jobs WHERE id=%s", (self.job_id,)))
        if hasattr(self, "google_user_id"):
            self.repository._execute(lambda conn: conn.execute("DELETE FROM app_users WHERE id=%s", (self.google_user_id,)))
