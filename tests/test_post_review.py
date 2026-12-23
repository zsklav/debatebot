"""Post-interview contracts: real graph/Qdrant, scripted models, no provider calls."""

from copy import deepcopy
import json
import os
import unittest
from unittest.mock import Mock, patch

import httpx
from fastapi import FastAPI, Request, HTTPException
from fastapi.testclient import TestClient

from app.review import demo
from app.review.council import evaluate
from app.review.evidence import prepare, retrieve
from app.review.models import ReviewInput
from app.review.providers import ModelAdapter, ModelRoute, ReviewConfigurationError, ReviewProviderError, configuration
from app.review.routes import build_router
from app.storage import MemoryRepository


class Encoder:
    dimension = 3
    def query(self, text):
        return [1.0 + text.lower().count('cache'), 1.0 + text.lower().count('transaction'), 1.0]
    def passages(self, texts):
        return [self.query(text) for text in texts]


class ReviewTests(unittest.TestCase):
    def test_source_roles_and_lines_survive_parsing(self):
        sources = prepare(demo.payload())
        candidate = [s for s in sources if s.speaker == 'Candidate']
        self.assertEqual(candidate[0].start_line, 2)
        self.assertEqual(candidate[1].start_line, 4)
        self.assertIn('60-second TTL', candidate[0].text)
        self.assertEqual(sources[-1].kind, 'resume')

    def test_unlabelled_empty_and_excluded_criteria_fail_before_review(self):
        for transcript in ['Some unlabelled interview text with no speakers.', 'Interviewer: Any answer?\nCandidate:   ']:
            data = {**demo.SAMPLE, 'transcript':transcript}
            with self.assertRaises(ValueError):
                prepare(ReviewInput.model_validate(data))
        data = deepcopy(demo.SAMPLE)
        data['criteria'][0]['label'] = 'Age'
        with self.assertRaises(ValueError):
            ReviewInput.model_validate(data)

    def test_qdrant_context_is_ephemeral_and_isolated_between_interviews(self):
        payload = demo.payload()
        first = retrieve(payload, prepare(payload), Encoder())
        other = ReviewInput.model_validate({**demo.SAMPLE, 'resume':'A different applicant: queue processing.', 'transcript':'Interviewer: What did you build?\nCandidate: A completely separate Python queue worker.'})
        second = retrieve(other, prepare(other), Encoder())
        self.assertTrue(any('Redis' in s.text for s in first))
        self.assertFalse(any('Redis' in s.text for s in second))

    def test_graph_has_evidence_and_anonymous_adjudication_with_zero_demo_calls(self):
        adapters = [demo.ScriptedAdapter(role) for role in ('a', 'b', 'judge')]
        result = evaluate(demo.payload(), adapters, encoder=Encoder(), seed=1, demo=True)
        self.assertEqual(result['status'], 'complete')
        self.assertEqual(result['audit']['model_requests'], 0)
        self.assertEqual(result['audit']['node_history'], ['ingest','retrieve','reviewers','validate_reviews','adjudicate','validate_final'])
        self.assertEqual(result['audit']['reviewer_order'], ['Reviewer 2','Reviewer 1'])
        self.assertEqual(result['final']['findings'][0]['resolution'], 'proposed_resolution')

    def test_invalid_reviewer_quote_stops_adjudication_but_preserves_other_review(self):
        adapters = [demo.ScriptedAdapter(role) for role in ('a','b','judge')]
        adapters[0].invoke = Mock(return_value=json.dumps({'findings':[
            {'criterion_id':'caching', 'status':'demonstrated', 'explanation':'This invented quote is not source evidence.', 'evidence':[{'source_id':'transcript-002','quote':'Invented'}]},
            {'criterion_id':'transactions','status':'not_assessed','explanation':'No evidence available.','evidence':[]}]}))
        adapters[2].invoke = Mock()
        result = evaluate(demo.payload(), adapters, encoder=Encoder())
        self.assertEqual(result['status'], 'partial')
        self.assertIsNone(result['final'])
        self.assertEqual(len(result['reviews']), 1)
        adapters[2].invoke.assert_not_called()

    def test_judge_is_not_given_provider_ids_and_cannot_invent_agreement(self):
        adapters = [demo.ScriptedAdapter(role) for role in ('a','b','judge')]
        original = adapters[2].invoke
        captured = []
        def judge(messages):
            captured.append(messages)
            data = json.loads(original(messages))
            data['findings'][0]['resolution'] = 'agreed'  # Reviewers differ on caching.
            return json.dumps(data)
        adapters[2].invoke = judge
        result = evaluate(demo.payload(), adapters, encoder=Encoder())
        # Code, not the judge, decides agreement: the claim is downgraded and audited.
        self.assertEqual(result['status'], 'complete')
        self.assertEqual(result['final']['findings'][0]['resolution'], 'proposed_resolution')
        self.assertEqual(result['audit']['resolution_adjusted'],
                         [{'criterion_id':'caching', 'from':'agreed', 'to':'proposed_resolution'}])
        context = json.loads(captured[0][-1]['content'])
        self.assertNotIn('models', context)
        self.assertNotIn('provider', json.dumps(context))


