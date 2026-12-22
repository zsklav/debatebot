"""Job recovery, selective retries, cache isolation and bounded retrieval; no external models."""

from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.storage import MemoryRepository, PostgresRepository
from app.review import demo
from app.review.checkpoints import CheckpointError
from app.review.council import evaluate
from app.review.evidence import prepare, retrieve
from app.review.job_storage import QueueFull, new_job
from app.review.jobs import public_job, version
from app.review.routes import build_router
from app.review.quality import summarize
from tests.test_post_review import Encoder


class ReviewJobContract:
    def make(self, fingerprint="same-input", owner="alice", now=100):
        row = new_job(str(uuid4()), owner, fingerprint, "version-a", {"transcript":"private synthetic"}, {}, False, now, 1000)
        return self.repository.create_review_job(row, now)

    def test_duplicate_admission_and_owner_isolation(self):
        first, reused = self.make()
        again, reused_again = self.make()
        other, _ = self.make(owner="bob")
        self.assertFalse(reused)
        self.assertTrue(reused_again)
        self.assertEqual(first["id"], again["id"])
        self.assertNotEqual(first["id"], other["id"])
        self.assertIsNone(self.repository.get_review_job(first["id"], "bob"))

    def test_owner_capacity_does_not_block_a_duplicate(self):
        for i in range(3):
            self.make(str(i))
        self.assertTrue(self.make("0")[1])
        with self.assertRaises(QueueFull):
            self.make("fourth")

    def test_concurrent_duplicate_submissions_have_one_job_and_one_lease(self):
        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(lambda _: self.make(), range(8)))
        self.assertEqual(len({row['id'] for row, _ in results}), 1)
        with ThreadPoolExecutor(max_workers=4) as executor:
            leases = list(executor.map(lambda _: self.repository.claim_review_job(100), range(4)))
        self.assertEqual(sum(row is not None for row in leases), 1)

    def test_expired_lease_recovery_fences_old_worker_and_finalizes_atomically(self):
        row, _ = self.make()
        first = self.repository.claim_review_job(100)
        self.assertIsNone(self.repository.claim_review_job(101))
        second = self.reopened().claim_review_job(221)
        self.assertEqual(second["id"], row["id"])
        self.assertNotEqual(first["lease_token"], second["lease_token"])
        self.assertFalse(self.repository.finish_review_job(row["id"], first["lease_token"], 222, {"status":"complete"}))
        self.assertTrue(self.repository.finish_review_job(row["id"], second["lease_token"], 222, {"status":"complete"}))
        self.assertEqual(self.reopened().get_run(row["id"], "alice")["result"]["status"], "complete")
        cached, reused = self.make(now=223)
        self.assertTrue(reused)
        self.assertTrue(public_job(cached, reused=reused)["cache_hit"])
        expired, reused = self.make(now=823)
        self.assertFalse(reused)
        self.assertNotEqual(expired['id'],row['id'])
        self.repository.delete_review_jobs_for_run(row["id"], "bob")
        self.assertIsNotNone(self.repository.get_review_job(row["id"], "alice"))
        self.repository.delete_review_jobs_for_run(row["id"], "alice")
        self.assertIsNone(self.repository.get_review_job(row["id"], "alice"))

    def test_interrupted_dispatch_requires_explicit_retry_and_keeps_successful_outputs(self):
        row, _ = self.make()
        lease = self.repository.claim_review_job(100)
        checkpoint = {"pending":{"reviewer_2":"possible-charge"}, "outputs":{"reviewer_1":{"output":"validated"}}}
        self.assertTrue(self.repository.update_review_job(row["id"], lease["lease_token"], 101, checkpoint=checkpoint))
        self.assertIsNone(self.reopened().claim_review_job(222))
        failed = self.repository.get_review_job(row["id"], "alice")
        self.assertEqual(failed["status"], "failed")
        self.assertTrue(public_job(failed)["can_retry"])
        self.repository.action_review_job(row["id"], "alice", "retry", 223)
        resumed = self.repository.claim_review_job(224)
        self.assertEqual(resumed["checkpoint"]["outputs"], checkpoint["outputs"])
        self.assertFalse(resumed["checkpoint"]["pending"])
        self.assertEqual(resumed["checkpoint"]["uncertain_dispatches"], ["reviewer_2"])

    def test_cancel_fences_late_writes_and_retention_erases_input(self):
        row, _ = self.make()
        lease = self.repository.claim_review_job(100)
        self.repository.action_review_job(row["id"], "alice", "cancel", 101)
        self.assertFalse(self.repository.update_review_job(row["id"], lease["lease_token"], 102, events=[]))
        self.repository.purge_review_jobs(1101)
        self.assertIsNone(self.repository.get_review_job(row["id"], "alice"))

    def test_retry_preserves_human_review_and_is_bounded(self):
        row, _ = self.make()
        for attempt in range(3):
            lease = self.repository.claim_review_job(100 + attempt * 3)
            self.assertTrue(self.repository.finish_review_job(row["id"], lease["lease_token"], 101 + attempt * 3,
                {"status":"partial", **({"corrections":[{"human":"keep"}]} if attempt == 0 else {})}))
            if attempt < 2:
                self.repository.action_review_job(row["id"], "alice", "retry", 102 + attempt * 3)
        final = self.repository.get_review_job(row["id"], "alice")
        self.assertFalse(public_job(final)["can_retry"])
        self.assertEqual(self.repository.get_run(row["id"], "alice")["result"]["corrections"], [{"human":"keep"}])
        self.assertEqual(final["attempts"], 3)

    def test_job_api_reopens_on_a_fresh_router_and_history_save_is_idempotent(self):
        def client(repository):
            router = build_router(repository, lambda: 'alice')
            app = FastAPI(); app.include_router(router)
            return TestClient(app), router.review_jobs
        original, _ = client(self.repository)
        submitted = original.post('/api/reviews/claims/jobs/demo', json={'candidate_name':'Synthetic restart test'})
        self.assertEqual(submitted.status_code, 202)
        job = submitted.json()
        original.close()
        reopened, worker = client(self.reopened())
        with reopened, patch('app.review.routes.evaluate', side_effect=lambda *a,**k: evaluate(*a, encoder=Encoder(), **k)):
            self.assertTrue(worker.tick())
            self.assertEqual(reopened.get('/api/reviews/claims/jobs/'+job['id']).json()['status'], 'complete')
            body={'run_id':job['id'],'candidate_name':'Synthetic restart test'}
            first=reopened.post('/api/reviews/claims/save', json=body)
            second=reopened.post('/api/reviews/claims/save', json=body)
            self.assertEqual(first.status_code, 200)
            self.assertEqual(first.json()['id'], second.json()['id'])
            self.assertEqual(len(reopened.get('/api/reviews/claims/history').json()['checks']), 1)


