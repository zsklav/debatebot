"""Accounts, notebooks and saved review runs, in memory or PostgreSQL."""

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import os
from app.core.paths import MIGRATIONS, ROOT
from threading import RLock
from uuid import uuid4

from app.core.persistence import SessionConflict, StorageUnavailable, jsonb
from app.integrations.persistence import MemoryIntegrationRepository, PostgresIntegrationRepository
from app.review.job_storage import MemoryReviewJobs, PostgresReviewJobs


def _iso(value):
    return value.isoformat() if isinstance(value, datetime) else value


def claim_check_summary(row, candidate_name, findings=None):
    # Derive counts from the saved report, including for checks saved before this
    # scoring change. The legacy interview_total column counted all selected claims.
    findings = findings if findings is not None else row.get("findings") or []
    backed = sum(f["status"] == "demonstrated" for f in findings)
    assessed = sum(f["status"] in {"demonstrated", "needs_verification"} for f in findings)
    return {"id": str(row["id"]), "candidate": candidate_name, "created_at": _iso(row["created_at"]),
            "expires_at": _iso(row["expires_at"]), "run_id": row["run_id"], "demo": row["demo"],
            "interview": {"backed": backed, "total": assessed},
            "assessment": {"assessed": assessed, "total": len(row["claims"])},
            "code": None if row["code_total"] is None else {"found": row["code_found"], "total": row["code_total"]}}


def claim_check_record(row, candidate_name, findings=None):
    return {**claim_check_summary(row, candidate_name, findings), "claims": deepcopy(row["claims"]), "code_result": deepcopy(row["code"])}


def notebook_record(row, mode):
    if row is None:
        return None
    result = deepcopy(row)
    result.pop("owner_id", None)
    result["id"] = str(result["id"])
    for key in ("created_at", "updated_at"):
        if isinstance(result.get(key), datetime):
            result[key] = result[key].isoformat()
    result["storage"] = mode
    return result


