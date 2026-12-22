"""Voluntary report feedback. Ratings describe user experience, not model accuracy."""

from statistics import mean
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ReviewFeedback(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    usefulness: int = Field(ge=1, le=5, strict=True)
    evidence_clarity: int = Field(ge=1, le=5, strict=True)
    would_use_again: bool = Field(strict=True)
    respondent_role: Literal["recruiter", "developer", "other"]
    comment: str = Field(default="", max_length=1000)


def feedback_summary(responses):
    def group(demo):
        rows = [r for r in responses if r["demo"] is demo]
        return {"responses": len(rows),
                "mean_usefulness": round(mean(r["feedback"]["usefulness"] for r in rows), 2) if rows else None,
                "mean_evidence_clarity": round(mean(r["feedback"]["evidence_clarity"] for r in rows), 2) if rows else None,
                "would_use_again": sum(r["feedback"]["would_use_again"] for r in rows)}
    return {"live": group(False), "sample": group(True), "responses": responses,
            "scope": "Your reports only. One latest response per report, not a count of unique users. "
                     "Sample feedback is separate; subjective ratings do not measure label accuracy."}
