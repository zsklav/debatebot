"""Billing on failed outputs and missing-cost semantics; fake provider only."""
import unittest

import httpx

from app.review.metrics import model_metrics, usage_totals
from app.review.providers import ModelAdapter, ModelRoute, ReviewProviderError


class ReviewMetricsTests(unittest.TestCase):
    def adapter(self, usage, finish='stop', status=200):
        return ModelAdapter(ModelRoute('a', 'openrouter', 'test/model:free', 'test', 'fake-key'),
                            httpx.MockTransport(lambda r: httpx.Response(status, json={
                                'choices': [{'finish_reason': finish, 'message': {'content': '{}'}}], 'usage': usage})))

    def test_usage_is_recorded_even_when_a_charged_output_is_truncated(self):
        adapter = self.adapter({'prompt_tokens': 100, 'completion_tokens': 20, 'total_tokens': 120, 'cost': .005}, 'length')
        with self.assertRaises(ReviewProviderError):
            adapter.invoke([])
        metrics = model_metrics([adapter])
        self.assertEqual(metrics[0]['total_tokens'], 120)
        self.assertEqual(metrics[0]['cost_usd'], .005)
        self.assertGreaterEqual(metrics[0]['seconds'], 0)
        self.assertEqual(usage_totals(metrics)['reported_cost_usd'], .005)

    def test_missing_cost_is_unknown_and_explicit_zero_is_known(self):
        unknown, free = self.adapter({'total_tokens': 5}), self.adapter({'total_tokens': 5, 'cost': 0})
        unknown.invoke([])
        free.invoke([])
        self.assertFalse(usage_totals(model_metrics([unknown]))['cost_complete'])
        self.assertTrue(usage_totals(model_metrics([free]))['cost_complete'])
        self.assertEqual(usage_totals(model_metrics([unknown, free]))['cost_missing_requests'], 1)

    def test_malformed_telemetry_does_not_destroy_a_valid_response(self):
        adapter = self.adapter({'total_tokens': -1, 'cost': 'unknown', 'prompt_tokens': True})
        self.assertEqual(adapter.invoke([]), '{}')
        self.assertIsNone(adapter.tokens)
        self.assertIsNone(adapter.usage['cost_usd'])
