"""Bounded background analysis; PostgreSQL is both the queue and checkpoint store."""

import asyncio
import hashlib
import json
import logging
import time
from threading import Event, Thread
from uuid import uuid4
from fastapi import HTTPException

from app.core.persistence import SessionConflict, StorageUnavailable
from .checkpoints import CheckpointError, PIPELINE_VERSION
from .council import POLICY, FOLLOW_UP_TASK
from .evidence import RETRIEVAL_VERSION
from .job_storage import MAX_ATTEMPTS, new_job
from .models import ReviewerOutput, CouncilOutput, FollowUpOutput

logger = logging.getLogger(__name__)


def version(models):
    identity = [PIPELINE_VERSION, RETRIEVAL_VERSION, POLICY, FOLLOW_UP_TASK, models,
                ReviewerOutput.model_json_schema(), CouncilOutput.model_json_schema(), FollowUpOutput.model_json_schema()]
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def public_job(row, *, reused=False):
    return {**{key: row[key] for key in ("id", "status", "demo", "attempts", "cache_hits", "run_id", "message",
                "created_at", "updated_at", "expires_at", "events", "metadata")},
            "reused": reused, "cache_hit": reused and row["status"] == "complete",
            "can_retry": (row["status"] in {"failed", "partial"} or row["status"] == "complete"
                          and bool(row["checkpoint"].get("retryable_steps"))) and row["attempts"] < MAX_ATTEMPTS}


class ReviewJobs:
    def __init__(self, repository, execute, *, clock=time.time):
        self.repository, self.execute, self.clock = repository, execute, clock
        self.running = False
        self.worker_error = None
        self.last_purge = 0

    def create(self, owner, payload, metadata, demo, signature, retention):
        self.repository.purge_review_jobs(self.clock())
        identity = json.dumps([signature, payload, metadata, demo], sort_keys=True)
        fingerprint = hashlib.sha256(identity.encode()).hexdigest()
        row = new_job(str(uuid4()), owner, fingerprint, signature, payload, metadata, demo, self.clock(), retention)
        return self.repository.create_review_job(row, self.clock())

    def owned(self, identifier, owner):
        row = self.repository.get_review_job(identifier, owner)
        return row if row and row["expires_at"] > self.clock() else None

    def tick(self):
        if self.clock() - self.last_purge >= 60:
            self.repository.purge_review_jobs(self.clock())
            self.last_purge = self.clock()
        row = self.repository.claim_review_job(self.clock())
        if row is None:
            return False
        stopped = Event()
        def save(**values):
            if not self.repository.update_review_job(row["id"], row["lease_token"], self.clock(), **values):
                raise CheckpointError("Worker lease lost")
        def heartbeat():
            while not stopped.wait(20):
                try:
                    save()
                except Exception:
                    stopped.set()
        pulse = Thread(target=heartbeat, daemon=True, name="review-lease")
        pulse.start()
        events = []
        def progress(event):
            events.append(event)
            save(events=events[-64:])
        try:
            report = self.execute(row, progress, lambda data: save(checkpoint=data))
            self.repository.finish_review_job(row["id"], row["lease_token"], self.clock(), report,
                "Analysis complete" if report["status"] == "complete" else "A model step failed. Validated steps are saved for retry.")
        except Exception as error:
            # Provider/storage exception messages may contain transcript text or keys.
            logger.warning("Background review stopped (%s)", type(error).__name__)
            message = "Analysis failed. Validated steps are saved; retry checks the current configuration."
            if isinstance(error, SessionConflict):
                message = str(error)
            elif isinstance(error, HTTPException) and error.status_code == 429:
                message = "Today's live review budget is exhausted. Retry after the UTC day changes."
            try:
                self.repository.finish_review_job(row["id"], row["lease_token"], self.clock(), message=message)
            except StorageUnavailable:
                pass  # Lease expiration makes this discoverable after recovery.
        finally:
            stopped.set()
            pulse.join(timeout=1)
        return True

    async def run(self):
        self.running = True
        async def worker():
            while True:
                try:
                    worked = await asyncio.to_thread(self.tick)
                    self.worker_error = None
                except StorageUnavailable:
                    worked = False
                    self.worker_error = "Analysis storage unavailable; check database and migrations"
                await asyncio.sleep(.25 if worked else 2)
        try:
            await asyncio.gather(worker(), worker())
        finally:
            self.running = False
