"""Search each mapped project's own files; absence of access is not missing code."""

import zipfile
from . import code_evidence
from .claim_context import validate_context, code_counts


def check_projects(texts, contexts, projects, *, fetch=None):
    validate_context(texts, contexts, projects)
    fetch = fetch or code_evidence.fetch_repo
    by_project = {p.id: p for p in projects}
    targets = {}
    for claim in contexts:
        project = by_project.get(claim.project_id) if claim.section == "project" else None
        if project and project.repo:
            name = code_evidence.repo_name(project.repo)
            targets.setdefault(name.casefold(), name)
    if len(targets) > 3:
        raise ValueError("Check at most three distinct project repositories at a time")
    repos, files, failures = [], {}, {}
    for key, name in targets.items():
        try:
            meta, content = fetch(name)
            repos.append(meta)
            if not content:
                failures[key] = "No searchable source/configuration files were available"
            else:
                files[key] = {f"{name}/{path}": text for path, text in content.items()}
        except (ValueError, OSError, zipfile.BadZipFile):
            failures[key] = "Repository unavailable or could not be scanned"
    results = []
    for index, text in enumerate(texts):
        claim = contexts[index] if contexts else None
        project = by_project.get(claim.project_id) if claim and claim.section == "project" else None
        result = {"claim": text, "claim_id": claim.id if claim else f"claim_{index+1}",
                  "section": claim.section if claim else "other", "project_id": project.id if project else None,
                  "repo": project.repo if project else None, "status": "not_checked", "checked": False}
        if claim and claim.section == "experience":
            result["reason"] = "Experience claim — company code is not checked"
        elif not claim or claim.section != "project":
            result["reason"] = "Confirm this claim's section before checking code"
        elif not project:
            result["reason"] = "No project assigned"
        elif not project.repo:
            result["reason"] = "No repository provided for this project"
        else:
            key = code_evidence.repo_name(project.repo).casefold()
            if key in failures:
                result["reason"] = failures[key]
            else:
                result.update(code_evidence.match_claims([text], files[key])[0], checked=True)
        results.append(result)
    return {"scope_version": 2, "repos": repos, "claims": results,
            "score": code_counts({"claims": results}, texts), "demo": False}
