"""Source-addressable transcript parsing and isolated, ephemeral Qdrant RAG."""

from functools import lru_cache
import math
import os
import re
from pathlib import Path
from threading import RLock

from langchain_core.documents import Document
from .models import ReviewInput, Source

from app.core.paths import ROOT
from app.core.transcripts import ROLES, parse_transcript
_lock = RLock()


def prepare(payload: ReviewInput):
    return prepare_transcript(payload.transcript, payload.resume)


def prepare_transcript(transcript, resume=""):
    sources = []
    for index, turn in enumerate(parse_transcript(transcript), 1):
        speaker = ROLES.get(turn.speaker.casefold())
        if not speaker:
            raise ValueError("Map named speakers to Candidate/Interviewer in the notebook before review")
        for offset in range(0, len(turn.text), 1200):
            sources.append(Source(
                id=f"transcript-{len(sources) + 1:03}", kind="transcript", speaker=speaker,
                start_line=turn.start_line, end_line=turn.end_line, text=turn.text[offset:offset + 1200],
                turn_id=f"turn-{index:03}", start_time=turn.start_time, end_time=turn.end_time,
            ))
    if not any(source.speaker == "Candidate" for source in sources):
        raise ValueError("At least one Candidate: answer is required")
    for offset in range(0, len(resume), 1000):
        sources.append(Source(
            id=f"resume-{offset // 1000 + 1:03}", kind="resume", speaker="Resume claim",
            start_line=resume[:offset].count("\n") + 1,
            end_line=resume[:offset + 1000].count("\n") + 1,
            text=resume[offset:offset + 1000],
        ))
    if len(sources) > 324:
        raise ValueError("Use at most 324 transcript/resume segments")
    return sources


@lru_cache(maxsize=1)
def embedder():
    from app.review.embedding import LocalEmbedder
    return LocalEmbedder(Path(os.environ.get("DEBATEBOT_EMBEDDING_CACHE", str(ROOT / ".data/models"))), offline=True)


QUESTION_CONTEXT_CHARS = 300
PER_CRITERION = 3   # Answers kept per skill after fusion.
CANDIDATES = 20     # Answers each ranker contributes before fusion.
RRF_K = 60          # Standard reciprocal rank fusion constant.
RETRIEVAL = f"hybrid: dense BGE + BM25, reciprocal rank fusion k={RRF_K}, top {PER_CRITERION} answers per criterion"
RETRIEVAL_VERSION = "hybrid-v2-bounded-expansion"
STOPWORDS = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "using", "is", "are", "was",
             "were", "it", "that", "this", "how", "what", "why", "explain", "interview", "evidence", "i", "we", "you"}


def tokens(text):
    return [w for w in re.findall(r"[a-z0-9][a-z0-9_.-]*", text.lower()) if w not in STOPWORDS]


def bm25_rank(query, texts, ids, k1=1.5, b=0.75):
    """Rank documents by BM25 word match. Only documents sharing a word are returned."""
    return [source_id for source_id, _ in bm25_scores(query, texts, ids, k1, b)]


def bm25_scores(query, texts, ids, k1=1.5, b=0.75):
    """(id, score) pairs, best first. BM25 rewards rare query words that appear in short answers."""
    docs = [tokens(t) for t in texts]
    if not docs:
        return []
    average = sum(map(len, docs)) / len(docs) or 1
    terms = set(tokens(query))
    df = {t: sum(t in d for d in docs) for t in terms}
    scores = []
    for source_id, doc in zip(ids, docs):
        score = 0.0
        for term in terms:
            count = doc.count(term)
            if count:
                idf = math.log(1 + (len(docs) - df[term] + 0.5) / (df[term] + 0.5))
                score += idf * count * (k1 + 1) / (count + k1 * (1 - b + b * len(doc) / average))
        if score > 0:
            scores.append((source_id, round(score, 3)))
    return sorted(scores, key=lambda x: -x[1])


def fuse(rankings, k=RRF_K):
    """Reciprocal rank fusion: an item high in either list rises. Ties keep dense order."""
    scores = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, 1):
            scores[item] = scores.get(item, 0.0) + 1 / (k + rank)
    order = {item: i for i, item in enumerate(rankings[0])} if rankings else {}
    return sorted(scores, key=lambda item: (-scores[item], order.get(item, len(order))))


def _with_question(sources, index):
    """Answer text prefixed with the closest earlier interviewer turn, for embedding only."""
    for previous in reversed(sources[:index]):
        if previous.speaker == "Interviewer":
            return previous.text[:QUESTION_CONTEXT_CHARS] + "\n" + sources[index].text
    return sources[index].text


