"""Meaning check: warn when a real quote may not support a 'demonstrated' finding.

The exact-quote check proves the words exist. It cannot tell that "I have never
built a cache" does not show caching skill. This check reads the whole Candidate
sentence around each quote and flags doubt words. It never rejects or changes a
finding: it only adds a warning for the human reviewer. It is a word rule, not a
model, so it can miss paraphrases and can flag harmless sentences.
"""

import re

SIGNALS = (
    ("negation", re.compile(r"\b(never|not|no longer|didn't|did not|don't|haven't|have not|wasn't|cannot|can't)\b", re.I)),
    ("someone_else", re.compile(r"\b(teammate|colleague|another team|someone else|a senior|they built|he built|she built)\b", re.I)),
    ("plan_or_guess", re.compile(r"\b(plan(?:ned)? to|we planned|would|might|i think|probably|not sure|maybe)\b", re.I)),
    ("copied", re.compile(r"\b(copied|from the internet|tutorial)\b", re.I)),
)


def sentence_around(text, quote):
    """The full sentence(s) that contain the quote, so nearby words like 'never' are seen."""
    start = text.find(quote)
    if start < 0:
        return quote
    left = max(text.rfind(mark, 0, start) for mark in ".!?\n") + 1
    ends = [i for i in (text.find(mark, start + len(quote)) for mark in ".!?\n") if i >= 0]
    return text[left:(min(ends) + 1) if ends else len(text)].strip()


def meaning_flags(findings, sources):
    """Warnings for 'demonstrated' findings whose quoted sentence contains doubt words."""
    by_id = {source.id: source for source in sources}
    flags = []
    for finding in findings or []:
        if finding.get("status") != "demonstrated":
            continue
        for citation in finding.get("evidence", []):
            source = by_id.get(citation["source_id"])
            if source is None:
                continue
            sentence = sentence_around(source.text, citation["quote"])
            reasons = [name for name, pattern in SIGNALS if pattern.search(sentence)]
            if reasons:
                flags.append({"criterion_id": finding["criterion_id"], "source_id": citation["source_id"],
                              "quote": citation["quote"], "sentence": sentence, "reasons": reasons})
    return flags