class MemoryRepository(MemoryReviewJobs, MemoryIntegrationRepository):
    mode = "memory"

    def __init__(self):
        self.runs = {}
        self.review_jobs = {}
        self.candidates, self.claim_checks = {}, {}
        self.users, self.tokens = {}, {}
        self.notebooks, self.notebook_edits = {}, {}
        self.google_connections, self.meet_import_jobs = {}, {}
        self.lock = RLock()

    def save_run(self, run_id, kind, input_text, result, owner_id=None):
        with self.lock:
            self.runs[run_id] = deepcopy({"id": run_id, "kind": kind, "input_text": input_text,
                "result": result, "created_at": datetime.now(timezone.utc).isoformat(), "owner_id": owner_id})

    def get_run(self, run_id, owner_id=None):
        with self.lock:
            row = self.runs.get(run_id)
            return deepcopy(row) if row and row["owner_id"] == owner_id else None

    def delete_run(self, run_id, kind, owner_id=None):
        with self.lock:
            row = self.runs.get(run_id)
            if not row or row["owner_id"] != owner_id or row["kind"] != kind:
                return False
            del self.runs[run_id]
            return True

    def add_correction(self, run_id, kind, correction, owner_id=None):
        """Append one human correction. Returns the updated result, or None if not found."""
        with self.lock:
            row = self.runs.get(run_id)
            if not row or row["owner_id"] != owner_id or row["kind"] != kind:
                return None
            row["result"].setdefault("corrections", []).append(deepcopy(correction))
            return deepcopy(row["result"])

    # Saved claim checks: one candidate per (owner, name), checks expire at expires_at.

    def save_review_feedback(self, run_id, kind, feedback, owner_id=None):
        with self.lock:
            row = self.runs.get(run_id)
            if not row or row["owner_id"] != owner_id or row["kind"] != kind:
                return None
            row["result"]["feedback"] = deepcopy(feedback)
            return deepcopy(row["result"])

    def list_review_feedback(self, kind, owner_id=None):
        with self.lock:
            self._purge_claim_checks(datetime.now(timezone.utc))
            return [{"run_id": row["id"], "demo": bool(row["result"].get("demo")),
                     "feedback": deepcopy(row["result"]["feedback"])}
                    for row in self.runs.values() if row["owner_id"] == owner_id
                    and row["kind"] == kind and row["result"].get("feedback")]

    def save_claim_check(self, check, candidate_name, owner_id):
        with self.lock:
            existing = next((r for r in self.claim_checks.values() if r["run_id"] == check["run_id"]
                             and r["owner_id"] == owner_id and r["expires_at"] > datetime.now(timezone.utc)), None)
            if existing:
                return claim_check_record(existing, self.candidates[existing["candidate_id"]]["name"], self._claim_findings(existing))
            candidate = next((c for c in self.candidates.values() if c["owner_id"] == owner_id and c["name"] == candidate_name), None)
            if candidate is None:
                candidate = {"id": str(uuid4()), "owner_id": owner_id, "name": candidate_name}
                self.candidates[candidate["id"]] = candidate
            row = {**deepcopy(check), "candidate_id": candidate["id"], "owner_id": owner_id,
                   "created_at": datetime.now(timezone.utc).isoformat()}
            self.claim_checks[row["id"]] = row
            return claim_check_record(row, candidate["name"], self._claim_findings(row))

    def _claim_findings(self, row):
        record = self.runs.get(row["run_id"])
        if not record or record["owner_id"] != row["owner_id"] or record["kind"] != "post_interview_review":
            return []
        return (record["result"].get("final") or {}).get("findings", [])

    def list_claim_checks(self, owner_id, now):
        with self.lock:
            self._purge_claim_checks(now)
            rows = sorted((r for r in self.claim_checks.values() if r["owner_id"] == owner_id), key=lambda r: r["created_at"], reverse=True)
            return [claim_check_summary(r, self.candidates[r["candidate_id"]]["name"], self._claim_findings(r)) for r in rows[:50]]

    def get_claim_check(self, check_id, owner_id, now):
        with self.lock:
            self._purge_claim_checks(now)
            row = self.claim_checks.get(check_id)
            if not row or row["owner_id"] != owner_id:
                return None
            return claim_check_record(row, self.candidates[row["candidate_id"]]["name"], self._claim_findings(row))

    def delete_claim_check(self, check_id, owner_id):
        """Delete one check (and its candidate, if no checks remain). Returns its run_id, or None."""
        with self.lock:
            row = self.claim_checks.get(check_id)
            if not row or row["owner_id"] != owner_id:
                return None
            del self.claim_checks[check_id]
            if not any(r["candidate_id"] == row["candidate_id"] for r in self.claim_checks.values()):
                self.candidates.pop(row["candidate_id"], None)
            return row["run_id"]

    def _purge_claim_checks(self, now):
        for check_id in [k for k, r in self.claim_checks.items() if r["expires_at"] <= now]:
            run_id = self.claim_checks.pop(check_id)["run_id"]
            self.runs.pop(run_id, None)

    def create_user(self, user_id, username, password_hash):
        with self.lock:
            if username in self.users:
                return False
            self.users[username] = {"id": user_id, "username": username, "password_hash": password_hash}
            return True

    def create_notebook(self, identifier, document, owner_id=None):
        with self.lock:
            if identifier in self.notebooks:
                raise SessionConflict("Notebook already exists")
            now = datetime.now(timezone.utc).isoformat()
            self.notebooks[identifier] = deepcopy({"id": identifier, "owner_id": owner_id,
                "document": document, "revision": 0, "created_at": now, "updated_at": now})
            self.notebook_edits[identifier] = [{"revision": 0, "created_at": now,
                "changes": [{"field": "created", "source_hash": document["source_hash"]}]}]

    def get_notebook(self, identifier, owner_id=None):
        with self.lock:
            row = self.notebooks.get(identifier)
            return notebook_record(row, self.mode) if row and row["owner_id"] == owner_id else None

    def list_notebooks(self, owner_id=None):
        with self.lock:
            rows = sorted((row for row in self.notebooks.values() if row["owner_id"] == owner_id),
                          key=lambda row: row["updated_at"], reverse=True)[:20]
            return [{"id": row["id"], "title": row["document"]["title"],
                     "revision": row["revision"], "updated_at": row["updated_at"]} for row in rows]

    def update_notebook(self, identifier, document, revision, changes, owner_id=None):
        with self.lock:
            row = self.notebooks.get(identifier)
            if not row or row["owner_id"] != owner_id or row["revision"] != revision:
                raise SessionConflict("Notebook changed")
            now = datetime.now(timezone.utc).isoformat()
            row.update(document=deepcopy(document), revision=revision + 1, updated_at=now)
            self.notebook_edits[identifier].append({"revision": revision + 1, "created_at": now,
                                                   "changes": deepcopy(changes)})

    def notebook_history(self, identifier, owner_id=None):
        with self.lock:
            if self.get_notebook(identifier, owner_id) is None:
                return []
            return deepcopy(self.notebook_edits[identifier][-20:][::-1])

    def user_by_name(self, username):
        with self.lock:
            return deepcopy(self.users.get(username))

    def save_auth(self, token_hash, user_id, expires_at):
        with self.lock:
            self.tokens[token_hash] = {"user_id": user_id, "expires_at": expires_at}

    def auth_user(self, token_hash, now):
        with self.lock:
            token = self.tokens.get(token_hash)
            if token and token["expires_at"] > now:
                return next(({"id": u["id"], "username": u["username"]} for u in self.users.values() if u["id"] == token["user_id"]), None)
            return None

    def revoke_auth(self, token_hash):
        with self.lock:
            self.tokens.pop(token_hash, None)


