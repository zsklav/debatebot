"""Fixed synthetic sample, with explicitly scripted model outputs and no API calls."""

import json
from .models import ReviewInput
from .providers import ModelRoute

SAMPLE = {
    "job_description":"Backend engineer: explain practical caching decisions and transaction handling, including limitations and tests.",
    "transcript":"Interviewer: Describe your caching implementation.\nCandidate: I added Redis caching for product lookups with a 60-second TTL.\nInterviewer: How did you handle invalidation and concurrent writes?\nCandidate: I have not implemented invalidation beyond TTL or tested concurrent updates.",
    "resume":"Project claim: Used Redis caching in a backend API.",
    "criteria":[{"id":"caching", "label":"Caching", "description":"Explain the implemented caching mechanism and limitations; do not infer production-scale expertise."},
                {"id":"transactions", "label":"Transactions", "description":"Explain transaction boundaries, rollback and isolation using actual interview evidence."}]
}


class ScriptedAdapter:
    def __init__(self, role):
        self.route = ModelRoute(role, "scripted", "synthetic-sample", "not-a-real-model", "")
        self.requests, self.tokens = 0, 0
        self.role = role

    def invoke(self, messages):
        sources = json.loads(messages[-1]["content"])["sources"]
        answer = next(s for s in sources if "I added Redis caching" in s["text"])
        if self.role == "followup":
            limitation = next(s for s in sources if "I have not implemented" in s["text"])
            return json.dumps({"questions": [
                {"criterion_id": "caching", "source_id": answer["id"], "quote": "60-second TTL",
                 "question": "Why did you pick 60 seconds for the TTL, and what would go wrong with a much longer one?"},
                {"criterion_id": "caching", "source_id": limitation["id"], "quote": "I have not implemented invalidation beyond TTL",
                 "question": "If a product price changes, how long can users see the old price, and how would you fix that?"},
                {"criterion_id": "caching", "source_id": limitation["id"], "quote": "tested concurrent updates",
                 "question": "Two writes hit the same product at once. Walk me through what your cache would store."}]})
        limitation = next(s for s in sources if "I have not implemented" in s["text"])
        status = "demonstrated" if self.role == "a" else "needs_verification"
        caching = {"criterion_id":"caching", "status":status,
                   "explanation":"A concrete TTL example is present; invalidation and concurrent-update handling remain unverified.",
                   "evidence":[{"source_id":answer["id"], "quote":answer["text"]}]}
        if self.role != "a":
            caching["evidence"].append({"source_id":limitation["id"], "quote":limitation["text"]})
        transactions = {"criterion_id":"transactions", "status":"not_assessed",
                        "explanation":"The supplied excerpts do not demonstrate transaction handling; this does not establish a lack of ability.", "evidence":[]}
        output = {"findings":[caching, transactions]}
        if self.role == "judge":
            # Deliberate scripted mistake: the reviewers disagree on caching, yet the judge says
            # "agreed". The sample shows code correcting it to proposed_resolution.
            caching["resolution"], transactions["resolution"] = "agreed", "agreed"
            output["summary"] = "SYNTHETIC DEMO: A basic caching example is present. Advanced cache invalidation needs verification, and transactions were not assessed in these excerpts. Human review is required."
        return json.dumps(output)


def payload():
    return ReviewInput.model_validate(SAMPLE)


# Claim checker sample: a fictional candidate. Outputs below are scripted and labelled as such.
CLAIM_RESUME = """Asha Rao - Backend Developer
GitHub: https://github.com/asha-rao-sample/shop-api
Live demo: https://shop-api-sample.example.com
Projects
Shop API | https://github.com/asha-rao-sample/shop-api
- Built a Redis caching layer for product lookups that cut page load time by 75%
- Handled cache invalidation and concurrent writes for the product service
- Wrote pytest suites with mocked payment APIs for the checkout service
Experience
Fictional shop internship
- Led a team of 4 engineers to migrate the orders API to PostgreSQL
Skills: Python, Redis, PostgreSQL, Docker"""

CLAIM_TRANSCRIPT = """Interviewer: Tell me about the caching work on your resume.
Candidate: I added Redis caching for product lookups with a 60-second TTL. Page load dropped from about 900 milliseconds to 200.
Interviewer: How did you handle invalidation and concurrent writes?
Candidate: I have not implemented invalidation beyond TTL or tested concurrent updates.
Interviewer: How did you test the checkout service?
Candidate: I wrote pytest tests and mocked the payment provider with unittest.mock, including a test for a failed refund.
Interviewer: Anything else you would like to add?
Candidate: I enjoyed building the admin dashboard with the team."""