class MemoryReviewJobTests(ReviewJobContract, unittest.TestCase):
    def setUp(self):
        self.repository = MemoryRepository()

    def reopened(self):
        return self.repository


@unittest.skipUnless(os.environ.get("RUN_POSTGRES_TESTS") == "1", "Opt in to isolated PostgreSQL job contracts")
class PostgresReviewJobTests(ReviewJobContract, unittest.TestCase):
    def setUp(self):
        from dotenv import dotenv_values
        dsn = os.environ.get("DEBATEBOT_TEST_DATABASE_URL") or dotenv_values(Path(__file__).resolve().parents[1] / '.env').get('DATABASE_URL')
        if not dsn:
            self.skipTest("No test PostgreSQL DSN")
        self.schema = "review_jobs_test_" + uuid4().hex
        base = PostgresRepository(dsn)
        base._execute(lambda c: c.execute('CREATE SCHEMA ' + self.schema))
        self.addCleanup(lambda: base._execute(lambda c: c.execute('DROP SCHEMA ' + self.schema + ' CASCADE')))
        schema = self.schema
        class Isolated(PostgresRepository):
            def _execute(self, operation):
                def scoped(c):
                    c.execute("SELECT set_config('search_path',%s,true)", (schema,))
                    return operation(c)
                return super()._execute(scoped)
        self.repository = Isolated(dsn)
        self.repository.migrate()
        self.reopen_factory = lambda: Isolated(dsn)

    def reopened(self):
        return self.reopen_factory()


