import unittest

from tools.retrieval_recall import precision


def row(expected, predicted, overclaim=False):
    return {"criterion_id": "c", "expected": expected, "predicted": predicted, "overclaim": overclaim}


class PrecisionTests(unittest.TestCase):
    def test_counts_accepted_and_found_demonstrated(self):
        results = {"case": {"scores": {
            "reviewer_1": [row("demonstrated", "demonstrated"), row("not_assessed", "demonstrated", True)],
            "reviewer_2": [row("demonstrated", "needs_verification")],
            "council": None,
        }}}
        out = precision(results)
        self.assertEqual(out["reviewer_1"], {"said_demonstrated": 2, "label_accepts": 1,
                                             "labelled_demonstrated": 1, "found_demonstrated": 1})
        self.assertEqual(out["reviewer_2"]["found_demonstrated"], 0)
        self.assertEqual(out["council"]["said_demonstrated"], 0)


class WithQuestionTests(unittest.TestCase):
    def test_answer_is_embedded_with_the_question_before_it(self):
        from app.review.evidence import _with_question
        from app.review.models import Source
        make = lambda i, speaker, text: Source(id=f"t{i}", kind="transcript", speaker=speaker,
                                               start_line=i, end_line=i, text=text)
        sources = [make(1, "Interviewer", "Why was the page slow?" + "x" * 400),
                   make(2, "Candidate", "I kept lookups in Redis."), make(3, "Candidate", "Then I measured it.")]
        self.assertTrue(_with_question(sources, 1).endswith("\nI kept lookups in Redis."))
        self.assertEqual(len(_with_question(sources, 1).split("\n")[0]), 300)
        self.assertIn("Why was the page slow?", _with_question(sources, 2))
        self.assertEqual(_with_question([sources[1]], 0), "I kept lookups in Redis.")


if __name__ == "__main__":
    unittest.main()
