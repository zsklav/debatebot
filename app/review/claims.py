"""Resume claim checking: turn resume lines into checks against the interview.

Claims are resume lines or wrapped bullets, chosen by a fixed action-verb rule.
Only whitespace is joined; no model writes or rewrites a claim.
"""

import base64
import binascii
import io
import re

from pydantic import Field, model_validator

from .models import Criterion, ReviewInput
from .code_evidence import find_links
from .claim_context import Project, ResumeClaim, validate_context

MAX_CLAIMS = 8
MAX_FILE_BYTES = 2_000_000
MAX_RESUME_CHARS = 4000
MAX_LINK_SUFFIX_CHARS = 1000
ACTION = re.compile(
    r"^(built|designed|developed|implemented|led|wrote|created|optimi[sz]ed|reduced|improved|deployed|"
    r"managed|handled|integrated|automated|migrated|trained|analy[sz]ed|architected|launched|scaled|"
    r"tested|maintained|refactored|configured|containeri[sz]ed|engineered|owned|mentored|set up)\b", re.I)
BULLET = re.compile(r"^[\s•●▪◦\-\*–—·>\d.)]+")
BULLET_START = re.compile(r"^\s*(?:[•●▪◦\-*–—·>]|\d+[.)])\s+")
SECTION = re.compile(r"^(?:education|experience|work experience|professional experience|projects|"
                     r"personal projects|selected projects|technical projects|academic projects|internship experience|internships|employment|skills|technical skills|achievements|awards|certifications|"
                     r"publications|interests|references|summary|profile|links)\s*:?$", re.I)
CONNECTOR = re.compile(r"\b(?:with|using|for|and|a|an|the|to|of|on|in|by|from|local)$", re.I)
JOB = ("Verify resume claims. Each criterion is a verbatim claim from the candidate's resume. "
       "Decide only whether the candidate's own interview answers show that claim.")


class ClaimReviewInput(ReviewInput):
    """Same contract as a review, with up to eight claims and a fixed task description."""
    job_description: str = Field(default=JOB, min_length=20, max_length=3000)
    criteria: list[Criterion] = Field(min_length=1, max_length=MAX_CLAIMS)
    claim_contexts: list[ResumeClaim] = Field(default_factory=list, max_length=MAX_CLAIMS)
    projects: list[Project] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def check_context(self):
        validate_context([c.description for c in self.criteria], self.claim_contexts, self.projects)
        if self.claim_contexts and [c.id for c in self.criteria] != [c.id for c in self.claim_contexts]:
            raise ValueError("Criterion IDs must match their claim context")
        return self