class CheckpointTests(unittest.TestCase):
    def test_retry_calls_only_failed_reviewer_and_not_retrieval(self):
        payload = demo.payload()
        checkpoint = {}
        def save(value):
            checkpoint.clear(); checkpoint.update(deepcopy(value))
        first = [demo.ScriptedAdapter(r) for r in ('a','b','judge')]
        first[1].invoke = lambda messages: (_ for _ in ()).throw(RuntimeError("synthetic timeout"))
        partial = evaluate(payload, first, encoder=Encoder(), seed=1, on_checkpoint=save)
        self.assertEqual(partial['status'], 'partial')
        second = [demo.ScriptedAdapter(r) for r in ('a','b','judge')]
        with patch.object(second[0], 'invoke', side_effect=AssertionError('successful reviewer repeated')), \
             patch('app.review.council.retrieve', side_effect=AssertionError('retrieval repeated')):
            complete = evaluate(payload, second, checkpoint=checkpoint, on_checkpoint=save)
        self.assertEqual(complete['status'], 'complete')
        self.assertEqual(complete['audit']['reused_steps'], ['reviewer_1'])

    def test_checkpoint_failure_stops_before_any_model_dispatch(self):
        adapters = [demo.ScriptedAdapter(r) for r in ('a','b','judge')]
        def fail(value):
            raise RuntimeError('storage offline')
        with patch.object(adapters[0], 'invoke') as called, self.assertRaises(CheckpointError):
            evaluate(demo.payload(), adapters, encoder=Encoder(), on_checkpoint=fail)
        called.assert_not_called()

    def test_pipeline_and_model_changes_invalidate_signature(self):
        self.assertNotEqual(version(['model-a']), version(['model-b']))
        with patch('app.review.jobs.RETRIEVAL_VERSION', 'changed'):
            changed = version(['model-a'])
        self.assertNotEqual(version(['model-a']), changed)

    def test_unknown_previous_dispatch_is_not_reported_as_zero_cost(self):
        report=evaluate(demo.payload(),[demo.ScriptedAdapter(r) for r in ('a','b','judge')],encoder=Encoder(),
                        checkpoint={'uncertain_dispatches':['reviewer_1']})
        self.assertEqual(report['audit']['unconfirmed_dispatches'],1)
        self.assertFalse(report['audit']['usage']['cost_complete'])
        self.assertFalse(report['audit']['usage']['tokens_complete'])

    def test_dashboard_keeps_failed_job_usage_and_unknown_dispatches(self):
        metric={'provider':'synthetic','model':'synthetic-model','role':'reviewer_1','requests':1,
                'seconds':.2,'api_succeeded':True,'total_tokens':123,'cost_usd':.01}
        summary=summarize([{'status':'failed','demo':False,'cache_hits':0,'run_id':None,
            'checkpoint':{'metrics':[metric],'uncertain_dispatches':['reviewer_2']}}],[])
        self.assertEqual(summary['usage']['reported_cost_usd'],.01)
        self.assertEqual(summary['usage']['reported_total_tokens'],123)
        self.assertFalse(summary['usage']['cost_complete'])
        self.assertEqual(summary['unresolved_dispatches'],1)
        self.assertEqual(summary['failed_or_partial'],1)