class ResolutionAndQuoteTests(unittest.TestCase):
    def reviews(self, first, second):
        return [{'findings':[{'criterion_id':'caching', 'status':status}]} for status in (first, second)]

    def output(self, status, resolution):
        from app.review.models import CouncilOutput
        return CouncilOutput.model_validate({'summary':'A summary of at least twenty characters.', 'findings':[{
            'criterion_id':'caching', 'status':status, 'resolution':resolution, 'evidence':[],
            'explanation':'No evidence is available in the supplied excerpts.'}]})

    def test_unanimous_status_becomes_agreed_even_if_judge_hedged(self):
        from app.review.models import settle_resolution
        result = self.output('not_assessed', 'unresolved')
        self.assertEqual(settle_resolution(result, self.reviews('not_assessed', 'not_assessed')),
                         [{'criterion_id':'caching', 'from':'unresolved', 'to':'agreed'}])
        self.assertEqual(result.findings[0].resolution, 'agreed')

    def test_disagreement_never_stays_agreed_and_judge_choice_is_kept(self):
        from app.review.models import settle_resolution
        result = self.output('needs_verification', 'agreed')
        settle_resolution(result, self.reviews('not_assessed', 'needs_verification'))
        self.assertEqual(result.findings[0].resolution, 'proposed_resolution')
        result = self.output('needs_verification', 'unresolved')
        self.assertEqual(settle_resolution(result, self.reviews('not_assessed', 'needs_verification')), [])
        self.assertEqual(result.findings[0].resolution, 'unresolved')

    def test_quote_failures_have_distinct_fixed_messages(self):
        from app.review.models import Criterion, ReviewerOutput, Source, validate_findings
        criteria = [Criterion(id='caching', label='Caching', description='Explain implemented caching.')]
        sources = {
            'resume-1': Source(id='resume-1', kind='resume', speaker='Candidate', start_line=1, end_line=1, text='Built Redis cache'),
            'q-1': Source(id='q-1', kind='transcript', speaker='Interviewer', start_line=1, end_line=1, text='Describe caching'),
            'a-1': Source(id='a-1', kind='transcript', speaker='Candidate', start_line=2, end_line=2, text='I set a TTL'),
        }
        def run(source_id, quote):
            output = ReviewerOutput.model_validate({'findings':[{'criterion_id':'caching', 'status':'demonstrated',
                'explanation':'A concrete example exists.', 'evidence':[{'source_id':source_id, 'quote':quote}]}]})
            validate_findings(output, criteria, sources)
        for source_id, quote, reason in [('missing', 'x', 'unknown source ID'), ('resume-1', 'Built Redis cache', 'cited the resume'),
                                         ('q-1', 'Describe caching', 'non-Candidate'), ('a-1', 'I set a ttl', 'not verbatim')]:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                run(source_id, quote)
        run('a-1', 'I set a TTL')


