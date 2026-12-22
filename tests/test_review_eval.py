"""Review evaluation contracts. Fake reports only; no model or network calls."""

import unittest
import json
import tempfile
from pathlib import Path

from tools import review_eval


class ReviewEvalTests(unittest.TestCase):
    def test_larger_suite_keeps_draft_labels_out_of_the_human_key(self):
        cases = review_eval.load_suite()
        self.assertEqual(len(cases), 100)
        self.assertEqual(len({c['id'] for c in cases}), 100)
        extended = review_eval.load_suite('extended')
        self.assertEqual(len(extended), 80)
        self.assertEqual(len({c['group'] for c in extended}), 10)
        self.assertFalse(any(k.startswith('extended-') for k in review_eval.load_labels()['vanshikha']))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'labels_test.json'
            path.write_text(json.dumps({'labeller': 'test', 'labels': {
                'extended-001': {'status': 'demonstrated', 'review_status': 'draft'},
                'extended-002': {'status': 'needs_verification', 'review_status': 'human_reviewed'}}}))
            self.assertEqual(review_eval.load_labels(folder), {'test': {'extended-002': 'needs_verification'}})

    def test_comparison_uses_the_same_cases_and_retains_missing_results(self):
        def row(a, b, c):
            return {'outputs': dict(zip(review_eval.SYSTEMS, (a, b, c))), 'model_requests': 3, 'status': 'complete' if c else 'partial'}
        saved = {'runs': {'r': {'a': row('demonstrated', 'demonstrated', 'demonstrated'),
                                'b': row('demonstrated', None, None)}}}
        result = review_eval.report_data(saved, {'a': 'demonstrated', 'b': 'not_assessed'})['runs']['r']
        self.assertEqual(result['shared_case_ids'], ['a'])
        self.assertEqual(result['systems']['reviewer_1']['accuracy'], .5)
        self.assertEqual(result['systems']['council']['missing'], 1)
        self.assertEqual(result['paired']['reviewer_1']['accuracy'], 1)
        self.assertEqual(result['paired']['council']['accuracy'], 1)
        self.assertEqual(result['cost_missing_requests'], 6)  # Historical billing is unknown, not free.

    def test_retries_keep_attempt_costs_but_never_merge_predictions(self):
        def row(a, b, cost):
            return {'outputs': dict(zip(review_eval.SYSTEMS, (a, b, None))), 'status': 'partial',
                    'model_requests': 2, 'model_metrics': [
                        {'role': 'reviewer_1', 'requests': 1, 'cost_usd': cost, 'total_tokens': 5, 'seconds': 1},
                        {'role': 'reviewer_2', 'requests': 1, 'cost_usd': None, 'total_tokens': None, 'seconds': 2}]}
        done = {}
        review_eval.record_attempt(done, 'a', row('demonstrated', None, .01))
        review_eval.record_attempt(done, 'a', row(None, 'demonstrated', .02))
        self.assertIsNone(done['a']['outputs']['reviewer_1'])
        self.assertEqual(len(done['a']['attempts']), 2)
        result = review_eval.report_data({'runs': {'r': done}}, {'a': 'demonstrated'})['runs']['r']
        self.assertEqual(result['model_requests_all_attempts'], 4)
        self.assertEqual(result['reported_cost_usd'], .03)
        self.assertEqual(result['cost_missing_requests'], 2)
        self.assertEqual(result['shared_case_ids'], [])

    def test_class_metrics_distinguish_missing_from_wrong(self):
        result = review_eval.compare({'a': 'demonstrated', 'b': 'needs_verification', 'c': 'not_assessed'},
                                     {'a': 'demonstrated', 'b': 'demonstrated'})
        self.assertEqual(result['accuracy'], .5)
        self.assertEqual(result['completion_rate'], 2 / 3)
        self.assertEqual(result['per_class']['demonstrated']['precision'], .5)
        self.assertEqual(review_eval.percentile([1, 2, 3, 4], .95), 4)
        self.assertIsNone(review_eval.compare({}, {})['accuracy'])

    def test_stability_is_not_claimed_across_different_model_configurations(self):
        row = {'outputs': dict.fromkeys(review_eval.SYSTEMS, 'demonstrated'), 'model_requests': 3}
        saved = {'runs': {'one': {'a': row}, 'two': {'a': row}},
                 'run_metadata': {'one': {'models': ['a', 'b', 'c']}, 'two': {'models': ['x', 'y', 'z']}}}
        self.assertIn('Stability not compared', review_eval.report_text(saved, {'a': 'demonstrated'}))

    def test_model_cohorts_normalize_old_and_new_record_formats(self):
        row = {'outputs': dict.fromkeys(review_eval.SYSTEMS, 'demonstrated'), 'model_requests': 3}
        saved = {'runs': {'r': {'a': {**row, 'models': ['a', 'b', 'c']},
                                 'b': {**row, 'models': [{'model': m} for m in ['a', 'b', 'c']]}}}}
        result = review_eval.report_data(saved, {'a': 'demonstrated', 'b': 'demonstrated'})['runs']['r']
        self.assertFalse(result['mixed_models'])
        self.assertEqual(len(result['cohorts']), 1)

    def test_result_write_is_valid_json_and_does_not_leave_a_temporary_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'results.json'
            review_eval.save_results(path, {'runs': {'first': {}}})
            review_eval.save_results(path, {'runs': {'second': {}}})
            self.assertEqual(json.loads(path.read_text()), {'runs': {'second': {}}})
            self.assertEqual([p.name for p in Path(folder).iterdir()], ['results.json'])

    def test_cases_and_labels_load_and_cover_every_case(self):
        cases = review_eval.load_cases()
        labels = review_eval.load_labels()
        self.assertEqual(len(cases), 20)
        for name, theirs in labels.items():
            self.assertEqual(set(theirs), {c["id"] for c in cases}, name)
            self.assertTrue(set(theirs.values()) <= set(review_eval.STATUSES))

    def test_kappa_removes_luck(self):
        self.assertEqual(review_eval.kappa(["demonstrated"] * 4, ["demonstrated"] * 4), 1.0)
        a = ["demonstrated", "not_assessed", "demonstrated", "not_assessed"]
        self.assertEqual(review_eval.kappa(a, list(reversed(a))), -1.0)
        self.assertIsNone(review_eval.kappa([], []))

    def test_compare_counts_overclaim_underclaim_and_missing(self):
        key = {"a": "demonstrated", "b": "not_assessed", "c": "needs_verification"}
        s = review_eval.compare(key, {"a": "needs_verification", "b": "demonstrated", "c": None})
        self.assertEqual(s["overclaim"], ["b"])
        self.assertEqual(s["underclaim"], ["a"])
        self.assertEqual((s["scored"], s["missing"], s["agree"]), (2, 1, 0))

    def test_partial_report_keeps_valid_reviewer_and_stops_on_429(self):
        case = review_eval.load_cases()[0]
        report = {"status": "partial", "final": None,
                  "reviews": [{"reviewer_id": "Reviewer 2", "findings": [
                      {"criterion_id": case["criterion"]["id"], "status": "demonstrated", "evidence": []}]}],
                  "audit": {"model_requests": 2, "failure_kinds": {"reviewer_1": "ReviewProviderError <- HTTPStatusError 429"}}}
        result = review_eval.run_case(case, [], lambda payload, adapters: report)
        self.assertEqual(result["outputs"], {"reviewer_1": None, "reviewer_2": "demonstrated", "council": None})
        self.assertTrue(result["stopped"])

    def test_report_shows_stability_between_two_runs(self):
        out = {"reviewer_1": "demonstrated", "reviewer_2": "demonstrated", "council": "demonstrated"}
        saved = {"runs": {"run1": {"a": {"outputs": out, "model_requests": 3}},
                          "run2": {"a": {"outputs": {**out, "council": "needs_verification"}, "model_requests": 3}}}}
        text = review_eval.report_text(saved, {"a": "demonstrated"})
        self.assertIn("same status in 0 of 1", text)