class JobRouteTests(unittest.TestCase):
    def setUp(self):
        self.repository = MemoryRepository()
        def owner(request: Request):
            return request.headers.get('x-test-owner', 'alice')
        self.router = build_router(self.repository, owner)
        app = FastAPI(); app.include_router(self.router)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_background_sample_reopens_after_disconnect_and_cache_is_account_scoped(self):
        submitted = self.client.post('/api/reviews/claims/jobs/demo', json={'candidate_name':'Synthetic candidate'})
        self.assertEqual(submitted.status_code, 202)
        job = submitted.json(); self.assertEqual(job['status'], 'queued')
        self.assertNotIn('payload', job); self.assertNotIn('checkpoint', job)
        self.assertEqual(self.client.get('/api/reviews/claims/jobs/'+job['id'], headers={'x-test-owner':'bob'}).status_code, 404)
        self.assertEqual(self.client.get('/api/reviews/claims/jobs/'+job['id']+'/events', headers={'x-test-owner':'bob'}).status_code, 404)
        with patch('app.review.routes.evaluate', side_effect=lambda *a,**k: evaluate(*a, encoder=Encoder(), **k)):
            self.assertTrue(self.router.review_jobs.tick())
        reopened = self.client.get('/api/reviews/claims/jobs/'+job['id']).json()
        self.assertEqual(reopened['status'], 'complete')
        self.assertEqual(len(reopened['events']), 10)
        events = self.client.get('/api/reviews/claims/jobs/'+job['id']+'/events')
        self.assertIn('event: progress', events.text)
        report = self.client.get('/api/reviews/'+reopened['run_id']).json()
        self.assertEqual(report['audit']['model_requests'], 0)
        cached = self.client.post('/api/reviews/claims/jobs/demo', json={'candidate_name':'Synthetic candidate'}).json()
        self.assertEqual(cached['id'], job['id']); self.assertTrue(cached['cache_hit'])
        other = self.client.post('/api/reviews/claims/jobs/demo', json={'candidate_name':'Synthetic candidate'}, headers={'x-test-owner':'bob'}).json()
        self.assertNotEqual(other['id'], job['id'])
        quality = self.client.get('/api/reviews/claims/quality').json()
        self.assertEqual(quality['live']['jobs'], 0)
        self.assertEqual(quality['sample']['jobs'], 1)
        self.assertEqual(quality['sample']['cache_hits'], 1)
        self.assertEqual(self.client.delete('/api/reviews/'+job['id']).status_code, 200)
        self.assertEqual(self.client.get('/api/reviews/claims/jobs/'+job['id']).status_code, 404)

    def test_invalid_input_and_consent_are_rejected_before_queueing(self):
        body = {'transcript':demo.CLAIM_TRANSCRIPT,'resume':demo.CLAIM_RESUME,'claims':['Built an API for a small team.']}
        self.assertEqual(self.client.post('/api/reviews/claims/jobs', json=body).status_code, 400)
        self.assertEqual(self.repository.review_jobs, {})

    def test_saving_reopened_job_does_not_duplicate_history(self):
        job = self.client.post('/api/reviews/claims/jobs/demo', json={}).json()
        with patch('app.review.routes.evaluate', side_effect=lambda *a,**k: evaluate(*a, encoder=Encoder(), **k)):
            self.router.review_jobs.tick()
        body={'run_id':job['id'],'candidate_name':'Synthetic candidate'}
        first = self.client.post('/api/reviews/claims/save', json=body)
        again = self.client.post('/api/reviews/claims/save', json=body)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()['id'], again.json()['id'])
        self.assertEqual(len(self.repository.claim_checks), 1)

    def test_explicit_retry_runs_only_the_failed_role(self):
        original = demo.ClaimScriptAdapter
        calls = {'a':0,'b':0,'judge':0,'followup':0}
        class Counting(original):
            def invoke(self, messages):
                calls[self.role] += 1
                if self.role == 'b' and calls['b'] == 1:
                    raise RuntimeError('synthetic timeout')
                return super().invoke(messages)
        job=self.client.post('/api/reviews/claims/jobs/demo',json={}).json()
        with patch('app.review.routes.demo.ClaimScriptAdapter',Counting), \
             patch('app.review.routes.evaluate',side_effect=lambda *a,**k:evaluate(*a,encoder=Encoder(),**k)):
            self.router.review_jobs.tick()
            partial=self.client.get('/api/reviews/claims/jobs/'+job['id']).json()
            self.assertEqual(partial['status'],'partial')
            self.assertTrue(partial['can_retry'])
            self.assertEqual(self.client.post('/api/reviews/claims/jobs/'+job['id']+'/retry',json={}).status_code,202)
            self.router.review_jobs.tick()
        self.assertEqual(calls,{'a':1,'b':2,'judge':1,'followup':1})
        final=self.client.get('/api/reviews/'+job['id']).json()
        self.assertEqual(final['status'],'complete')
        self.assertEqual(final['audit']['reused_steps'],['reviewer_1'])


class AdaptiveRetrievalTests(unittest.TestCase):
    def test_expansion_is_bounded_and_candidate_only(self):
        payload = demo.payload().model_copy(update={'transcript': '\n'.join(
            'Interviewer: Tell me about the project.\nCandidate: I worked on ' + word + ' for the team.'
            for word in ['deployment','logging','monitoring','databases','testing','queues','metrics','tracing'])})
        trace={}
        sources=prepare(payload)
        selected=retrieve(payload,sources,Encoder(),trace)
        self.assertTrue(any(r['expansion']['attempted'] for r in trace['criteria']))
        self.assertLessEqual(len(selected), 13)
        candidates={s.id for s in sources if s.speaker=='Candidate'}
        for row in trace['criteria']:
            self.assertLessEqual(len(row['kept']), 6)
            self.assertTrue(set(row['kept']) <= candidates)
            self.assertLessEqual(len(row['expansion']['candidates']), 3)
        baseline={}
        retrieve(payload,sources,Encoder(),baseline,adaptive=False)
        self.assertFalse(any(r['expansion']['attempted'] for r in baseline['criteria']))
