# Reliable claim analysis

The `/check` workflow stays resume → selected claims → optional GitHub search →
transcript → analysis → report. Analysis now submits an owner-scoped server job.
Closing a browser connection does not cancel it. The URL and Recent analyses reopen
the same job. PostgreSQL preserves queue state, progress and checkpoints across
process restarts. Memory mode preserves them only while the process stays alive.

## Queue and recovery

Apply migration 007 before deploying: `python -m app.storage migrate` with the
intended `DATABASE_URL`. The application does not automatically migrate production
databases. No new service dependency is required.

Two worker loops run per API process. Admission is limited to 32 active jobs globally
and three per owner. PostgreSQL admission uses a short advisory transaction lock;
workers use `FOR UPDATE SKIP LOCKED` to claim queued work. Provider calls never run
inside a database transaction. Each worker renews a 120-second lease every 20 seconds.
Every checkpoint and final write checks the lease token and expiry. Finalizing a run
and its job is one transaction. A stale/cancelled worker cannot publish a result.

A job has at most three attempts, each with the existing one-call-per-role budget
(two reviewers, judge, optional follow-up; at most four provider requests). Retrying
is explicit and retains validated outputs. Retrieval is reused, and a successful
reviewer is not invoked again when the other reviewer failed. Judge/follow-up
checkpoints also depend on their exact input context. Human corrections and feedback
are preserved when a partial run is finalized again.

An expired lease with no pending model dispatch can be reclaimed automatically.
A pending dispatch stops recovery and asks for an explicit retry: a provider could
have accepted a request before the worker died. Exactly-once provider billing is not
guaranteed. Explicit retry may repeat that uncertain call. Validation failures are
not automatically sent to another model. Cancellation fences future work and writes;
an already in-flight provider request cannot be recalled.

The existing daily attempt budget remains process-local and resets on restart. Two
workers is a per-process concurrency limit, not a global provider rate limit across
replicas. The current deployment uses one API process. This is a PostgreSQL-backed
queue for this workload, not a claim of internet-scale throughput.

## Cache and evidence

Concurrent identical submissions join the same job. Complete results can be reused
for ten minutes. Identity includes the owner, normalized review payload, candidate/
code metadata, live/sample mode, declared provider/model routes, policy and output
schemas, pipeline version and retrieval version. Partial results are not treated as
successful cache hits. A retry rejects configuration drift. Deleting the run removes
its job/checkpoints/cache eligibility. Saving/reopening the same run does not create
duplicate history entries. Bump the pipeline/retrieval version when changing model
request parameters, embedding artifacts or retrieval semantics.

Claim section/project metadata and project repository mappings are part of the review
payload and cache identity. Report JSON stores them alongside the original claim
wording. A changed section, selection or mapping invalidates the browser's previous
code result. Saving filters excluded claims and stale repository mappings; reopening
a job/report preserves the confirmed context. No new database columns are required.

After three attempts the job cannot be retried. Starting a new check is an explicit
new job, still subject to queue admission and the daily attempt limit.

Hybrid retrieval still starts with BGE + BM25 + reciprocal rank fusion, keeping three
answers per claim. Low lexical coverage or missing word matches can trigger one
focused second search. A second fusion chooses at most three extra answers per claim.
All original shortlists are allocated before extra answers; total context is still
bounded to 13 sources for up to three criteria and 30 otherwise. Candidate answers
remain proof; questions and the resume remain context. The trace shows the expansion,
candidate IDs and answers actually added. Coverage thresholds are search heuristics,
not confidence probabilities. This change has regression tests, not a demonstrated
accuracy gain; compare `retrieve(..., adaptive=False)` on labelled cases before
claiming an improvement.

## API and measurements

| Endpoint | Purpose |
|---|---|
| `POST /api/reviews/claims/jobs` | Validate consent/input, submit live work (202) |
| `POST /api/reviews/claims/jobs/demo` | Submit labelled scripted sample (202) |
| `GET /api/reviews/claims/jobs` | Owner's recent unexpired jobs |
| `GET /api/reviews/claims/jobs/{id}` | Current status and saved progress |
| `GET /api/reviews/claims/jobs/{id}/events` | Reconnectable SSE snapshots + heartbeats |
| `POST /api/reviews/claims/jobs/{id}/retry` | Explicit selective retry (202) |
| `POST /api/reviews/claims/jobs/{id}/cancel` | Fence active work |
| `GET /api/reviews/claims/quality` | Aggregated owner-only live/sample measurements |

Legacy synchronous/NDJSON review endpoints remain supported. The browser uses SSE
plus polling fallback; it stores no resume/transcript in localStorage. Recent-job
responses omit the input transcript, internal checkpoints, credentials and lease
tokens. Inputs/checkpoints expire using `CLAIM_RETENTION_DAYS` (default 30); workers
purge expired jobs and their runs at least once per minute while running. Sleeping
or stopped deployments perform cleanup when a worker starts again.

Reports show both reviewer explanations/quotes and the final combined assessment.
Partial reports expose the available reviewer output as provisional, without
inventing a final label. Agreement is not a correctness/fairness guarantee.

The quality API covers the latest 100 unexpired jobs per owner, separately
for live and sample jobs: completion/failure state, complete-result cache hits,
p50/p95 processing latency for the latest recorded graph attempt, per-model request latency/API
failures, stage timings and recorded cumulative provider usage across retries.
Missing billing/token data stays incomplete. Unknown in-flight dispatches also mark
usage incomplete. Human corrections are selected feedback, not benchmark accuracy.
Older legacy runs are not retroactively counted as background jobs. No external
models are called by reading the quality API or running the scripted sample.
Operational measurements are kept out of the user-facing claim-check UI; the
owner-scoped API remains available for engineering review and project explanations.

## Verification

`python -m unittest discover -s tests -q` covers queue admission, ownership, lease
recovery/fencing, ambiguous dispatch, selective retry, cancellation, retention,
cache/deletion, API reopening, and bounded adaptive retrieval. Set
`RUN_POSTGRES_TESTS=1` and `DEBATEBOT_TEST_DATABASE_URL` to an isolated local/CI
database to run SQL contracts; queue tests create/drop their own temporary schemas.
`cd web && npm test && npm run build` checks the interface. Test data is synthetic;
no live provider calls are needed.