def resume_text(filename, content_base64):
    """Plain text from an uploaded PDF or text file. Raises ValueError with a fixed message."""
    try:
        data = base64.b64decode(content_base64, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("The file could not be read")
    if len(data) > MAX_FILE_BYTES:
        raise ValueError("Use a resume under 2 MB")
    if filename.lower().endswith(".pdf"):
        if not data.startswith(b"%PDF-"):
            raise ValueError("That file is not a PDF")
        from pypdf import PdfReader
        try:
            reader = PdfReader(io.BytesIO(data))
            text = "\n".join(page.extract_text() or "" for page in reader.pages[:5])
            # Read every annotation before applying the repo/link limits. A GitHub
            # project link may come after social profiles and other clickable URLs.
            hidden = []
            for page in reader.pages[:5]:
                for annotation in page.get("/Annots") or []:
                    action = annotation.get_object().get("/A") or {}
                    if hasattr(action, "get_object"):
                        action = action.get_object()
                    uri = action.get("/URI") if hasattr(action, "get") else None
                    if isinstance(uri, str) and uri.startswith(("http://", "https://")) and uri not in text:
                        hidden.append(uri)
            text = _with_pdf_links(text, hidden)
        except Exception:
            raise ValueError("The PDF could not be read")
    elif re.search(r"\.(txt|md)$", filename, re.I):
        text = data.decode("utf-8", errors="replace")
    else:
        raise ValueError("Use a PDF, TXT or MD resume")
    text = text.replace("\r", "")
    if len(text.strip()) < 30:
        raise ValueError("No text found in the resume. Scanned PDFs are not supported")
    return text[:MAX_RESUME_CHARS]


def _with_pdf_links(text, hidden):
    """Reserve bounded space for actual repo URLs, including links beyond the text cap.

    Classify first: a profile URL must not consume the slots intended for repos.
    Keep the same three-repo/three-other-link limits as the code-check endpoint.
    """
    text = text.replace("\r", "")
    repos, others = find_links(text + "\n" + "\n".join(hidden))
    selected = [f"https://github.com/{repo}" for repo in repos] + others
    suffix = ""
    for url in selected:
        addition = (" " if suffix else "\nLinks: ") + url
        if len(suffix) + len(addition) <= MAX_LINK_SUFFIX_CHARS:
            suffix += addition
    budget = MAX_RESUME_CHARS - len(suffix)
    body = text[:budget]
    # Do not turn a cut-off visual line into an apparently complete resume claim.
    if len(text) > budget and "\n" in body and text[budget:budget + 1] != "\n":
        body = body.rsplit("\n", 1)[0]
    return body + suffix


def _resume_lines(text, *, keep_bullets=False):
    """Conservatively join visual continuation lines within explicit bullets."""
    pending = []
    for raw in text.splitlines():
        stripped = raw.strip()
        marked = bool(BULLET_START.match(raw))
        continues = False
        if pending and stripped and not marked and not SECTION.fullmatch(stripped) and not ACTION.match(stripped):
            indented = len(raw) > len(raw.lstrip())
            previous = pending[-1].rstrip()
            continues = indented or (not previous.endswith((".", "!", "?")) and (
                stripped[0].islower() or stripped[0].isdigit()
                or previous.endswith((",", ":", ";", "-")) or CONNECTOR.search(previous)))
        if continues:
            pending.append(stripped)
            continue
        if pending:
            yield ("• " if keep_bullets else "") + " ".join(pending)
            pending = []
        if marked:
            pending = [BULLET.sub("", raw).strip()]
        else:
            yield raw
    if pending:
        yield ("• " if keep_bullets else "") + " ".join(pending)


def extract_claims(text, limit=MAX_CLAIMS * 2):
    """Action-verb lines/bullets, preserving wording and joining wrapped whitespace."""
    claims, seen = [], set()
    if limit <= 0:
        return claims
    for raw in _resume_lines(text):
        line = re.sub(r"\s+", " ", BULLET.sub("", raw)).strip()
        if 20 <= len(line) <= 300 and ACTION.match(line) and line.casefold() not in seen:
            seen.add(line.casefold())
            claims.append(line)
        if len(claims) == limit:
            break
    return claims


def extract_context(text, limit=MAX_CLAIMS * 2):
    """Conservative section/title rules; ambiguous links stay unassigned for review.

    Only URLs inside a project's own text block may suggest its repo. The PDF's
    global Links suffix never assigns an otherwise unlocated annotation.
    """
    contexts, projects, seen = [], [], set()
    if limit <= 0:
        return {"claim_details": [], "projects": []}
    section, current, title = "other", None, None
    claimed = False
    pending_repos = []
    skip_title = re.compile(r"^(?:https?://|github\b|live\b|demo\b|tech(?:nologies| stack)?\s*:|"
                            r"languages\s*:|tools\s*:|frameworks\s*:|\d|jan\b|feb\b|mar\b|apr\b|may\b|jun\b|jul\b|aug\b|sep\b|oct\b|nov\b|dec\b)", re.I)
    for raw in _resume_lines(text, keep_bullets=True):
        line = re.sub(r"\s+", " ", raw).strip()
        heading = line.strip("# ").rstrip(":").strip()
        if SECTION.fullmatch(heading):
            lower = heading.lower()
            section = "project" if "project" in lower else "experience" if any(w in lower for w in ("experience", "employment", "internship")) else "other"
            current, title, claimed, pending_repos = None, None, False, []
            continue
        claim = re.sub(r"\s+", " ", BULLET.sub("", raw)).strip()
        is_claim = 20 <= len(claim) <= 300 and ACTION.match(claim)
        if section == "project":
            if line and not is_claim and not skip_title.match(line) and not BULLET_START.match(line) and len(line) <= 220:
                if title is None or claimed:
                    title = line.split("|")[0].strip(" -*•")[:120] or "Unnamed project"
                    current, claimed, pending_repos = None, False, []
            if current is None:
                pending_repos.extend("https://github.com/" + repo for repo in find_links(line)[0])
            if current is None and is_claim:
                current = {"id": f"project_{len(projects)+1}", "name": title or "Unnamed project", "repo": None, "_repos": list(dict.fromkeys(pending_repos))}
                projects.append(current)
            if current:
                for repo in find_links(line)[0]:
                    url = "https://github.com/" + repo
                    if url not in current["_repos"]:
                        current["_repos"].append(url)
            # A title URL appears before the first bullet, so keep it with its
            # title until that project's first claim creates the entry.
            if current and title:
                for repo in find_links(title)[0]:
                    url = "https://github.com/" + repo
                    if url not in current["_repos"]:
                        current["_repos"].append(url)
        if is_claim:
            identity = (section, current["id"] if current else None, claim.casefold())
            if identity not in seen:
                contexts.append({"id": f"claim_{len(contexts)+1}", "text": claim, "section": section,
                                 "project_id": current["id"] if section == "project" and current else None})
                seen.add(identity)
            claimed = True
            if len(contexts) >= limit:
                break
    for project in projects:
        candidates = project.pop("_repos")
        project["repo"] = candidates[0] if len(candidates) == 1 else None
    return {"claim_details": contexts, "projects": projects}


def claim_payload(transcript, resume, claims, **flags):
    """Build the review input: one criterion per claim, the claim text as its rubric."""
    contexts = flags.get("claim_contexts", [])
    criteria = [Criterion(id=(contexts[i].id if isinstance(contexts[i], ResumeClaim) else contexts[i]["id"]) if contexts else f"claim_{i + 1}", label=(claim[:67] + "...") if len(claim) > 70 else claim,
                          description=claim if len(claim) >= 10 else claim + " (resume claim)")
                for i, claim in enumerate(claims)]
    return ClaimReviewInput(transcript=transcript, resume=resume, criteria=criteria, **flags)
