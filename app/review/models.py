"""Input and evidence contracts shared by all model providers."""

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from app.core.transcripts import MAX_TRANSCRIPT_CHARS


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Criterion(StrictModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")
    label: str = Field(min_length=2, max_length=70)
    description: str = Field(min_length=10, max_length=300)


class ReviewInput(StrictModel):
    transcript: str = Field(min_length=30, max_length=MAX_TRANSCRIPT_CHARS)
    job_description: str = Field(min_length=20, max_length=3000)
    resume: str = Field(default="", max_length=4000)
    criteria: list[Criterion] = Field(min_length=1, max_length=3)
    consent_to_external_processing: bool = False
    evidence_confirmed: bool = False
    notebook_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$")

    @model_validator(mode="after")
    def validate_criteria(self):
        if len({c.id for c in self.criteria}) != len(self.criteria):
            raise ValueError("Criterion IDs must be unique")
        excluded = {"age", "gender", "race", "religion", "caste", "ethnicity", "nationality",
                    "disability", "marital status", "personality", "honesty", "intelligence"}
        if any(c.label.casefold() in excluded for c in self.criteria):
            raise ValueError("Use job-specific technical/competency criteria")
        return self


class Source(StrictModel):
    id: str
    kind: Literal["transcript", "resume"]
    speaker: str
    start_line: int
    end_line: int
    text: str
    turn_id: str | None = None
    start_time: str | None = None
    end_time: str | None = None


class Citation(StrictModel):
    source_id: str = Field(min_length=1, max_length=80)
    quote: str = Field(min_length=1, max_length=600)


class Finding(StrictModel):
    criterion_id: str
    status: Literal["demonstrated", "needs_verification", "not_assessed"]
    explanation: str = Field(min_length=10, max_length=650)
    evidence: list[Citation] = Field(max_length=3)


class ReviewerOutput(StrictModel):
    # Up to eight: a claim check can have eight criteria. validate_findings still requires exactly one per criterion.
    findings: list[Finding] = Field(min_length=1, max_length=8)


class AdjudicatedFinding(Finding):
    resolution: Literal["agreed", "proposed_resolution", "unresolved"]


class CouncilOutput(StrictModel):
    summary: str = Field(min_length=20, max_length=1000)
    findings: list[AdjudicatedFinding] = Field(min_length=1, max_length=8)


def validate_findings(result, criteria, allowed_sources):
    """Validate coverage and exact quotes, not correctness or entailment."""
    expected = {c.id for c in criteria}
    received = [finding.criterion_id for finding in result.findings]
    if set(received) != expected or len(received) != len(expected):
        raise ValueError("Output must assess every declared criterion exactly once")
    for finding in result.findings:
        if finding.status != "not_assessed" and not finding.evidence:
            raise ValueError("An affirmative finding needs interview evidence")
        seen = set()
        for reference in finding.evidence:
            source = allowed_sources.get(reference.source_id)
            if source is None:
                raise ValueError("Findings must quote supplied candidate answers exactly: unknown source ID")
            if source.kind != "transcript":
                raise ValueError("Findings must quote supplied candidate answers exactly: cited the resume")
            if source.speaker != "Candidate":
                raise ValueError("Findings must quote supplied candidate answers exactly: cited a non-Candidate turn")
            if not reference.quote or reference.quote not in source.text:
                raise ValueError("Findings must quote supplied candidate answers exactly: quote is not verbatim")
            key = (reference.source_id, reference.quote)
            if key in seen:
                raise ValueError("Duplicate evidence reference")
            seen.add(key)


def settle_resolution(result, reviews):
    """Derive 'agreed' in code: it is a fact about statuses, not a judgment.

    The judge only chooses between a proposal and unresolved. Returns the criteria
    whose label was changed, with the judge's label and the new one, for the run audit.
    """
    statuses = [{f["criterion_id"]: f["status"] for f in review["findings"]} for review in reviews]
    changed = []
    for finding in result.findings:
        # Two reviewers who agree outrank the judge: the judge reconciles disagreement, it does not
        # overrule agreement. Their own finding (already quote-checked) replaces the judge's.
        given = {review[finding.criterion_id] for review in statuses if finding.criterion_id in review}
        if len(reviews) >= 2 and len(given) == 1 and finding.status not in given:
            agreed = max((f for review in reviews for f in review["findings"] if f["criterion_id"] == finding.criterion_id),
                         key=lambda f: len(f["evidence"]))
            changed.append({"criterion_id": finding.criterion_id, "from": finding.status, "to": agreed["status"],
                            "reason": "judge overruled two agreeing reviewers"})
            finding.status, finding.explanation = agreed["status"], agreed["explanation"]
            finding.evidence = [Citation(**c) for c in agreed["evidence"]]
        unanimous = all(review[finding.criterion_id] == finding.status for review in statuses)
        wanted = "agreed" if unanimous else ("proposed_resolution" if finding.resolution == "agreed" else finding.resolution)
        if wanted != finding.resolution:
            changed.append({"criterion_id": finding.criterion_id, "from": finding.resolution, "to": wanted})
            finding.resolution = wanted
    return changed


def validate_adjudication(result, reviews):
    """Keep a judge's resolution consistent with the underlying reviewer statuses."""
    statuses = [
        {finding["criterion_id"]: finding["status"] for finding in review["findings"]}
        for review in reviews
    ]
    for finding in result.findings:
        if finding.resolution == "agreed" and any(
            review[finding.criterion_id] != finding.status for review in statuses
        ):
            raise ValueError("Unresolved disagreement cannot be labelled agreement")
        if finding.resolution == "unresolved" and finding.status == "demonstrated":
            raise ValueError("Unresolved findings cannot establish demonstration")


class FollowUp(StrictModel):
    criterion_id: str
    question: str = Field(min_length=10, max_length=300)
    source_id: str = Field(min_length=1, max_length=80)
    quote: str = Field(min_length=1, max_length=600)


class FollowUpOutput(StrictModel):
    questions: list[FollowUp] = Field(min_length=1, max_length=9)


def validate_followups(output, open_criteria, allowed_sources):
    """Each question must target a skill that needs verification and quote the exact Candidate words it builds on."""
    per_criterion = {}
    for item in output.questions:
        if item.criterion_id not in open_criteria:
            raise ValueError("Follow-up questions may only target skills that need verification")
        per_criterion[item.criterion_id] = per_criterion.get(item.criterion_id, 0) + 1
        if per_criterion[item.criterion_id] > 3:
            raise ValueError("At most three follow-up questions per skill")
        source = allowed_sources.get(item.source_id)
        if source is None or source.kind != "transcript" or source.speaker != "Candidate" or item.quote not in source.text:
            raise ValueError("Follow-up questions must quote supplied candidate answers exactly")
