"""Review evaluation contracts. Fake reports only; no model or network calls."""

import unittest

from tools import review_eval


class ReviewEvalTests(unittest.TestCase):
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
