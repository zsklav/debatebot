"""Atomic queue admission, leased workers and fenced report finalization."""

from copy import deepcopy
from uuid import uuid4

from app.core.persistence import SessionConflict, jsonb

ACTIVE = {"queued", "running"}
MAX_ATTEMPTS = 3
LEASE_SECONDS = 120
CACHE_SECONDS = 600


class QueueFull(SessionConflict):
    pass


def new_job(identifier, owner, fingerprint, version, payload, metadata, demo, now, retention):
    return dict(id=identifier, owner_id=owner, fingerprint=fingerprint, version=version,
                payload=deepcopy(payload), metadata=deepcopy(metadata), demo=demo, status="queued",
                checkpoint={}, events=[], attempts=0, cache_hits=0, run_id=None, message="Queued",
                lease_token=None, lease_until=0, created_at=now, updated_at=now, expires_at=now + retention)


def clean(row):
    if row is None:
        return None
    result = deepcopy(row)
    result["id"] = str(result["id"])
    return result


def reusable(row, now, report_exists):
    return row["expires_at"] > now and (row["status"] in ACTIVE
        or row["status"] in {"partial", "failed"} and row["attempts"] < MAX_ATTEMPTS
        or row["status"] == "complete" and row["updated_at"] + CACHE_SECONDS > now and report_exists)


class MemoryReviewJobs:
    def create_review_job(self, row, now):
        with self.lock:
            for old in sorted(self.review_jobs.values(), key=lambda r: r["created_at"], reverse=True):
                if (old["owner_id"], old["fingerprint"]) == (row["owner_id"], row["fingerprint"]):
                    report = self.runs.get(old["run_id"])
                    if reusable(old, now, report is not None):
                        if old["status"] == "complete":
                            old["cache_hits"] += 1
                        return clean(old), True
            active = [r for r in self.review_jobs.values() if r["status"] in ACTIVE and r["expires_at"] > now]
            if len(active) >= 32 or sum(r["owner_id"] == row["owner_id"] for r in active) >= 3:
                raise QueueFull("Analysis queue is full. Wait for an existing check to finish.")
            self.review_jobs[row["id"]] = deepcopy(row)
            return clean(row), False

    def get_review_job(self, identifier, owner):
        with self.lock:
            row = self.review_jobs.get(identifier)
            return clean(row) if row and row["owner_id"] == owner else None

    def list_review_jobs(self, owner, now, limit=100):
        with self.lock:
            return [clean(r) for r in sorted(self.review_jobs.values(), key=lambda r: r["created_at"], reverse=True)
                    if r["owner_id"] == owner and r["expires_at"] > now][:limit]

    def claim_review_job(self, now):
        with self.lock:
            for row in sorted(self.review_jobs.values(), key=lambda r: r["created_at"]):
                if row["status"] in ACTIVE and row["expires_at"] > now and row["lease_until"] <= now:
                    if row["attempts"] >= MAX_ATTEMPTS or row["checkpoint"].get("pending"):
                        row.update(status="failed", message="Worker interrupted during a possible model call. Explicit retry required.",
                                   lease_token=None, lease_until=0, updated_at=now)
                        continue
                    row.update(status="running", attempts=row["attempts"] + 1, lease_token=str(uuid4()),
                               lease_until=now + LEASE_SECONDS, updated_at=now, message="Analysis running")
                    return clean(row)
            return None

    def update_review_job(self, identifier, token, now, **values):
        with self.lock:
            row = self.review_jobs.get(identifier)
            if not row or row["status"] != "running" or row["lease_token"] != token or row["lease_until"] <= now:
                return False
            row.update(deepcopy(values), updated_at=now, lease_until=now + LEASE_SECONDS)
            return True

    def finish_review_job(self, identifier, token, now, report=None, message="Analysis failed"):
        with self.lock:
            row = self.review_jobs.get(identifier)
            if not row or not self.update_review_job(identifier, token, now):
                return False
            if report:
                previous = self.runs.get(identifier, {}).get("result", {})
                report = {**report, **{k: previous[k] for k in ("corrections", "feedback") if k in previous}}
                self.save_run(identifier, "post_interview_review", row["payload"]["transcript"], report, owner_id=row["owner_id"])
            row.update(status=report["status"] if report else "failed", run_id=identifier if report else row["run_id"],
                       message=message, lease_until=0, lease_token=None)
            return True

    def action_review_job(self, identifier, owner, action, now):
        with self.lock:
            row = self.review_jobs.get(identifier)
            if not row or row["owner_id"] != owner or row["expires_at"] <= now:
                return None
            if action == "retry":
                retryable = row["status"] in {"partial", "failed"} or row["status"] == "complete" and row["checkpoint"].get("retryable_steps")
                if not retryable or row["attempts"] >= MAX_ATTEMPTS:
                    raise SessionConflict("Only failed or partial checks with fewer than three attempts can be retried")
                active = [r for r in self.review_jobs.values() if r["status"] in ACTIVE and r["expires_at"] > now]
                if len(active) >= 32 or sum(r["owner_id"] == owner for r in active) >= 3:
                    raise QueueFull("Analysis queue is full")
                row["checkpoint"].setdefault("uncertain_dispatches", []).extend(row["checkpoint"].get("pending", {}))
                row["checkpoint"]["pending"] = {}
                row.update(status="queued", events=[], message="Retry queued; validated steps will be reused")
            else:
                if row["status"] not in ACTIVE:
                    raise SessionConflict("Only an active check can be cancelled")
                row.update(status="cancelled", message="Cancelled")
            row.update(updated_at=now, lease_until=0, lease_token=None)
            return clean(row)

    def purge_review_jobs(self, now):
        with self.lock:
            for identifier in [i for i, r in self.review_jobs.items() if r["expires_at"] <= now]:
                row = self.review_jobs.pop(identifier)
                self.runs.pop(row["run_id"], None)

    def delete_review_jobs_for_run(self, run_id, owner):
        with self.lock:
            for identifier in [i for i, r in self.review_jobs.items() if r["owner_id"] == owner and r["run_id"] == run_id]:
                del self.review_jobs[identifier]