CACHE = "I added Redis caching for product lookups with a 60-second TTL."
SPEED = "Page load dropped from about 900 milliseconds to 200."
LIMIT = "I have not implemented invalidation beyond TTL or tested concurrent updates."
TESTS = "I wrote pytest tests and mocked the payment provider with unittest.mock"

# Per claim, in resume order: (status, quotes) for reviewer a, reviewer b and the judge.
# Claim 2 is a deliberate disagreement where the judge wrongly says "agreed"; code corrects it.
CLAIM_SCRIPT = [
    {"a": ("demonstrated", [CACHE, SPEED]), "b": ("demonstrated", [CACHE]), "judge": ("demonstrated", [CACHE, SPEED])},
    {"a": ("needs_verification", [LIMIT]), "b": ("not_assessed", []), "judge": ("needs_verification", [LIMIT])},
    {"a": ("demonstrated", [TESTS]), "b": ("demonstrated", [TESTS]), "judge": ("demonstrated", [TESTS])},
    {"a": ("not_assessed", []), "b": ("not_assessed", []), "judge": ("not_assessed", [])},
]
EXPLAIN = {"demonstrated": "The candidate describes doing this, with concrete detail.",
           "needs_verification": "The answer touches this claim but does not show it was done.",
           "not_assessed": "This claim did not come up in the interview."}


class ClaimScriptAdapter:
    """Scripted outputs for the claim sample. Quotes are located in the real retrieved sources."""

    def __init__(self, role):
        self.route = ModelRoute(role, "scripted", "synthetic-sample", "not-a-real-model", "")
        self.requests, self.tokens = 0, 0
        self.role = role

    def invoke(self, messages):
        context = json.loads(messages[-1]["content"])
        sources = context["sources"]
        def cite(quote):
            source = next(s for s in sources if quote in s["text"])
            return {"source_id": source["id"], "quote": quote}
        if self.role == "followup":
            limit = cite(LIMIT)
            return json.dumps({"questions": [
                {"criterion_id": "claim_2", **cite("I have not implemented invalidation beyond TTL"),
                 "question": "Your resume says you handled cache invalidation. What exactly happened when a product was updated?"},
                {"criterion_id": "claim_2", "source_id": limit["source_id"], "quote": "tested concurrent updates",
                 "question": "Describe one concurrent-write bug you saw in the product service and how you fixed it."}]})
        findings = []
        for criterion in context["criteria"]:
            index = int(criterion["id"].split("_")[1]) - 1
            status, quotes = CLAIM_SCRIPT[index][self.role][0], CLAIM_SCRIPT[index][self.role][1]
            finding = {"criterion_id": criterion["id"], "status": status, "explanation": EXPLAIN[status],
                       "evidence": [cite(q) for q in quotes]}
            if self.role == "judge":
                finding["resolution"] = "agreed"
            findings.append(finding)
        output = {"findings": findings}
        if self.role == "judge":
            output["summary"] = "Two claims are backed by the interview, one needs proof, and one was not discussed."
        return json.dumps(output)


# Sample repository for the code step: fixed files, so the sample needs no GitHub access.
SAMPLE_REPO = {"name": "asha-rao-sample/shop-api", "fork": False, "language": "Python", "pushed_at": None}
SAMPLE_FILES = {
    "README.md": "# shop-api\nProduct and checkout API built with FastAPI, Redis and PostgreSQL.\n",
    "requirements.txt": "fastapi\nredis\npsycopg[binary]\npytest\n",
    "app/cache.py": ("import redis\n\nclient = redis.Redis()\n\n\n"
                     "def get_product(product_id, load):\n"
                     "    # Redis caching for product lookups, 60-second TTL\n"
                     "    key = f\"product:{product_id}\"\n"
                     "    cached = client.get(key)\n"
                     "    if cached is None:\n"
                     "        cached = load(product_id)\n"
                     "        client.setex(key, 60, cached)\n"
                     "    return cached\n"),
    "tests/test_checkout.py": ("import pytest\nfrom unittest import mock\n\n\n"
                               "@mock.patch(\"app.payments.refund\")  # mocked payment provider\n"
                               "def test_failed_refund(refund):\n"
                               "    refund.side_effect = TimeoutError\n"),
}
SAMPLE_LINKS = [{"url": "https://shop-api-sample.example.com", "ok": False, "detail": "sample link, not checked"}]


def claim_payload():
    from .claims import claim_payload as build, extract_context
    parsed = extract_context(CLAIM_RESUME)
    return build(CLAIM_TRANSCRIPT, CLAIM_RESUME, [c["text"] for c in parsed["claim_details"]],
                 claim_contexts=parsed["claim_details"], projects=parsed["projects"])
