"""Resume claim checking: turn resume lines into checks against the interview.

Claims are resume lines or wrapped bullets, chosen by a fixed action-verb rule.
Only whitespace is joined; no model writes or rewrites a claim.
"""

import base64
import binascii
import io
import re

from pydantic import Field

from .models import Criterion, ReviewInput
from .code_evidence import find_links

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
                     r"personal projects|skills|technical skills|achievements|awards|certifications|"
                     r"publications|interests|references|summary|profile|links)\s*:?$", re.I)
CONNECTOR = re.compile(r"\b(?:with|using|for|and|a|an|the|to|of|on|in|by|from|local)$", re.I)
JOB = ("Verify resume claims. Each criterion is a verbatim claim from the candidate's resume. "
       "Decide only whether the candidate's own interview answers show that claim.")


class ClaimReviewInput(ReviewInput):
    """Same contract as a review, with up to eight claims and a fixed task description."""
    job_description: str = Field(default=JOB, min_length=20, max_length=3000)
    criteria: list[Criterion] = Field(min_length=1, max_length=MAX_CLAIMS)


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


def _resume_lines(text):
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
            yield " ".join(pending)
            pending = []
        if marked:
            pending = [BULLET.sub("", raw).strip()]
        else:
            yield raw
    if pending:
        yield " ".join(pending)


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


def claim_payload(transcript, resume, claims, **flags):
    """Build the review input: one criterion per claim, the claim text as its rubric."""
    criteria = [Criterion(id=f"claim_{i + 1}", label=(claim[:67] + "...") if len(claim) > 70 else claim,
                          description=claim if len(claim) >= 10 else claim + " (resume claim)")
                for i, claim in enumerate(claims)]
    return ClaimReviewInput(transcript=transcript, resume=resume, criteria=criteria, **flags)
