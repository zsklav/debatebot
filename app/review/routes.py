"""Account-scoped review endpoints. Demo outputs never masquerade as live models."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from queue import Queue
import asyncio
from threading import Lock, Thread
from typing import Literal
from uuid import UUID, uuid4
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.core.cache import AnalysisCache
from .models import ReviewInput
from .claims import MAX_CLAIMS
from .evidence import prepare
from .providers import configuration, ModelAdapter, ReviewConfigurationError
from .council import evaluate
from .feedback import ReviewFeedback, feedback_summary
from .jobs import ReviewJobs, public_job, version
from .job_storage import QueueFull
from .quality import summarize
from .claim_context import ResumeClaim, Project, code_counts, saved_code
from .scoped_code import check_projects
from app.core.persistence import SessionConflict
from . import claims, code_evidence, demo


KIND = "post_interview_review"


class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    criterion_id: str = Field(min_length=1, max_length=32)
    status: Literal["demonstrated", "needs_verification", "not_assessed"]
    reason: str = Field(min_length=10, max_length=500)


class ResumeFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filename: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(min_length=4, max_length=2_700_000)  # About 2 MB after decoding.


class ClaimRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    transcript: str = Field(min_length=30, max_length=60000)
    resume: str = Field(default="", max_length=4000)
    claims: list[str] = Field(min_length=1, max_length=claims.MAX_CLAIMS)
    consent_to_external_processing: bool = False
    claim_contexts: list[ResumeClaim] = Field(default_factory=list, max_length=MAX_CLAIMS)
    projects: list[Project] = Field(default_factory=list, max_length=16)


class ResumeText(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resume: str = Field(max_length=4000)


class CodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    repos: list[str] = Field(default_factory=list, max_length=3)
    links: list[str] = Field(default_factory=list, max_length=3)
    claims: list[str] = Field(min_length=1, max_length=claims.MAX_CLAIMS)
    claim_contexts: list[ResumeClaim] = Field(default_factory=list, max_length=MAX_CLAIMS)
    projects: list[Project] = Field(default_factory=list, max_length=16)


class CodeMatch(BaseModel):
    model_config = ConfigDict(extra="ignore")
    claim: str = Field(max_length=300)
    status: Literal["in_code", "partial", "readme_only", "not_found", "not_checked"]
    claim_id: str | None = Field(default=None, max_length=40)
    checked: bool | None = None
    section: Literal["experience", "project", "other"] | None = None
    project_id: str | None = Field(default=None, max_length=40)
    repo: str | None = Field(default=None, max_length=250)
    reason: str | None = Field(default=None, max_length=200)
    file: str | None = Field(default=None, max_length=300)
    line_number: int | None = None
    line: str | None = Field(default=None, max_length=200)


class SampleCodeRequest(CodeRequest):
    claims: list[str] = Field(default_factory=list, max_length=MAX_CLAIMS)


class CodeSaved(BaseModel):
    model_config = ConfigDict(extra="ignore")
    repos: list[dict] = Field(default_factory=list, max_length=3)
    claims: list[CodeMatch] = Field(default_factory=list, max_length=MAX_CLAIMS)
    links: list[dict] = Field(default_factory=list, max_length=3)
    demo: bool = False
    scope_version: int | None = None


class SaveCheck(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    run_id: str = Field(min_length=1, max_length=64)
    candidate_name: str = Field(min_length=1, max_length=80)
    code: CodeSaved | None = None


class JobMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    candidate_name: str = Field(default="Unnamed candidate", min_length=1, max_length=80)
    code: CodeSaved | None = None
    claim_contexts: list[ResumeClaim] = Field(default_factory=list, max_length=MAX_CLAIMS)
    projects: list[Project] = Field(default_factory=list, max_length=16)


class ClaimJobRequest(ClaimRequest, JobMetadata):
    pass


def retention_days():
    """CLAIM_RETENTION_DAYS: how long saved checks are kept (1-365, default 30)."""
    value = os.environ.get("CLAIM_RETENTION_DAYS", "30").strip()
    return int(value) if value.isdigit() and 1 <= int(value) <= 365 else 30


class PartialReview(RuntimeError):
    def __init__(self, report):
        self.report = report


def daily_limit():
    """POST_REVIEW_DAILY_LIMIT: live reviews per UTC day for this process. 0 means no cap."""
    value = os.environ.get("POST_REVIEW_DAILY_LIMIT", "0").strip()
    if not value.isdigit() or int(value) > 1000:
        raise ReviewConfigurationError("POST_REVIEW_DAILY_LIMIT must be a whole number from 0 to 1000")
    return int(value)


class DailyBudget:
    """Counts live reviews per UTC day. Process memory only: a restart resets the count."""

    def __init__(self, clock=lambda: datetime.now(timezone.utc).date()):
        self.clock, self.lock = clock, Lock()
        self.day, self.used = None, 0

    def _roll(self):
        today = self.clock()
        if today != self.day:
            self.day, self.used = today, 0

    def remaining(self, limit):
        with self.lock:
            self._roll()
            return None if limit == 0 else max(0, limit - self.used)

    def take(self, limit):
        with self.lock:
            self._roll()
            if limit and self.used >= limit:
                return False
            self.used += 1
            return True


def build_router(repository, require_user):
    routes = APIRouter(prefix="/api/reviews", tags=["post-interview review"])
    cache = AnalysisCache(max_entries=16, ttl=600)
    budget = DailyBudget()

    @routes.get("/configuration")
    def settings(owner=Depends(require_user)):
        try:
            models = [r.public() for r in configuration()]
            limit = daily_limit()
            return {"configured":True, "models":models, "max_model_requests":4,
                    "daily_limit":limit, "daily_remaining":budget.remaining(limit)}
        except ReviewConfigurationError as error:
            return {"configured":False, "models":[], "detail":str(error), "max_model_requests":4}

    @routes.post("/prepare")
    def prepare_review(payload: ReviewInput, owner=Depends(require_user)):
        try:
            return {"sources":[source.model_dump() for source in prepare(payload)],
                    "model_requests":0, "scope":"Local normalization only; no assessment made."}
        except ValueError as error:
            raise HTTPException(422, str(error))

    def execute(payload, owner, scripted, script=demo.ScriptedAdapter, on_event=None, *, durable=None, on_checkpoint=None):
        if payload.notebook_id:
            notebook = repository.get_notebook(payload.notebook_id, owner_id=owner)
            if notebook is None:
                raise HTTPException(404, "Notebook not found")
            if payload.transcript != notebook["document"]["transcript"]:
                raise HTTPException(422, "Linked reviews must use the notebook's original normalized transcript")
        try:
            prepare(payload)  # Invalid transcripts fail before any model request.
        except ValueError as error:
            raise HTTPException(422, str(error))
        if not scripted and not payload.consent_to_external_processing:
            raise HTTPException(400, "Confirm authorization to process this transcript with the configured external model services")
        if not scripted and not payload.evidence_confirmed:
            raise HTTPException(400, "Review the normalized source preview before requesting model assessment")
        try:
            specs = None if scripted else configuration()
            limit = 0 if scripted else daily_limit()
        except ReviewConfigurationError as error:
            raise HTTPException(503, str(error))
        identity = json.dumps({"payload":payload.model_dump(), "models":[s.public() for s in specs] if specs else "scripted-v1"}, sort_keys=True)
        key = (owner, hashlib.sha256(identity.encode()).hexdigest())
        def compute():
            # Only new live runs spend the budget; cached repeats and the sample are free.
            if not scripted and not budget.take(limit):
                raise HTTPException(429, "Today's live review limit for this deployment is used up. Try the sample, or come back tomorrow.")
            # Fourth adapter: the judge's model writes follow-up questions, with its own
            # one-request budget. It is called only when a skill needs verification.
            adapters = ([script(role) for role in ("a", "b", "judge", "followup")] if scripted
                        else [ModelAdapter(s) for s in specs] + [ModelAdapter(specs[2])])
            try:
                options = {"checkpoint": durable["checkpoint"], "on_checkpoint": on_checkpoint} if durable else {}
                report = evaluate(payload, adapters, demo=scripted, on_event=on_event, **options)
            except (OSError, RuntimeError, ValueError, ImportError):
                raise HTTPException(503, "Local review retrieval is unavailable. Install retrieval dependencies and cache the embedding model first.")
            run_id = durable["id"] if durable else str(uuid4())
            report.update(run_id=run_id, storage=repository.mode)
            if getattr(payload, "claim_contexts", None):
                report.update(claim_contexts=[c.model_dump() for c in payload.claim_contexts],
                              projects=[p.model_dump() for p in payload.projects])
            if payload.notebook_id:
                report.update(notebook_id=payload.notebook_id, notebook_source_hash=notebook["document"]["source_hash"])
            # Only store the transcript/profile in the already owner-scoped run.
            if durable:
                return report  # Worker finalizes run + job atomically under its lease.
            repository.save_run(run_id, "post_interview_review", payload.transcript, report, owner_id=owner)
            if report["status"] == "partial":
                raise PartialReview(report)  # Saved, but not cached as a successful assessment.
            return report
        try:
            return compute() if durable else cache.run(key, compute)
        except PartialReview as partial:
            return partial.report

    @routes.post("/run")
    def run_review(payload: ReviewInput, owner=Depends(require_user)):
        return execute(payload, owner, False)

    @routes.post("/demo")
    def sample_review(owner=Depends(require_user)):
        return execute(demo.payload(), owner, True)

    # Resume claim checker: the same review graph, with resume lines as the criteria.

    @routes.post("/claims/extract")
    def extract(body: ResumeFile, owner=Depends(require_user)):
        """Read the resume and list candidate claims. Local only: no model call."""
        try:
            text = claims.resume_text(body.filename, body.content_base64)
        except ValueError as error:
            raise HTTPException(422, str(error))
        return {"resume": text, "claims": claims.extract_claims(text), "max_claims": claims.MAX_CLAIMS,
                **claims.extract_context(text)}

    def claim_input(body):
        try:
            payload = claims.claim_payload(body.transcript, body.resume, body.claims,
                                           claim_contexts=body.claim_contexts, projects=body.projects,
                                           consent_to_external_processing=body.consent_to_external_processing,
                                           evidence_confirmed=True)
        except ValueError as error:
            raise HTTPException(422, str(error).splitlines()[0][:200])
        if not payload.consent_to_external_processing:
            raise HTTPException(400, "Confirm sending the transcript to the configured model services")
        return payload

    def signature(scripted):
        return version("claim-demo-v1" if scripted else [s.public() for s in configuration()])

    def run_job(row, progress, checkpoint):
        if row["version"] != signature(row["demo"]):
            raise SessionConflict("Model or pipeline configuration changed. Start a new check to use the new configuration.")
        payload = claims.ClaimReviewInput.model_validate(row["payload"])
        return execute(payload, row["owner_id"], row["demo"], script=demo.ClaimScriptAdapter,
                       on_event=progress, durable=row, on_checkpoint=checkpoint)

    jobs = ReviewJobs(repository, run_job)
    routes.review_jobs = jobs

    def submit_job(payload, metadata, owner, scripted):
        try:
            prepare(payload)
            snapshot = signature(scripted)
        except ValueError as error:
            raise HTTPException(503 if isinstance(error, ReviewConfigurationError) else 422, str(error))
        try:
            row, reused = jobs.create(owner, payload.model_dump(), metadata.model_dump(), scripted, snapshot,
                                      retention_days() * 86400)
        except QueueFull as error:
            raise HTTPException(429, str(error))
        return public_job(row, reused=reused)

    @routes.post("/claims/jobs", status_code=202)
    def submit_claim_job(body: ClaimJobRequest, owner=Depends(require_user)):
        return submit_job(claim_input(body), JobMetadata(candidate_name=body.candidate_name, code=body.code,
            claim_contexts=body.claim_contexts, projects=body.projects), owner, False)

    @routes.post("/claims/jobs/demo", status_code=202)
    def submit_demo_job(body: JobMetadata, owner=Depends(require_user)):
        payload = demo.claim_payload()
        if body.claim_contexts:
            original = {
                c["id"]: c["text"] for c in claims.extract_context(demo.CLAIM_RESUME)["claim_details"]}
            if any(original.get(c.id) != c.text for c in body.claim_contexts):
                raise HTTPException(422, "Sample claims must come from the sample resume")
            payload = claims.claim_payload(demo.CLAIM_TRANSCRIPT, demo.CLAIM_RESUME,
                [c.text for c in body.claim_contexts], claim_contexts=body.claim_contexts, projects=body.projects)
        return submit_job(payload, body, owner, True)

    @routes.get("/claims/jobs")
    def recent_jobs(owner=Depends(require_user)):
        return {"jobs": [public_job(row) for row in repository.list_review_jobs(owner, jobs.clock(), limit=20)],
                "storage": repository.mode, "worker_running": jobs.running}

    @routes.get("/claims/quality")
    def quality(owner=Depends(require_user)):
        rows = repository.list_review_jobs(owner, jobs.clock())
        result = {}
        for name, scripted in (("live", False), ("sample", True)):
            group = [row for row in rows if row["demo"] == scripted]
            reports = [record["result"] for row in group if row["run_id"]
                       and (record := repository.get_run(row["run_id"], owner_id=owner))]
            result[name] = summarize(group, reports)
        return result

    @routes.get("/claims/jobs/{job_id}")
    def job_status(job_id: UUID, owner=Depends(require_user)):
        row = jobs.owned(str(job_id), owner)
        if not row:
            raise HTTPException(404, "Analysis not found")
        return public_job(row)

    @routes.get("/claims/jobs/{job_id}/events")
    async def job_events(job_id: UUID, owner=Depends(require_user)):
        if not await asyncio.to_thread(jobs.owned, str(job_id), owner):
            raise HTTPException(404, "Analysis not found")
        async def events():
            previous = None
            # Short reconnectable streams avoid tying up an HTTP connection forever.
            for _ in range(60):
                row = await asyncio.to_thread(jobs.owned, str(job_id), owner)
                if not row:
                    yield 'event: gone\ndata: {}\n\n'
                    return
                data = public_job(row)
                current = json.dumps(data)
                if current != previous:
                    yield f"event: progress\ndata: {current}\n\n"
                    previous = current
                else:
                    yield ': heartbeat\n\n'
                if row["status"] not in {"queued", "running"}:
                    return
                await asyncio.sleep(1)
        return StreamingResponse(events(), media_type="text/event-stream",
            headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"})

    @routes.post("/claims/jobs/{job_id}/retry", status_code=202)
    def retry_job(job_id: UUID, owner=Depends(require_user)):
        row = jobs.owned(str(job_id), owner)
        if not row:
            raise HTTPException(404, "Analysis not found")
        if row["version"] != signature(row["demo"]):
            raise HTTPException(409, "Model or pipeline configuration changed. Start a new check.")
        try:
            updated = repository.action_review_job(str(job_id), owner, "retry", jobs.clock())
        except QueueFull as error:
            raise HTTPException(429, str(error))
        except SessionConflict as error:
            raise HTTPException(409, str(error))
        if not updated:
            raise HTTPException(404, "Analysis not found")
        return public_job(updated)

    @routes.post("/claims/jobs/{job_id}/cancel")
    def cancel_job(job_id: UUID, owner=Depends(require_user)):
        try:
            row = repository.action_review_job(str(job_id), owner, "cancel", jobs.clock())
        except SessionConflict as error:
            raise HTTPException(409, str(error))
        if not row:
            raise HTTPException(404, "Analysis not found")
        return public_job(row)

    def stream(work):
        """NDJSON progress: one {"type":"step"} line per graph step as it happens, then the result.

        The review runs in a worker thread; this generator forwards its events as they
        arrive. Errors become an {"type":"error"} line, because the 200 status is already sent.
        """
        events = Queue()
        def target():
            try:
                events.put({"type": "result", "report": work(lambda event: events.put({"type": "step", **event}))})
            except HTTPException as error:
                events.put({"type": "error", "status": error.status_code, "detail": error.detail})
            except Exception:
                events.put({"type": "error", "status": 500, "detail": "The review failed. Try again."})
            finally:
                events.put(None)
        Thread(target=target, daemon=True).start()
        def lines():
            while (item := events.get()) is not None:
                yield json.dumps(item) + "\n"
        return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no"})

    @routes.post("/claims/check")
    def check_claims(body: ClaimRequest, owner=Depends(require_user)):
        return execute(claim_input(body), owner, False)

    @routes.post("/claims/check/stream")
    def check_claims_stream(body: ClaimRequest, owner=Depends(require_user)):
        payload = claim_input(body)  # Bad input fails with a normal status before streaming starts.
        return stream(lambda on_event: execute(payload, owner, False, on_event=on_event))

    @routes.post("/claims/demo")
    def claims_sample(owner=Depends(require_user)):
        return execute(demo.claim_payload(), owner, True, script=demo.ClaimScriptAdapter)

    @routes.post("/claims/demo/stream")
    def claims_sample_stream(owner=Depends(require_user)):
        return stream(lambda on_event: execute(demo.claim_payload(), owner, True, script=demo.ClaimScriptAdapter, on_event=on_event))

    @routes.get("/claims/sample")
    def claims_sample_files(owner=Depends(require_user)):
        return {"resume": demo.CLAIM_RESUME, "transcript": demo.CLAIM_TRANSCRIPT}

    @routes.post("/claims/links")
    def claim_links(body: ResumeText, owner=Depends(require_user)):
        """GitHub repositories and other links written in the resume. Local only."""
        repos, links = code_evidence.find_links(body.resume)
        return {"repos": [f"https://github.com/{r}" for r in repos], "links": links}

    @routes.post("/claims/code")
    def claim_code(body: CodeRequest, owner=Depends(require_user)):
        """Search public GitHub repositories for each claim's key terms, and check demo links open. No model call."""
        try:
            result = check_projects(body.claims, body.claim_contexts, body.projects)
        except ValueError as error:
            raise HTTPException(422, str(error))
        return {**result, "links": [code_evidence.check_link(url) for url in body.links]}

    @routes.post("/claims/code/sample")
    def claim_code_sample(body: SampleCodeRequest | None = None, owner=Depends(require_user)):
        parsed = claims.extract_context(demo.CLAIM_RESUME)
        contexts = [ResumeClaim.model_validate(c) for c in parsed["claim_details"]]
        projects = [Project.model_validate(p) for p in parsed["projects"]]
        if body and body.claim_contexts:
            originals = {c.id: c.text for c in contexts}
            if any(originals.get(c.id) != c.text for c in body.claim_contexts):
                raise HTTPException(422, "Sample claims must come from the sample resume")
            contexts, projects = body.claim_contexts, body.projects
            if body.claims and body.claims != [c.text for c in contexts]:
                raise HTTPException(422, "Claim context must match the selected sample claims")
        def sample_repo(name):
            if name.casefold() != demo.SAMPLE_REPO["name"].casefold():
                raise ValueError("Only the synthetic sample repository is available in sample mode")
            return {**demo.SAMPLE_REPO, "files_scanned": len(demo.SAMPLE_FILES)}, demo.SAMPLE_FILES
        try:
            result = check_projects([c.text for c in contexts], contexts, projects, fetch=sample_repo)
        except ValueError as error:
            raise HTTPException(422, str(error))
        return {**result, "links": demo.SAMPLE_LINKS, "demo": True}

    # Saved claim checks: one record per check, grouped by candidate, deleted after the retention period.

    @routes.post("/claims/save")
    def save_check(body: SaveCheck, owner=Depends(require_user)):
        record = repository.get_run(body.run_id, owner_id=owner)
        if not record or record["kind"] != KIND:
            raise HTTPException(404, "Report not found")
        report = record["result"]
        claim_texts = [c["description"] for c in report["criteria"]]
        findings = (report.get("final") or {}).get("findings", [])
        code = saved_code(body.code.model_dump() if body.code else None, report)
        score = code_counts(code, claim_texts)
        now = datetime.now(timezone.utc)
        check = {"id": str(uuid4()), "run_id": body.run_id, "transcript": record["input_text"],
                 "resume_text": "\n".join(s["text"] for s in report["sources"] if s["kind"] == "resume"),
                 "claims": claim_texts, "code": code, "demo": bool(report.get("demo")),
                 "interview_backed": sum(f["status"] == "demonstrated" for f in findings), "interview_total": len(claim_texts),
                 "code_found": score["found"] if score is not None else None,
                 "code_total": score["total"] if score is not None else None,
                 "expires_at": now + timedelta(days=retention_days())}
        return repository.save_claim_check(check, body.candidate_name, owner)

    @routes.get("/claims/history")
    def history(owner=Depends(require_user)):
        return {"checks": repository.list_claim_checks(owner, datetime.now(timezone.utc)), "retention_days": retention_days()}

    @routes.get("/claims/history/{check_id}")
    def open_check(check_id: UUID, owner=Depends(require_user)):
        check = repository.get_claim_check(str(check_id), owner, datetime.now(timezone.utc))
        record = check and repository.get_run(check["run_id"], owner_id=owner)
        if not check or not record:
            raise HTTPException(404, "Check not found")
        return {"check": check, "report": record["result"]}

    @routes.delete("/claims/history/{check_id}")
    def delete_check(check_id: UUID, owner=Depends(require_user)):
        run_id = repository.delete_claim_check(str(check_id), owner)
        if run_id is None:
            raise HTTPException(404, "Check not found")
        repository.delete_run(run_id, KIND, owner_id=owner)  # The report goes with it.
        repository.delete_review_jobs_for_run(run_id, owner)
        cache.discard(lambda result: result.get("run_id") == run_id)
        return {"deleted": str(check_id)}

    @routes.get("/feedback")
    def feedback_export(owner=Depends(require_user)):
        return feedback_summary(repository.list_review_feedback(KIND, owner_id=owner))

    @routes.post("/{run_id}/feedback")
    def save_feedback(run_id: str, payload: ReviewFeedback, owner=Depends(require_user)):
        feedback = {**payload.model_dump(), "updated_at": datetime.now(timezone.utc).isoformat()}
        updated = repository.save_review_feedback(run_id, KIND, feedback, owner_id=owner)
        if updated is None:
            raise HTTPException(404, "Review not found")
        cache.replace(lambda result: result.get("run_id") == run_id, updated)
        return feedback

    @routes.get("/{run_id}")
    def reopen(run_id: str, owner=Depends(require_user)):
        record = repository.get_run(run_id, owner_id=owner)
        if not record or record["kind"] != KIND:
            raise HTTPException(404, "Review not found")
        return record["result"]

    @routes.post("/{run_id}/corrections")
    def correct(run_id: str, payload: Correction, owner=Depends(require_user)):
        """A person records their own decision. The AI findings stay unchanged beside it."""
        record = repository.get_run(run_id, owner_id=owner)
        if not record or record["kind"] != KIND:
            raise HTTPException(404, "Review not found")
        report = record["result"]
        if payload.criterion_id not in {c["id"] for c in report["criteria"]}:
            raise HTTPException(422, "Unknown criterion for this review")
        final = {f["criterion_id"]: f["status"] for f in (report.get("final") or {}).get("findings", [])}
        correction = {"criterion_id": payload.criterion_id, "ai_status": final.get(payload.criterion_id),
                      "human_status": payload.status, "reason": payload.reason, "by": owner,
                      "at": datetime.now(timezone.utc).isoformat()}
        updated = repository.add_correction(run_id, KIND, correction, owner_id=owner)
        if updated is None:
            raise HTTPException(404, "Review not found")
        cache.replace(lambda result: result.get("run_id") == run_id, updated)  # Reruns show the correction.
        return updated

    @routes.delete("/{run_id}")
    def delete(run_id: str, owner=Depends(require_user)):
        if not repository.delete_run(run_id, KIND, owner_id=owner):
            raise HTTPException(404, "Review not found")
        repository.delete_review_jobs_for_run(run_id, owner)
        cache.discard(lambda result: result.get("run_id") == run_id)  # No copy survives in memory.
        return {"deleted": run_id}

    return routes