class PostgresRepository(PostgresReviewJobs, PostgresIntegrationRepository):
    mode = "postgresql"

    def __init__(self, dsn):
        self.dsn = dsn

    def _execute(self, operation):
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as error:
            raise StorageUnavailable("Install requirements/storage.txt") from error
        try:
            with psycopg.connect(self.dsn, connect_timeout=5, row_factory=dict_row,
                                 options="-c statement_timeout=10000") as connection:
                return operation(connection)
        except psycopg.Error as error:
            # Never put a credential-bearing DSN or provider exception into an API response.
            raise StorageUnavailable("PostgreSQL unavailable or schema not migrated") from error

    def migrate(self):
        def apply(connection):
            connection.execute("SELECT pg_advisory_xact_lock(81234716)")
            for path in sorted(MIGRATIONS.glob("[0-9]*.sql")):
                connection.execute(path.read_text(encoding="utf-8"), prepare=False)
        self._execute(apply)

    def save_run(self, run_id, kind, input_text, result, owner_id=None):
        self._execute(lambda conn: conn.execute(
            "INSERT INTO analysis_runs(id,kind,input_text,result,owner_id) VALUES (%s,%s,%s,%s,%s)",
            (run_id, kind, input_text, jsonb(result), owner_id)))

    def get_run(self, run_id, owner_id=None):
        row = self._execute(lambda conn: conn.execute("SELECT * FROM analysis_runs WHERE id=%s AND owner_id IS NOT DISTINCT FROM %s", (run_id, owner_id)).fetchone())
        if row:
            row["created_at"] = row["created_at"].isoformat()
        return row

    def delete_run(self, run_id, kind, owner_id=None):
        return bool(self._execute(lambda conn: conn.execute(
            "DELETE FROM analysis_runs WHERE id=%s AND kind=%s AND owner_id IS NOT DISTINCT FROM %s",
            (run_id, kind, owner_id)).rowcount))

    def add_correction(self, run_id, kind, correction, owner_id=None):
        # One atomic statement appends to the JSON list, so two corrections at once are both kept.
        row = self._execute(lambda conn: conn.execute(
            "UPDATE analysis_runs SET result = jsonb_set(result, '{corrections}', "
            "COALESCE(result->'corrections', '[]'::jsonb) || jsonb_build_array(%s::jsonb)) "
            "WHERE id=%s AND kind=%s AND owner_id IS NOT DISTINCT FROM %s RETURNING result",
            (jsonb(correction), run_id, kind, owner_id)).fetchone())
        return row["result"] if row else None

    def save_claim_check(self, check, candidate_name, owner_id):
        def work(conn):
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"claim-save:{owner_id}:{check['run_id']}",))
            existing = conn.execute("SELECT cc.*,c.name AS candidate_name,r.result->'final'->'findings' AS findings "
                "FROM claim_checks cc JOIN candidates c ON c.id=cc.candidate_id "
                "LEFT JOIN analysis_runs r ON r.id=cc.run_id AND r.owner_id=cc.owner_id "
                "WHERE cc.run_id=%s AND cc.owner_id=%s AND cc.expires_at>now() ORDER BY cc.created_at LIMIT 1",
                (check["run_id"], owner_id)).fetchone()
            if existing:
                return existing
            # Insert-or-reuse the candidate and add the check in one transaction.
            candidate = conn.execute(
                "INSERT INTO candidates(id,owner_id,name) VALUES (%s,%s,%s) "
                "ON CONFLICT (owner_id,name) DO UPDATE SET name=EXCLUDED.name RETURNING id",
                (str(uuid4()), owner_id, candidate_name)).fetchone()["id"]
            return conn.execute(
                "INSERT INTO claim_checks(id,candidate_id,owner_id,run_id,resume_text,transcript,claims,code,"
                "interview_backed,interview_total,code_found,code_total,demo,expires_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                (check["id"], candidate, owner_id, check["run_id"], check["resume_text"], check["transcript"],
                 jsonb(check["claims"]), jsonb(check["code"]) if check["code"] is not None else None,
                 check["interview_backed"], check["interview_total"], check["code_found"], check["code_total"],
                 check["demo"], check["expires_at"])).fetchone()
        row = self._execute(work)
        record = self.get_run(check["run_id"], owner_id=owner_id)
        findings = ((record or {}).get("result", {}).get("final") or {}).get("findings", [])
        return claim_check_record(row, row.get("candidate_name", candidate_name), findings)

    def save_review_feedback(self, run_id, kind, feedback, owner_id=None):
        row = self._execute(lambda conn: conn.execute(
            "UPDATE analysis_runs SET result=jsonb_set(result, '{feedback}', %s::jsonb) "
            "WHERE id=%s AND kind=%s AND owner_id IS NOT DISTINCT FROM %s RETURNING result",
            (jsonb(feedback), run_id, kind, owner_id)).fetchone())
        return row["result"] if row else None

    def list_review_feedback(self, kind, owner_id=None):
        def work(conn):
            self._purge_claim_checks(conn, datetime.now(timezone.utc))
            return conn.execute(
                "SELECT id AS run_id, COALESCE((result->>'demo')::boolean, false) AS demo, "
                "result->'feedback' AS feedback FROM analysis_runs "
                "WHERE kind=%s AND owner_id IS NOT DISTINCT FROM %s "
                "AND jsonb_typeof(result->'feedback')='object' ORDER BY created_at DESC", (kind, owner_id)).fetchall()
        return self._execute(work)

    def _purge_claim_checks(self, conn, now):
        runs = [r["run_id"] for r in conn.execute("DELETE FROM claim_checks WHERE expires_at <= %s RETURNING run_id", (now,)).fetchall()]
        if runs:
            conn.execute("DELETE FROM analysis_runs WHERE id = ANY(%s)", (runs,))
        conn.execute("DELETE FROM candidates c WHERE NOT EXISTS (SELECT 1 FROM claim_checks k WHERE k.candidate_id=c.id)")

    def list_claim_checks(self, owner_id, now):
        def work(conn):
            self._purge_claim_checks(conn, now)
            return conn.execute(
                "SELECT k.*, c.name, r.result->'final'->'findings' AS findings "
                "FROM claim_checks k JOIN candidates c ON c.id=k.candidate_id "
                "LEFT JOIN analysis_runs r ON r.id=k.run_id AND r.owner_id IS NOT DISTINCT FROM k.owner_id "
                "AND r.kind='post_interview_review' "
                "WHERE k.owner_id=%s ORDER BY k.created_at DESC LIMIT 50", (owner_id,)).fetchall()
        return [claim_check_summary(row, row["name"]) for row in self._execute(work)]

    def get_claim_check(self, check_id, owner_id, now):
        def work(conn):
            self._purge_claim_checks(conn, now)
            return conn.execute(
                "SELECT k.*, c.name, r.result->'final'->'findings' AS findings "
                "FROM claim_checks k JOIN candidates c ON c.id=k.candidate_id "
                "LEFT JOIN analysis_runs r ON r.id=k.run_id AND r.owner_id IS NOT DISTINCT FROM k.owner_id "
                "AND r.kind='post_interview_review' "
                "WHERE k.id=%s AND k.owner_id=%s", (check_id, owner_id)).fetchone()
        row = self._execute(work)
        return claim_check_record(row, row["name"]) if row else None

    def delete_claim_check(self, check_id, owner_id):
        def work(conn):
            row = conn.execute("DELETE FROM claim_checks WHERE id=%s AND owner_id=%s RETURNING run_id, candidate_id",
                               (check_id, owner_id)).fetchone()
            if row:
                conn.execute("DELETE FROM candidates c WHERE c.id=%s AND NOT EXISTS "
                             "(SELECT 1 FROM claim_checks k WHERE k.candidate_id=c.id)", (row["candidate_id"],))
            return row["run_id"] if row else None
        return self._execute(work)

    def create_user(self, user_id, username, password_hash):
        return self._execute(lambda conn: conn.execute(
            "INSERT INTO app_users(id,username,password_hash) VALUES (%s,%s,%s) ON CONFLICT(username) DO NOTHING RETURNING id",
            (user_id, username, password_hash)).fetchone()) is not None

    def create_notebook(self, identifier, document, owner_id=None):
        def create(connection):
            connection.execute("INSERT INTO interview_notebooks(id,owner_id,document) VALUES (%s,%s,%s)",
                               (identifier, owner_id, jsonb(document)))
            connection.execute("INSERT INTO notebook_revisions(notebook_id,revision,changes) VALUES (%s,0,%s)",
                               (identifier, jsonb([{"field": "created", "source_hash": document["source_hash"]}])))
        self._execute(create)

    def get_notebook(self, identifier, owner_id=None):
        row = self._execute(lambda conn: conn.execute(
            "SELECT * FROM interview_notebooks WHERE id=%s AND owner_id IS NOT DISTINCT FROM %s",
            (identifier, owner_id)).fetchone())
        return notebook_record(row, self.mode)

    def list_notebooks(self, owner_id=None):
        rows = self._execute(lambda conn: conn.execute(
            "SELECT id,document->>'title' AS title,revision,updated_at FROM interview_notebooks "
            "WHERE owner_id IS NOT DISTINCT FROM %s ORDER BY updated_at DESC LIMIT 20", (owner_id,)).fetchall())
        return [{**row, "id": str(row["id"]), "updated_at": row["updated_at"].isoformat()} for row in rows]

    def update_notebook(self, identifier, document, revision, changes, owner_id=None):
        def update(connection):
            row = connection.execute(
                "UPDATE interview_notebooks SET document=%s,revision=revision+1,updated_at=now() "
                "WHERE id=%s AND owner_id IS NOT DISTINCT FROM %s AND revision=%s RETURNING revision",
                (jsonb(document), identifier, owner_id, revision)).fetchone()
            if row is None:
                raise SessionConflict("Notebook changed")
            connection.execute("INSERT INTO notebook_revisions(notebook_id,revision,changes) VALUES (%s,%s,%s)",
                               (identifier, row["revision"], jsonb(changes)))
        self._execute(update)

    def notebook_history(self, identifier, owner_id=None):
        rows = self._execute(lambda conn: conn.execute(
            "SELECT r.revision,r.changes,r.created_at FROM notebook_revisions r "
            "JOIN interview_notebooks n ON n.id=r.notebook_id "
            "WHERE n.id=%s AND n.owner_id IS NOT DISTINCT FROM %s ORDER BY r.revision DESC LIMIT 20",
            (identifier, owner_id)).fetchall())
        return [{**row, "created_at": row["created_at"].isoformat()} for row in rows]

    def user_by_name(self, username):
        return self._execute(lambda conn: conn.execute("SELECT * FROM app_users WHERE username=%s", (username,)).fetchone())

    def save_auth(self, token_hash, user_id, expires_at):
        self._execute(lambda conn: conn.execute("INSERT INTO auth_sessions(token_hash,user_id,expires_at) VALUES (%s,%s,%s)", (token_hash, user_id, expires_at)))

    def auth_user(self, token_hash, now):
        return self._execute(lambda conn: conn.execute(
            "SELECT u.id,u.username FROM auth_sessions s JOIN app_users u ON u.id=s.user_id WHERE s.token_hash=%s AND s.expires_at>%s",
            (token_hash, now)).fetchone())

    def revoke_auth(self, token_hash):
        self._execute(lambda conn: conn.execute("DELETE FROM auth_sessions WHERE token_hash=%s", (token_hash,)))


def repository_from_env():
    dsn = os.environ.get("DATABASE_URL")
    return PostgresRepository(dsn) if dsn else MemoryRepository()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["migrate"])
    parser.parse_args()
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    repository = repository_from_env()
    if not isinstance(repository, PostgresRepository):
        parser.error("Set DATABASE_URL locally before migration")
    repository.migrate()
    print("PostgreSQL migration applied successfully.")


if __name__ == "__main__":
    main()
