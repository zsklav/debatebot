"""Resume claim checking: turn resume lines into checks against the interview.

Claims are exact lines from the resume, chosen by a fixed rule (an action verb near the
start). No model writes or rewrites a claim, so a claim can never be invented.
"""

import base64
import binascii
import io
import re

from pydantic import Field

from .models import Criterion, ReviewInput

MAX_CLAIMS = 8
MAX_FILE_BYTES = 2_000_000
ACTION = re.compile(
    r"^(built|designed|developed|implemented|led|wrote|created|optimi[sz]ed|reduced|improved|deployed|"
    r"managed|handled|integrated|automated|migrated|trained|analy[sz]ed|architected|launched|scaled|"
    r"tested|maintained|refactored|configured|containeri[sz]ed|engineered|owned|mentored|set up)\b", re.I)
BULLET = re.compile(r"^[\s•●▪◦\-\*–—·>\d.)]+")
JOB = ("Verify resume claims. Each criterion is one exact line from the candidate's resume. "
       "Decide only whether the candidate's own interview answers show that claim.")


class ClaimReviewInput(ReviewInput):
    """Same contract as a review, with up to five claims and a fixed task description."""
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
            # Clickable words like "GitHub" hide their address in a link annotation, not in the text.
            hidden = []
            for page in reader.pages[:5]:
                for annotation in page.get("/Annots") or []:
                    action = annotation.get_object().get("/A") or {}
                    uri = action.get("/URI") if hasattr(action, "get") else None
                    if isinstance(uri, str) and uri.startswith(("http://", "https://")) and uri not in text:
                        hidden.append(uri)
            if hidden:
                line = "\nLinks: " + " ".join(list(dict.fromkeys(hidden))[:6])
                text = text.replace("\r", "")[: 4000 - len(line)] + line  # Keep the links inside the 4,000 cap.
        except Exception:
            raise ValueError("The PDF could not be read")
    elif re.search(r"\.(txt|md)$", filename, re.I):
        text = data.decode("utf-8", errors="replace")
    else:
        raise ValueError("Use a PDF, TXT or MD resume")
    text = text.replace("\r", "")
    if len(text.strip()) < 30:
        raise ValueError("No text found in the resume. Scanned PDFs are not supported")
    return text[:4000]


def extract_claims(text, limit=MAX_CLAIMS * 2):
    """Resume lines that start with an action verb, after removing bullet marks. Order kept, duplicates dropped."""
    claims, seen = [], set()
    for raw in text.splitlines():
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