def retrieve(payload, sources, encoder=None, trace=None, *, adaptive=True):
    """A new in-memory collection per invocation: no other account's vectors.

    If trace is a dict, it is filled with what each ranker found, so the report can
    show how the evidence was chosen. Scores are for display, not probabilities.
    """
    from qdrant_client import QdrantClient, models
    # Encoder reuse is serialized, like the existing local-evidence baseline.
    with _lock:
        encoder = encoder or embedder()
        # Only candidate answers are searched. Questions and resume context are
        # attached below, so embedding/indexing them would do unnecessary work.
        # Each answer is embedded together with the interviewer question before it,
        # so a terse or keyword-free answer still matches its topic. Only the
        # vector uses the question; the stored source text stays the answer alone.
        documents = [
            Document(page_content=_with_question(sources, index), metadata=source.model_dump(exclude={"text"}))
            for index, source in enumerate(sources)
            if source.kind == "transcript" and source.speaker == "Candidate"
        ]
        vectors = encoder.passages([d.page_content for d in documents])
        client = QdrantClient(":memory:")
        try:
            client.create_collection("review", vectors_config=models.VectorParams(size=encoder.dimension, distance=models.Distance.COSINE))
            client.upsert("review", points=[
                models.PointStruct(id=index, vector=vector, payload=document.metadata)
                for index, (document, vector) in enumerate(zip(documents, vectors))
            ], wait=True)
            selected = {}
            by_id = {source.id:source for source in sources}
            texts = [d.page_content for d in documents]
            ids = [d.metadata["id"] for d in documents]
            expansions = []
            for criterion in payload.criteria:
                query = f"{criterion.label}: {criterion.description}"
                context = next((c for c in getattr(payload, "claim_contexts", []) if c.id == criterion.id), None)
                project = next((p for p in getattr(payload, "projects", []) if context and p.id == context.project_id), None)
                if project:
                    query = f"{project.name}: {query}"
                # Hybrid search: meaning (dense vectors) finds paraphrases; words (BM25)
                # find exact terms like "Redis" that embeddings can rank too low.
                dense = client.query_points("review", query=encoder.query(query),
                                            limit=min(len(documents), CANDIDATES), with_payload=True).points
                words = bm25_scores(query, texts, ids)[:CANDIDATES]
                ranked = fuse([[hit.payload["id"] for hit in dense], [source_id for source_id, _ in words]])
                for source_id in ranked[:PER_CRITERION]:
                    selected[source_id] = by_id[source_id]
                # Lexical coverage and dense scores are retrieval heuristics,
                # never calibrated confidence. Expand once before any LLM call.
                terms = set(tokens(criterion.description))
                kept_words = set(tokens(" ".join(by_id[s].text for s in ranked[:PER_CRITERION])))
                coverage = len(terms & kept_words) / max(1, len(terms))
                weak = len(ranked) > PER_CRITERION and (coverage < .35 or not words)
                expanded = []
                focused = " ".join(sorted(terms - STOPWORDS))[:400]
                if adaptive and weak and focused:
                    second_dense = client.query_points("review", query=encoder.query(focused),
                        limit=min(len(documents), CANDIDATES), with_payload=True).points
                    second_words = bm25_scores(focused, [by_id[s].text for s in ids], ids)[:CANDIDATES]
                    reranked = fuse([[s for s, _ in second_words], [h.payload["id"] for h in second_dense], ranked])
                    expanded = [s for s in reranked if s not in ranked[:PER_CRITERION]][:3]
                    expansions.append((criterion.id, expanded))
                if trace is not None:
                    trace.setdefault("criteria", []).append({
                        "criterion_id": criterion.id, "query": query,
                        "dense": [{"id": hit.payload["id"], "score": round(hit.score, 3)} for hit in dense[:5]],
                        "words": [{"id": source_id, "score": score} for source_id, score in words[:5]],
                        "fused": ranked[:5], "kept": ranked[:PER_CRITERION],
                        "expansion": {"attempted": bool(adaptive and weak and focused),
                            "reason": "low lexical coverage" if weak else "initial evidence retained",
                            "lexical_coverage": round(coverage, 3), "query": focused if expanded else None,
                            "candidates": expanded, "added": []}})
            # A terse answer needs its question for interpretation. Questions
            # provide context but cannot themselves prove candidate competency.
            candidates = list(selected.values())
            # Prompt budget: 13 sources for up to 3 skills; claim checks with more criteria get up to 30.
            cap = 13 if len(payload.criteria) <= 3 else 30
            # Keep every criterion's initial shortlist before spending spare
            # slots on expansion; retain room for question/resume context.
            for criterion_id, extra in expansions:
                added = []
                for source_id in extra:
                    if source_id not in selected and len(selected) < cap - 2:
                        selected[source_id] = by_id[source_id]
                        added.append(source_id)
                if trace is not None:
                    row = next(r for r in trace["criteria"] if r["criterion_id"] == criterion_id)
                    row["kept"].extend(added)
                    row["expansion"]["added"] = added
            candidates = list(selected.values())
            positions = {source.id:i for i, source in enumerate(sources)}
            for candidate in candidates:
                for previous in reversed(sources[:positions[candidate.id]]):
                    if previous.speaker == "Interviewer":
                        if len(selected) < cap - 1:
                            selected[previous.id] = previous
                        break
            # Resume assertions remain explicitly separate, not demonstration.
            for source in sources:
                if source.kind == "resume" and len(selected) < cap:
                    selected[source.id] = source
            chosen = list(selected.values())[:cap]
            if trace is not None:
                trace.update(indexed=len(documents), embedding_model=getattr(encoder, "model_name", type(encoder).__name__),
                             added_context=[s.id for s in chosen if s.speaker != "Candidate"], method=RETRIEVAL,
                             version=RETRIEVAL_VERSION, adaptive=adaptive,
                             note="Search heuristics are not confidence probabilities; expanded evidence can still be insufficient.")
            return chosen
        finally:
            client.close()
