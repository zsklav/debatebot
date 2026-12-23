# Architecture

Review Council checks resume claims against an interview transcript and, optionally, the
candidate's public GitHub code. A person makes every decision; the tool never ranks or
recommends hiring.

## Request flow

```mermaid
flowchart LR
  R[Resume PDF/TXT] --> X[pypdf text + claim rule]
  X --> C[Claims: exact resume lines]
  C --> G[Code step, optional]
  G --> Z[GitHub zip + exact text search]
  C --> A[Analysis]
  T[Interview transcript] --> A
  A --> Q[Owner-scoped job queue]
  Q --> S[Leased worker + LangGraph]
  S --> P[Checkpoints + reconnectable progress]
  S --> O[Report: Backed / Needs proof / Not discussed]
```

| Step | Where | Model calls |
|---|---|---|
| Read resume, pick claims | `app/review/claims.py` | 0 |
| Find repo and demo links in the resume | `app/review/code_evidence.py` | 0 |
| Code check (optional) | `app/review/code_evidence.py` | 0 |
| Interview analysis | `app/review/council.py` | up to 4 |
| Sample run | `app/review/demo.py` (scripted outputs) | 0 |

PDF extraction inspects every link annotation in the first five pages before selecting
up to three repository URLs and three other URLs. Repository links are reserved inside
the 4,000-character resume budget, so earlier social/profile links cannot hide later
project links. Wrapped bullet continuations are joined without changing their wording;
the same action-verb and 300-character claim limits still apply.

## The LangGraph run (`app/review/council.py`)

```mermaid
flowchart LR
  I[ingest] --> RT[retrieve]
  RT --> RV[reviewers x2, parallel]
  RV -->|a reviewer failed| E1[end: partial]
  RV --> J[adjudicate]
  J -->|a claim needs proof| F[follow_up]
  J -->|nothing needs proof| E2[end]
  F --> E3[end]
```

1. **ingest** splits the transcript into Interviewer and Candidate turns (`app/core/transcripts.py`).
2. **retrieve** builds a fresh in-memory Qdrant collection per run. Each Candidate answer is
   embedded together with the question before it (local BGE-small, FastEmbed). For each claim,
   dense search and BM25 run separately and are merged with reciprocal rank fusion (k=60);
   the top 3 answers are kept. Weak matches can trigger one bounded focused search
   and up to three additional answers, within the same overall context cap.
   Interviewer questions and the resume are added as context only.
3. **reviewers**: two models from different declared families assess the same evidence in
   parallel. Each output must pass `validate_findings`: every quote must appear word for word
   in a Candidate turn; quotes from the resume or the interviewer are rejected. A failed
   reviewer ends the run with a partial report.
4. **adjudicate**: a judge sees anonymised reviews in random order. Code, not the judge,
   decides "agreed" (`settle_resolution`). If both reviewers give the same status, the judge
   cannot change it; code keeps the reviewers' finding. Every change is recorded.
5. **follow_up** runs only when a claim still needs proof. Each question must quote the
   candidate's exact words, or the questions are dropped and the report stays complete.

Every step emits start and end events. The claim UI submits `/claims/jobs`, reconnects
to persisted SSE progress (with polling fallback), and retrieves the report by ID.
The older `POST /api/reviews/claims/check/stream` remains available for NDJSON clients.
See [durable jobs, cache identity and retry guarantees](ANALYSIS_JOBS.md).

LangChain is used lightly: `Document` for search items and `RunnableLambda` around each model call.

## Code check (`app/review/code_evidence.py`)

One GitHub API call for repository metadata, then one zip download of the default branch.
Section/project metadata is extracted by rules and can be corrected in the UI.
Each project maps to one repository. Files are kept in separate per-repository maps;
they are never pooled across projects for claim matching. Experience claims are not
searched. Projects without a mapping, failed downloads and repositories without
searchable files return `not_checked` with a reason. Only successful searches enter
the code-score denominator; a searched claim with no match is `not_found` and does count.
Visible URLs inside a project block may suggest a mapping. Unlocated PDF annotation
links stay in the repository picker and are never assigned by list order.
Small text files (source, config, docs; under 60 KB; at most 400) are searched for each
claim's key terms. Source and config lines count as code; README and docs count as "docs only".
A line needs at least half the claim's key terms to count as "in code". Demo links are opened
only over https and only when the host resolves to a public address.

## Server and storage

| Part | Choice |
|---|---|
| API | FastAPI (`app/api/application.py`), routes in `app/review/routes.py` |
| Auth | PBKDF2 password hashes, session tokens stored only as SHA-256 hashes, HttpOnly SameSite=Strict cookies, JSON-only writes, origin check |
| Storage | PostgreSQL with ordered migrations, or explicitly volatile memory mode |
| Reports | Saved per owner; human corrections are appended beside the AI finding; reports can be deleted (database and cache) |
| Limits | 8 claims, 60,000 transcript characters, 2 MB resume; 32 active jobs, 3 per owner; 2 workers per process; 3 attempts/job; no automatic provider retries |

## Interface

Interview support is `Backed / (Backed + Needs proof)`. `Not discussed` claims are
excluded from that denominator. Assessment coverage is shown separately as
`(Backed + Needs proof) / all selected claims`. When none are assessed, the UI says
`Not assessed` instead of showing a zero score or `0/0`. A partial report with no final
findings has zero assessment coverage and no interview score. Code evidence keeps
its separate `found / actually checked claims` count, or `Not checked` when none
were searched. Experience and project findings are displayed in separate groups.
The context, chosen mapping and checked flags are saved in existing report/code JSONB
and job payloads. History recomputes code counts from stored matches, including legacy
statuses that predate the checked flag. Legacy reports without a mapping are labelled
as such and remain readable; the system does not invent their historical scope.

Saved-check summaries derive these counts from their original final report, so
older records and recent-check history use the same calculation without a database
migration or another model run. The saved API's `interview.total` is the assessed
denominator; `assessment.total` is the number of selected claims.

React + TypeScript in `web/`, built by Vite into `web/dist`, styled with Tailwind, icons from
Lucide. FastAPI serves the built files; Node is used only at build time. The claim check is a
six-step flow: Resume, Claims, Code, Interview, Analysis, Results.

## Deployment

The Dockerfile builds the interface in a Node stage, installs Python dependencies, downloads
the embedding model at build time, and runs one uvicorn worker as uid 1000 on a free Hugging
Face Space. CI (`.github/workflows/ci.yml`) runs the Python tests on 3.12 and 3.13 with
PostgreSQL, and the interface tests and build.

## Evaluation

`python -m tools.review_eval` (design in `eval/README.md`): 20 synthetic cases labelled
separately by two people (kappa 0.85), a fixed keyword baseline, overclaim and underclaim
counts, stability across runs, and per-review time and tokens.