if __name__ == "__main__":
    unittest.main()


class BaselineAndMeaningTests(unittest.TestCase):
    def test_keyword_baseline_needs_number_action_and_no_doubt(self):
        case = {"criterion": {"label": "Docker", "description": "Explain how a service was containerized."},
                "transcript": "Interviewer: Q?\nCandidate: I wrote a Dockerfile and the image went to 250 MB."}
        self.assertEqual(review_eval.baseline_rule(case), "demonstrated")
        case["transcript"] = "Interviewer: Q?\nCandidate: I never wrote a Dockerfile, but I used 2 images."
        self.assertEqual(review_eval.baseline_rule(case), "needs_verification")
        case["transcript"] = "Interviewer: So you wrote a Dockerfile?\nCandidate: Yes."
        self.assertEqual(review_eval.baseline_rule(case), "not_assessed")

    def test_meaning_check_warns_on_negated_quote_only(self):
        from app.review.evidence import prepare_transcript
        from app.review.meaning import meaning_flags
        sources = prepare_transcript("Interviewer: Docker?\nCandidate: I have never written a Dockerfile. A teammate did it.")
        source = next(s for s in sources if s.speaker == "Candidate")
        finding = {"criterion_id": "docker", "status": "demonstrated",
                   "evidence": [{"source_id": source.id, "quote": "written a Dockerfile"}]}
        flags = meaning_flags([finding], sources)
        self.assertEqual(flags[0]["reasons"], ["negation"])
        self.assertEqual(meaning_flags([{**finding, "status": "needs_verification"}], sources), [])