class PostgresReviewJobs:
    def create_review_job(self, row, now):
        def work(conn):
            # One short admission lock enforces deduplication and global capacity
            # across API replicas. No model work occurs inside a transaction.
            conn.execute("SELECT pg_advisory_xact_lock(81234717)")
            old = conn.execute("SELECT j.*, EXISTS(SELECT 1 FROM analysis_runs r WHERE r.id=j.run_id "
                "AND r.owner_id IS NOT DISTINCT FROM j.owner_id) AS report_exists FROM review_jobs j "
                "WHERE j.owner_id IS NOT DISTINCT FROM %s AND fingerprint=%s AND expires_at>%s "
                "ORDER BY created_at DESC LIMIT 1 FOR UPDATE OF j", (row["owner_id"], row["fingerprint"], now)).fetchone()
            if old and reusable(old, now, old.pop("report_exists")):
                if old["status"] == "complete":
                    conn.execute("UPDATE review_jobs SET cache_hits=cache_hits+1 WHERE id=%s", (old["id"],))
                    old["cache_hits"] += 1
                return clean(old), True
            counts = conn.execute("SELECT count(*) AS total, count(*) FILTER (WHERE owner_id IS NOT DISTINCT FROM %s) AS owned "
                "FROM review_jobs WHERE status IN ('queued','running') AND expires_at>%s", (row["owner_id"], now)).fetchone()
            if counts["total"] >= 32 or counts["owned"] >= 3:
                raise QueueFull("Analysis queue is full. Wait for an existing check to finish.")
            conn.execute("INSERT INTO review_jobs(id,owner_id,fingerprint,version,payload,metadata,demo,status,created_at,updated_at,expires_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,'queued',%s,%s,%s)",
                (row["id"], row["owner_id"], row["fingerprint"], row["version"], jsonb(row["payload"]), jsonb(row["metadata"]),
                 row["demo"], now, now, row["expires_at"]))
            return clean(row), False
        return self._execute(work)

    def get_review_job(self, identifier, owner):
        return clean(self._execute(lambda c: c.execute("SELECT * FROM review_jobs WHERE id=%s AND owner_id IS NOT DISTINCT FROM %s",
                                                     (identifier, owner)).fetchone()))

    def list_review_jobs(self, owner, now, limit=100):
        return [clean(r) for r in self._execute(lambda c: c.execute("SELECT * FROM review_jobs WHERE owner_id IS NOT DISTINCT FROM %s "
            "AND expires_at>%s ORDER BY created_at DESC LIMIT %s", (owner, now, limit)).fetchall())]

    def claim_review_job(self, now):
        def work(c):
            c.execute("UPDATE review_jobs SET status='failed',lease_token=NULL,lease_until=0,updated_at=%s,"
                "message='Worker interrupted during a possible model call. Explicit retry required.' "
                "WHERE status IN ('queued','running') AND lease_until<=%s AND "
                "(attempts>=3 OR checkpoint->'pending' IS NOT NULL AND checkpoint->'pending'<>'{}'::jsonb)", (now, now))
            row = c.execute("SELECT id FROM review_jobs WHERE status IN ('queued','running') AND lease_until<=%s "
                "AND expires_at>%s ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED", (now, now)).fetchone()
            if not row:
                return None
            return clean(c.execute("UPDATE review_jobs SET status='running',attempts=attempts+1,lease_token=%s,lease_until=%s,"
                "updated_at=%s,message='Analysis running' WHERE id=%s RETURNING *", (str(uuid4()), now+LEASE_SECONDS, now, row["id"])).fetchone())
        return self._execute(work)

    def update_review_job(self, identifier, token, now, **values):
        allowed = {"checkpoint", "events"}
        if not set(values) <= allowed:
            raise ValueError("Unsupported job update")
        assignments = ",".join(f"{key}=%s" for key in values)
        return self._execute(lambda c: c.execute("UPDATE review_jobs SET " + (assignments + "," if assignments else "") +
            "updated_at=%s,lease_until=%s WHERE id=%s AND lease_token=%s AND status='running' AND lease_until>%s",
            (*[jsonb(value) for value in values.values()], now, now+LEASE_SECONDS, identifier, token, now)).rowcount == 1)

    def finish_review_job(self, identifier, token, now, report=None, message="Analysis failed"):
        def work(c):
            row = c.execute("SELECT * FROM review_jobs WHERE id=%s AND lease_token=%s AND status='running' AND lease_until>%s FOR UPDATE",
                            (identifier, token, now)).fetchone()
            if not row:
                return False
            if report:
                c.execute("INSERT INTO analysis_runs(id,kind,input_text,result,owner_id) VALUES (%s,%s,%s,%s,%s) "
                    "ON CONFLICT(id) DO UPDATE SET result=excluded.result || "
                    "(SELECT COALESCE(jsonb_object_agg(key,value),'{}'::jsonb) FROM jsonb_each(analysis_runs.result) "
                    "WHERE key IN ('corrections','feedback'))", (identifier, 'post_interview_review',
                     row["payload"]["transcript"], jsonb(report), row["owner_id"]))
            c.execute("UPDATE review_jobs SET status=%s,run_id=COALESCE(%s,run_id),message=%s,lease_token=NULL,lease_until=0,updated_at=%s "
                "WHERE id=%s", (report["status"] if report else "failed", identifier if report else None, message, now, identifier))
            return True
        return self._execute(work)

    def action_review_job(self, identifier, owner, action, now):
        def work(c):
            c.execute("SELECT pg_advisory_xact_lock(81234717)")
            row = c.execute("SELECT * FROM review_jobs WHERE id=%s AND owner_id IS NOT DISTINCT FROM %s AND expires_at>%s FOR UPDATE",
                            (identifier, owner, now)).fetchone()
            if not row:
                return None
            retry = action == "retry"
            if retry:
                retryable = row["status"] in {"partial", "failed"} or row["status"] == "complete" and row["checkpoint"].get("retryable_steps")
                if not retryable or row["attempts"] >= MAX_ATTEMPTS:
                    raise SessionConflict("Only failed or partial checks with fewer than three attempts can be retried")
                counts=c.execute("SELECT count(*) AS total,count(*) FILTER (WHERE owner_id IS NOT DISTINCT FROM %s) AS owned "
                    "FROM review_jobs WHERE status IN ('queued','running') AND expires_at>%s", (owner, now)).fetchone()
                if counts["total"] >= 32 or counts["owned"] >= 3:
                    raise QueueFull("Analysis queue is full")
            elif row["status"] not in ACTIVE:
                raise SessionConflict("Only an active check can be cancelled")
            checkpoint = row["checkpoint"]
            if retry:
                checkpoint.setdefault("uncertain_dispatches", []).extend(checkpoint.get("pending", {}))
                checkpoint["pending"] = {}
            return clean(c.execute("UPDATE review_jobs SET status=%s,checkpoint=%s,events=%s,message=%s,updated_at=%s,lease_token=NULL,"
                "lease_until=0 WHERE id=%s RETURNING *", ('queued' if retry else 'cancelled', jsonb(checkpoint),
                    jsonb([] if retry else row["events"]), 'Retry queued; validated steps will be reused' if retry else 'Cancelled', now, identifier)).fetchone())
        return self._execute(work)

    def purge_review_jobs(self, now):
        def work(c):
            rows = c.execute("DELETE FROM review_jobs WHERE expires_at<=%s RETURNING run_id,owner_id", (now,)).fetchall()
            for row in rows:
                c.execute("DELETE FROM analysis_runs WHERE id=%s AND owner_id IS NOT DISTINCT FROM %s", (row["run_id"], row["owner_id"]))
        self._execute(work)

    def delete_review_jobs_for_run(self, run_id, owner):
        self._execute(lambda c: c.execute("DELETE FROM review_jobs WHERE run_id=%s AND owner_id IS NOT DISTINCT FROM %s", (run_id, owner)))
