"""Feedback persistence, ownership and live/sample separation; no external requests."""
import unittest

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.review.routes import build_router
from app.storage import MemoryRepository


class ReviewFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.repo = MemoryRepository()
        app = FastAPI()
        def owner(request: Request):
            return request.headers.get('x-test-owner', 'alice')
        app.include_router(build_router(self.repo, owner))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        for run, demo in [('live-report', False), ('sample-report', True)]:
            self.repo.save_run(run, 'post_interview_review', 'private transcript', {'demo': demo}, owner_id='alice')
        self.body = {'usefulness': 4, 'evidence_clarity': 3, 'would_use_again': True,
                     'respondent_role': 'recruiter', 'comment': 'Please make source links easier to find.'}

    def test_no_fake_responses_and_one_latest_response_per_report(self):
        summary = self.client.get('/api/reviews/feedback').json()
        self.assertEqual(summary['live']['responses'], 0)
        self.assertIsNone(summary['live']['mean_usefulness'])
        self.assertEqual(self.client.post('/api/reviews/live-report/feedback', json=self.body).status_code, 200)
        response = self.client.post('/api/reviews/live-report/feedback', json={**self.body, 'usefulness': 2})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get('/api/reviews/live-report').json()['feedback']['usefulness'], 2)
        self.client.post('/api/reviews/sample-report/feedback', json=self.body)
        summary = self.client.get('/api/reviews/feedback').json()
        self.assertEqual(summary['live']['responses'], 1)
        self.assertEqual(summary['live']['mean_usefulness'], 2)
        self.assertEqual(summary['sample']['responses'], 1)
        self.assertNotIn('private transcript', str(summary))

    def test_feedback_is_private_deleted_with_report_and_validated(self):
        self.assertEqual(self.client.post('/api/reviews/live-report/feedback', json=self.body,
                                          headers={'x-test-owner': 'bob'}).status_code, 404)
        self.assertEqual(self.client.get('/api/reviews/feedback', headers={'x-test-owner': 'bob'}).json()['responses'], [])
        for fields in ({'usefulness': 0}, {'evidence_clarity': True}, {'would_use_again': 'yes'},
                       {'demo': False}, {'comment': 'x' * 1001}):
            self.assertEqual(self.client.post('/api/reviews/live-report/feedback', json={**self.body, **fields}).status_code, 422)
        self.client.post('/api/reviews/live-report/feedback', json=self.body)
        self.assertEqual(self.client.delete('/api/reviews/live-report').status_code, 200)
        self.assertEqual(self.client.get('/api/reviews/feedback').json()['responses'], [])