class ProviderTests(unittest.TestCase):
    def free_environment(self):
        env = {'OPENROUTER_API_KEY':'test-only-key', 'POST_REVIEW_FREE_ONLY':'1'}
        for role, model, family in [('A','google/gemma-4-31b-it:free','gemma'),
                                    ('B','inclusionai/ling-3.2-flash:free','ling'),
                                    ('JUDGE','nvidia/nemotron-3.5-super-vl:free','nemotron')]:
            env.update({f'POST_REVIEW_{role}_PROVIDER':'openrouter', f'POST_REVIEW_{role}_MODEL':model,
                        f'POST_REVIEW_{role}_FAMILY':family})
        return env

    def test_explicit_free_families_are_valid_but_paid_routes_and_routers_are_blocked(self):
        env = self.free_environment()
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(len(configuration()), 3)
        for model in ('google/gemma-4-31b-it', 'openrouter/auto', 'openrouter/free', 'auto'):
            with self.subTest(model=model), patch.dict(os.environ, {**env, 'POST_REVIEW_A_MODEL':model}, clear=True):
                with self.assertRaises(ReviewConfigurationError):
                    configuration()
        with patch.dict(os.environ, {**env, 'POST_REVIEW_FREE_ONLY':'typo'}, clear=True), self.assertRaises(ReviewConfigurationError):
            configuration()

    def test_free_requests_have_zero_price_caps_no_model_fallback_and_bounded_reasoning(self):
        seen = []
        def respond(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':'{}'}}]})
        with patch.dict(os.environ,self.free_environment(),clear=True):
            for route in configuration():
                adapter = ModelAdapter(route,httpx.MockTransport(respond))
                self.assertEqual(adapter.invoke([{'role':'user','content':'Return JSON.'}]), '{}')
                with self.assertRaises(ReviewProviderError):
                    adapter.invoke([])
        self.assertEqual(len(seen), 3)
        for body in seen:
            self.assertTrue(body['model'].endswith(':free'))
            self.assertNotIn('models', body)
            self.assertEqual(body['provider']['max_price'], {'prompt':0,'completion':0,'request':0,'image':0})
            self.assertFalse(body['provider']['allow_fallbacks'])
            self.assertTrue(body['provider']['require_parameters'])
            self.assertEqual(body['reasoning'], {'enabled':False})
            self.assertEqual(body['max_tokens'], 1800)

    def test_direct_paid_adapter_cannot_bypass_free_only_policy(self):
        transport = Mock()
        route = ModelRoute('judge','openrouter','paid/model','family','test-only-key')
        adapter = ModelAdapter(route,transport)
        with patch.dict(os.environ,{'POST_REVIEW_FREE_ONLY':'1'},clear=True), self.assertRaises(ReviewConfigurationError):
            adapter.invoke([])
        self.assertEqual(adapter.requests, 0)
        transport.handle_request.assert_not_called()

    def test_free_rate_limit_is_one_failed_request_without_fallback(self):
        seen = []
        def respond(request):
            seen.append(json.loads(request.content))
            return httpx.Response(429,json={'error':{'message':'Rate limited'}})
        with patch.dict(os.environ,self.free_environment(),clear=True):
            adapter=ModelAdapter(configuration()[0],httpx.MockTransport(respond))
            with self.assertRaises(ReviewProviderError):
                adapter.invoke([])
            with self.assertRaises(ReviewProviderError):
                adapter.invoke([])
        self.assertEqual(len(seen),1)

    def test_adapter_budget_and_transport_contract(self):
        seen = []
        def respond(request):
            seen.append(json.loads(request.content))
            self.assertEqual(request.headers['Authorization'], 'Bearer private-test-key')
            return httpx.Response(200, json={'choices':[{'finish_reason':'stop','message':{'content':'{}'}}], 'usage':{'total_tokens':9}})
        route = ModelRoute('a','openrouter','explicit/model','family','private-test-key')
        adapter = ModelAdapter(route, httpx.MockTransport(respond))
        self.assertNotIn('private-test-key', repr(route))
        self.assertEqual(adapter.invoke([{'role':'user','content':'JSON'}]), '{}')
        self.assertFalse(seen[0]['provider']['allow_fallbacks'])
        self.assertEqual(adapter.tokens, 9)
        with self.assertRaises(ReviewProviderError):
            adapter.invoke([])
        self.assertEqual(len(seen), 1)

    def test_missing_or_duplicate_families_never_silently_fall_back(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(ReviewConfigurationError):
            configuration()
        env = {'GROQ_API_KEY':'test'}
        for role in ('A','B','JUDGE'):
            env.update({f'POST_REVIEW_{role}_PROVIDER':'groq', f'POST_REVIEW_{role}_MODEL':f'model-{role}', f'POST_REVIEW_{role}_FAMILY':'same-family'})
        with patch.dict(os.environ, env, clear=True), self.assertRaises(ReviewConfigurationError):
            configuration()

    def test_truncated_provider_output_is_not_an_assessment(self):
        adapter = ModelAdapter(ModelRoute('a','groq','m','family','key'), httpx.MockTransport(
            lambda request:httpx.Response(200,json={'choices':[{'finish_reason':'length','message':{'content':'{}'}}]})))
        with self.assertRaises(ReviewProviderError):
            adapter.invoke([])


class ReviewRouteTests(unittest.TestCase):
    def setUp(self):
        self.repository = MemoryRepository()
        def owner(request: Request):
            if not request.headers.get('x-test-owner'):
                raise HTTPException(401, 'Sign in')
            return request.headers['x-test-owner']
        app = FastAPI()
        app.include_router(build_router(self.repository, owner))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.headers = {'x-test-owner':'alice'}

    def test_preview_is_local_and_requires_auth(self):
        self.assertEqual(self.client.post('/api/reviews/prepare',json=demo.SAMPLE).status_code,401)
        with patch('app.review.routes.configuration') as models:
            response = self.client.post('/api/reviews/prepare',json=demo.SAMPLE,headers=self.headers)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['model_requests'],0)
        models.assert_not_called()

    def test_external_review_needs_explicit_confirmation_before_config_or_calls(self):
        with patch('app.review.routes.configuration') as models:
            response=self.client.post('/api/reviews/run',json=demo.SAMPLE,headers=self.headers)
        self.assertEqual(response.status_code,400)
        models.assert_not_called()

    def live_run(self, transcript_suffix=''):
        body = {**demo.SAMPLE, 'transcript': demo.SAMPLE['transcript'] + transcript_suffix,
                'consent_to_external_processing': True, 'evidence_confirmed': True}
        return self.client.post('/api/reviews/run', json=body, headers=self.headers)

    def test_daily_limit_blocks_new_live_runs_but_not_cached_repeats(self):
        routes = [ModelRoute(r, 'openrouter', f'model-{r}:free', f'family-{r}', 'k') for r in ('a', 'b', 'judge')]
        report = lambda *a, **k: {'status': 'complete', 'demo': False, 'final': {}, 'reviews': []}
        with patch.dict(os.environ, {'POST_REVIEW_DAILY_LIMIT': '1'}), \
             patch('app.review.routes.configuration', return_value=routes), \
             patch('app.review.routes.evaluate', side_effect=report) as running:
            first = self.live_run()
            repeat = self.live_run()
            blocked = self.live_run('\nCandidate: One more answer.')
            settings = self.client.get('/api/reviews/configuration', headers=self.headers).json()
        self.assertEqual(first.status_code, 200)
        self.assertEqual(repeat.status_code, 200)
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(running.call_count, 1)
        self.assertEqual((settings['daily_limit'], settings['daily_remaining']), (1, 0))

    def test_daily_limit_resets_on_a_new_day_and_rejects_bad_values(self):
        from app.review.routes import DailyBudget, daily_limit
        day = ['2026-11-18']
        budget = DailyBudget(clock=lambda: day[0])
        self.assertTrue(budget.take(1))
        self.assertFalse(budget.take(1))
        day[0] = '2026-11-19'
        self.assertTrue(budget.take(1))
        self.assertTrue(DailyBudget().take(0))
        for bad in ('-1', 'ten', '1001'):
            with patch.dict(os.environ, {'POST_REVIEW_DAILY_LIMIT': bad}), self.assertRaises(ReviewConfigurationError):
                daily_limit()

    def test_sample_report_is_saved_reused_and_cannot_be_reopened_by_another_owner(self):
        real = evaluate
        with patch('app.review.routes.evaluate', side_effect=lambda *a,**k:real(*a,encoder=Encoder(),**k)) as running:
            first=self.client.post('/api/reviews/demo',json={},headers=self.headers)
            second=self.client.post('/api/reviews/demo',json={},headers=self.headers)
        self.assertEqual(first.status_code,200)
        self.assertEqual(first.json()['run_id'],second.json()['run_id'])
        self.assertTrue(first.json()['demo'])
        self.assertEqual(running.call_count,1)
        path='/api/reviews/'+first.json()['run_id']
        self.assertEqual(self.client.get(path,headers=self.headers).status_code,200)
        self.assertEqual(self.client.get(path,headers={'x-test-owner':'bob'}).status_code,404)

    def sample(self):
        real = evaluate
        with patch('app.review.routes.evaluate', side_effect=lambda *a,**k:real(*a,encoder=Encoder(),**k)):
            return self.client.post('/api/reviews/demo',json={},headers=self.headers).json()

    def test_human_correction_is_kept_beside_ai_finding_and_owner_scoped(self):
        report = self.sample()
        criterion = report['criteria'][0]['id']
        path = f"/api/reviews/{report['run_id']}/corrections"
        body = {'criterion_id': criterion, 'status': 'needs_verification', 'reason': 'Ask for a concrete invalidation example.'}
        self.assertEqual(self.client.post(path, json=body, headers={'x-test-owner':'bob'}).status_code, 404)
        self.assertEqual(self.client.post(path, json={**body, 'reason': 'short'}, headers=self.headers).status_code, 422)
        self.assertEqual(self.client.post(path, json={**body, 'criterion_id': 'other'}, headers=self.headers).status_code, 422)
        updated = self.client.post(path, json=body, headers=self.headers).json()
        correction = updated['corrections'][0]
        self.assertEqual(correction['human_status'], 'needs_verification')
        self.assertEqual(correction['ai_status'], report['final']['findings'][0]['status'])
        self.assertEqual(updated['final'], report['final'])  # The AI finding itself is unchanged.
        again = self.client.get(f"/api/reviews/{report['run_id']}", headers=self.headers).json()
        self.assertEqual(len(again['corrections']), 1)
        self.assertEqual(len(self.sample()['corrections']), 1)  # A cached rerun cannot hide the correction.

    def test_delete_removes_report_for_owner_only_and_clears_cached_copy(self):
        report = self.sample()
        path = f"/api/reviews/{report['run_id']}"
        self.assertEqual(self.client.delete(path, headers={'x-test-owner':'bob'}).status_code, 404)
        self.assertEqual(self.client.delete(path, headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get(path, headers=self.headers).status_code, 404)
        self.assertEqual(self.client.delete(path, headers=self.headers).status_code, 404)
        self.assertNotEqual(self.sample()['run_id'], report['run_id'])  # A new run, not the deleted cache entry.


class HybridSearchTests(unittest.TestCase):
    def test_bm25_finds_exact_terms_and_ignores_unrelated_text(self):
        from app.review.evidence import bm25_rank
        texts = ['I set a Redis cache with a TTL.', 'We had standups every day.', 'Redis Redis keys expire.']
        self.assertEqual(bm25_rank('Redis cache', texts, ['a', 'b', 'c'])[0], 'a')
        self.assertNotIn('b', bm25_rank('Redis cache', texts, ['a', 'b', 'c']))

    def test_fusion_lifts_items_high_in_either_list(self):
        from app.review.evidence import fuse
        self.assertEqual(fuse([['x', 'y', 'z'], ['z', 'w']])[:2], ['z', 'x'])
        self.assertEqual(fuse([['x', 'y'], []]), ['x', 'y'])


class FollowUpAndTraceTests(unittest.TestCase):
    def run_sample(self, roles=("a", "b", "judge", "followup"), followup=None):
        adapters = [demo.ScriptedAdapter(role) for role in roles]
        if followup is not None:
            adapters[3].invoke = lambda messages: followup
        return evaluate(demo.payload(), adapters, encoder=Encoder(), seed=1, demo=True)

    def test_follow_up_branch_runs_only_for_skills_that_need_verification(self):
        report = self.run_sample()
        self.assertEqual({q['criterion_id'] for q in report['follow_ups']}, {'caching'})
        self.assertEqual([s['status'] for s in report['trace']['steps']], ['ok'] * 5)
        self.assertEqual(report['trace']['judge_adjustments'], [{'criterion_id': 'caching', 'from': 'agreed', 'to': 'proposed_resolution'}])
        without = self.run_sample(roles=("a", "b", "judge"))
        self.assertIsNone(without['follow_ups'])
        self.assertEqual(without['trace']['steps'][-1]['status'], 'skipped')

    def test_invented_follow_up_quote_is_dropped_but_report_stays_complete(self):
        bad = json.dumps({"questions": [{"criterion_id": "caching", "source_id": "transcript-002",
                                         "quote": "I wrote a distributed cache", "question": "Tell me more about the distributed cache."}]})
        report = self.run_sample(followup=bad)
        self.assertEqual(report['status'], 'complete')
        self.assertEqual(report['follow_ups'], [])
        self.assertEqual(report['trace']['steps'][-1]['status'], 'failed')
        self.assertFalse(report['trace']['quote_checks'][-1]['passed'])

    def test_follow_up_cannot_target_settled_skill_or_quote_interviewer(self):
        from app.review.models import FollowUpOutput, validate_followups
        sources = {s.id: s for s in prepare(demo.payload())}
        def output(**item):
            return FollowUpOutput.model_validate({"questions": [{"criterion_id": "caching", "source_id": "transcript-002",
                                                                 "quote": "60-second TTL", "question": "Why sixty seconds for the TTL?", **item}]})
        validate_followups(output(), {"caching"}, sources)
        with self.assertRaises(ValueError):
            validate_followups(output(criterion_id="transactions"), {"caching"}, sources)
        with self.assertRaises(ValueError):
            validate_followups(output(source_id="transcript-001", quote="Describe"), {"caching"}, sources)

    def test_trace_shows_both_rankers_and_added_context(self):
        retrieval = self.run_sample()['trace']['retrieval']
        caching = next(c for c in retrieval['criteria'] if c['criterion_id'] == 'caching')
        self.assertTrue(caching['dense'] and caching['words'])
        self.assertLessEqual(len(caching['kept']), 3)
        self.assertIn('resume-001', retrieval['added_context'])


class ClaimCheckerTests(unittest.TestCase):
    def setUp(self):
        self.repository = MemoryRepository()
        def owner(request: Request):
            return 'alice'
        app = FastAPI()
        app.include_router(build_router(self.repository, owner))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_claims_are_exact_resume_lines_starting_with_a_verb(self):
        from app.review.claims import extract_claims
        claims = extract_claims(demo.CLAIM_RESUME)
        self.assertEqual(len(claims), 4)
        self.assertTrue(all(c in demo.CLAIM_RESUME for c in claims))
        self.assertNotIn('Skills: Python, Redis, PostgreSQL, Docker', claims)
        self.assertEqual(extract_claims('• Built X\n• Built a large thing for the team\n• built a large thing for the team'),
                         ['Built a large thing for the team'])

    def test_extract_reads_text_and_rejects_bad_files_without_model_calls(self):
        import base64
        encoded = base64.b64encode(demo.CLAIM_RESUME.encode()).decode()
        data = self.client.post('/api/reviews/claims/extract', json={'filename': 'cv.txt', 'content_base64': encoded}).json()
        self.assertEqual(len(data['claims']), 4)
        for filename, content in (('cv.pdf', encoded), ('cv.docx', encoded), ('cv.txt', 'not base64!')):
            response = self.client.post('/api/reviews/claims/extract', json={'filename': filename, 'content_base64': content})
            self.assertEqual(response.status_code, 422, filename)

    def test_extract_and_links_routes_keep_repositories_after_social_links(self):
        from tests.test_resume_parsing import pdf_with_links
        response = self.client.post('/api/reviews/claims/extract', json={
            'filename': 'synthetic.pdf', 'content_base64': pdf_with_links()})
        self.assertEqual(response.status_code, 200)
        response = self.client.post('/api/reviews/claims/links', json={'resume': response.json()['resume']})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['repos'], [
            'https://github.com/example-person/project-alpha', 'https://github.com/example-person/project-beta'])

    def test_sample_check_backs_two_claims_and_writes_follow_ups_for_the_unclear_one(self):
        real = evaluate
        with patch('app.review.routes.evaluate', side_effect=lambda *a, **k: real(*a, encoder=Encoder(), **k)):
            report = self.client.post('/api/reviews/claims/demo', json={}).json()
        self.assertEqual(report['status'], 'complete')
        statuses = {f['criterion_id']: f['status'] for f in report['final']['findings']}
        self.assertEqual(statuses, {'claim_1': 'demonstrated', 'claim_2': 'needs_verification',
                                    'claim_3': 'demonstrated', 'claim_4': 'not_assessed'})
        self.assertEqual({q['criterion_id'] for q in report['follow_ups']}, {'claim_2'})
        self.assertEqual(report['trace']['judge_adjustments'][0]['criterion_id'], 'claim_2')
        self.assertEqual(report['audit']['model_requests'], 0)

    def test_live_check_needs_consent_and_at_most_eight_claims(self):
        body = {'transcript': demo.CLAIM_TRANSCRIPT, 'resume': demo.CLAIM_RESUME, 'claims': ['Built a Redis caching layer']}
        with patch('app.review.routes.configuration') as models:
            self.assertEqual(self.client.post('/api/reviews/claims/check', json=body).status_code, 400)
            models.assert_not_called()
        too_many = {**body, 'claims': ['Built a thing number %d for the team' % i for i in range(9)], 'consent_to_external_processing': True}
        self.assertEqual(self.client.post('/api/reviews/claims/check', json=too_many).status_code, 422)

    def test_stream_sends_each_graph_step_then_the_report(self):
        real = evaluate
        with patch('app.review.routes.evaluate', side_effect=lambda *a, **k: real(*a, encoder=Encoder(), **k)):
            response = self.client.post('/api/reviews/claims/demo/stream', json={})
        lines = [json.loads(line) for line in response.text.splitlines()]
        steps = [(e['step'], e['state']) for e in lines if e['type'] == 'step']
        self.assertEqual(steps[:2], [('ingest', 'start'), ('ingest', 'end')])
        self.assertIn(('follow_up', 'end'), steps)
        self.assertEqual(lines[-1]['type'], 'result')
        self.assertEqual(lines[-1]['report']['status'], 'complete')

    def test_stream_rejects_missing_consent_before_streaming(self):
        body = {'transcript': demo.CLAIM_TRANSCRIPT, 'resume': '', 'claims': ['Built a Redis caching layer for lookups']}
        self.assertEqual(self.client.post('/api/reviews/claims/check/stream', json=body).status_code, 400)


class JudgeCannotOverruleAgreementTests(unittest.TestCase):
    def test_two_agreeing_reviewers_outrank_the_judge(self):
        from app.review.models import CouncilOutput, settle_resolution, validate_adjudication
        reviewer = {'criterion_id': 'c1', 'status': 'needs_verification', 'explanation': 'Partly shown in the answer.',
                    'evidence': [{'source_id': 'transcript-002', 'quote': 'I used Redis'}]}
        reviews = [{'findings': [reviewer]}, {'findings': [{**reviewer, 'evidence': []}]}]
        judged = CouncilOutput.model_validate({'summary': 'A summary of at least twenty chars.', 'findings': [
            {'criterion_id': 'c1', 'status': 'not_assessed', 'explanation': 'Judge thinks nothing shown.',
             'evidence': [], 'resolution': 'unresolved'}]})
        changed = settle_resolution(judged, reviews)
        finding = judged.findings[0]
        self.assertEqual((finding.status, finding.resolution), ('needs_verification', 'agreed'))
        self.assertEqual(finding.evidence[0].quote, 'I used Redis')  # The reviewer with more evidence is kept.
        self.assertEqual(changed[0]['reason'], 'judge overruled two agreeing reviewers')
        validate_adjudication(judged, reviews)


class SavedChecksTests(unittest.TestCase):
    def setUp(self):
        self.repository = MemoryRepository()
        app = FastAPI()
        def owner(request: Request):
            return request.headers.get('x-test-owner', 'alice')
        app.include_router(build_router(self.repository, owner))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_save_list_open_and_delete_a_check_with_code_results(self):
        real = evaluate
        with patch('app.review.routes.evaluate', side_effect=lambda *a, **k: real(*a, encoder=Encoder(), **k)):
            report = self.client.post('/api/reviews/claims/demo', json={}).json()
        code = self.client.post('/api/reviews/claims/code/sample', json={}).json()
        saved = self.client.post('/api/reviews/claims/save', json={'run_id': report['run_id'], 'candidate_name': 'Asha Rao', 'code': code}).json()
        self.assertEqual(saved['interview'], {'backed': 2, 'total': 3})
        self.assertEqual(saved['assessment'], {'assessed': 3, 'total': 4})
        self.assertEqual(saved['code'], {'found': 2, 'total': 3})  # Experience is excluded; only searched project claims count.
        self.assertIn('Built a Redis caching layer', saved['claims'][0])
        listed = self.client.get('/api/reviews/claims/history').json()
        self.assertEqual([c['candidate'] for c in listed['checks']], ['Asha Rao'])
        self.assertEqual(listed['checks'][0]['interview'], {'backed': 2, 'total': 3})
        self.assertEqual(listed['checks'][0]['assessment'], {'assessed': 3, 'total': 4})
        self.assertEqual(listed['retention_days'], 30)
        opened = self.client.get(f"/api/reviews/claims/history/{saved['id']}").json()
        self.assertEqual(opened['report']['run_id'], report['run_id'])
        self.assertEqual(opened['check']['interview'], {'backed': 2, 'total': 3})
        self.assertEqual(opened['check']['assessment'], {'assessed': 3, 'total': 4})
        self.assertEqual(len(opened['check']['code_result']['claims']), 4)
        self.assertEqual(self.client.get(f"/api/reviews/claims/history/{saved['id']}", headers={'x-test-owner': 'bob'}).status_code, 404)
        self.assertEqual(self.client.delete(f"/api/reviews/claims/history/{saved['id']}").status_code, 200)
        self.assertEqual(self.client.get(f"/api/reviews/{report['run_id']}").status_code, 404)  # Report deleted with it.

    def test_cannot_save_someone_elses_report(self):
        self.repository.save_run('r1', 'post_interview_review', 't', {'criteria': [], 'sources': []}, owner_id='bob')
        self.assertEqual(self.client.post('/api/reviews/claims/save', json={'run_id': 'r1', 'candidate_name': 'X'}).status_code, 404)

    def test_unassessed_and_partial_reports_have_no_scored_claims(self):
        for run_id, final in [('all-unassessed', {'findings': [
            {'criterion_id': 'c1', 'status': 'not_assessed'}, {'criterion_id': 'c2', 'status': 'not_assessed'}]}),
                              ('partial', None)]:
            with self.subTest(run_id=run_id):
                report = {'criteria': [{'description': 'Built a thing'}, {'description': 'Tested a thing'}],
                          'sources': [], 'final': final, 'demo': True}
                self.repository.save_run(run_id, 'post_interview_review', 'transcript', report, owner_id='alice')
                response = self.client.post('/api/reviews/claims/save', json={'run_id': run_id, 'candidate_name': run_id})
                self.assertEqual(response.status_code, 200)
                saved = response.json()
                self.assertEqual(saved['interview'], {'backed': 0, 'total': 0})
                self.assertEqual(saved['assessment'], {'assessed': 0, 'total': 2})
