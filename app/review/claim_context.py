"""Resume section/project metadata. Context is not evidence of a claim."""

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator
from .code_evidence import repo_name


class Project(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = Field(pattern=r"^project_[a-z0-9_-]{1,32}$")
    name: str = Field(min_length=1, max_length=120)
    repo: str | None = Field(default=None, max_length=250)

    @field_validator("repo")
    @classmethod
    def canonical_repo(cls, value):
        if not value:
            return None
        return "https://github.com/" + repo_name(value)


class ResumeClaim(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = Field(pattern=r"^claim_[a-z0-9_-]{1,26}$")
    text: str = Field(min_length=20, max_length=300)
    section: Literal["experience", "project", "other"] = "other"
    project_id: str | None = Field(default=None, pattern=r"^project_[a-z0-9_-]{1,32}$")

    @model_validator(mode="after")
    def project_scope(self):
        if self.section != "project" and self.project_id is not None:
            raise ValueError("Only project claims may be assigned to a project")
        return self


def validate_context(texts, contexts, projects):
    if len({p.id for p in projects}) != len(projects):
        raise ValueError("Project IDs must be unique")
    if not contexts:
        return
    if [c.text for c in contexts] != texts or len({c.id for c in contexts}) != len(contexts):
        raise ValueError("Claim context must match each selected claim exactly, in order, with unique IDs")
    ids = {p.id for p in projects}
    if any(c.project_id and c.project_id not in ids for c in contexts):
        raise ValueError("Claim refers to an unknown project")


CHECKED_STATUSES = {"in_code", "partial", "readme_only", "not_found"}


def code_counts(code, selected):
    """Count unique, actually searched claims. Legacy rows have no checked flag."""
    if code is None:
        return None
    seen, found = set(), 0
    for match in code.get("claims", []):
        if match.get("claim") not in selected or match.get("status") not in CHECKED_STATUSES or match.get("checked") is False or match.get("section") == "experience":
            continue
        identity = match.get("claim_id") or match["claim"]
        if identity in seen:
            continue
        seen.add(identity)
        found += match["status"] == "in_code"
    return {"found": found, "total": len(seen)}


def saved_code(code, report):
    """Do not count stale mappings or claims excluded from the saved interview."""
    if code is None:
        return None
    selected = {c["id"]: c["description"] for c in report["criteria"] if "id" in c}
    texts = [c["description"] for c in report["criteria"]]
    contexts = {c["id"]: c for c in report.get("claim_contexts", [])}
    projects = {p["id"]: p for p in report.get("projects", [])}
    results = []
    for original in code.get("claims", []):
        match = dict(original)
        identifier = match.get("claim_id")
        if (identifier and selected.get(identifier) != match["claim"]) or (not identifier and match["claim"] not in texts):
            continue
        if contexts and (code.get("scope_version") != 2 or not identifier):
            match.update(status="not_checked", checked=False, reason="Project mapping was not recorded; rerun the code check")
        context = contexts.get(identifier)
        if context:
            project = projects.get(context.get("project_id"), {})
            if context["section"] != "project" or not project.get("repo") or match.get("repo") != project.get("repo"):
                match.update(status="not_checked", checked=False, reason=("Experience claim — company code is not checked"
                    if context["section"] == "experience" else "No matching project repository was checked"))
        results.append(match)
    return {**code, "claims": results}
