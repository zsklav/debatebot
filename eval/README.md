# Review evaluation: design decisions

1. **Who labels.** Two people label each case separately: the project author and a friend. Neither sees the other's labels.
2. **Cases.** 20 synthetic interviews. Transcripts were written with AI help. The AI did not write any label.
3. **Mix.** Clear proof, vague answers, no proof, and traps (leading questions, resume-only claims, confident but wrong answers, an instruction aimed at the reviewer, one detail buried in a long answer).
4. **Labels.** `demonstrated`, `needs_verification`, `not_assessed`. Only Candidate lines count as proof. Talked about or planned, but not done by the candidate: `not_assessed` (added after cases 08 and 14 split the two labellers).
5. **Disagreements.** The author's label is the answer key. The friend's labels are used only to measure how much two people agree (Cohen's kappa). That number shows how clear the labels are, and it is computed before any discussion.

Files: `cases.json` (no answers), `labels_vanshikha.json` (answer key), `labels_friend.json` (agreement check).

## Larger dataset and independent labelling

The complete suite now contains **100 synthetic cases**: the original 20 human-labelled
development cases and 80 additional **candidate cases with no human answer key yet**.
`extended_cases.json` covers ten topic groups (pagination, React effects, transactions,
queues, observability, accessibility, migrations, retrieval, uploads and testing).
Each group includes concrete evidence, incomplete implementation, an unasked topic,
denied ownership, a hypothetical plan, a leading question, buried evidence and an
instruction embedded in the transcript. Related scenarios share a `group` value.
These scenarios are correlated; keep each topic group together when constructing
future development/held-out splits. The extension is not a held-out validation set.

`draft_labels_extended.json` contains AI-proposed labels for author review only.
The scorer never loads that file. Do not copy proposals into a human key without
independent review. Generate a blank sheet for each person:

```powershell
.\.venv\Scripts\python.exe -m tools.review_eval --suite extended --labeller reviewer_two --label-sheet .data/reviewer-two.json
```

Give the reviewer `extended_cases.json` and their blank sheet, without showing draft
or other human labels. Fill `status`, a source-based `reason`, and
`review_status: "human_reviewed"`. Add the completed sheet as
`eval/labels_reviewer_two.json`; pending and draft entries are excluded. Choose an
answer key explicitly with `--labeller reviewer_two`. Resolve disagreements through
documented rubric changes before claiming quality on the extension. Model-generated
transcripts and human labels must remain clearly distinguished.

Regenerate the unchanged extension with `python -m tools.build_eval_extension`.

## Single-model versus council comparison

```powershell
# Plan: no model calls. Default suite is all 100 cases.
.\.venv\Scripts\python.exe -m tools.review_eval

# Explicit live benchmark, max nine requests per invocation (three per case).
.\.venv\Scripts\python.exe -m tools.review_eval --live --suite development --run experiment-1 --max-requests 9

# Export JSON and a readable report without further requests.
.\.venv\Scripts\python.exe -m tools.review_eval --report --export-json .data/comparison.json --export-markdown .data/comparison.md

# Read archived results explicitly; v3 is the default output for new experiments.
.\.venv\Scripts\python.exe -m tools.review_eval --output .data/review_eval_v2.json --report
```

The reviewer-only baselines reuse each independent initial review on the council's
same frozen evidence, instructions and quote checks. This costs no extra model
requests. The council costs up to three requests; it is **not an equal-budget
single-model comparison** and does not include the optional follow-up call.

The report includes per-system accuracy, fixed-three-class macro F1, confusion
counts, overclaims, underclaims, kappa and completion rate. It also compares all
three systems on the **intersection of the same completed human-labelled cases**.
Always show the number of shared cases and the missing-result count; success-only
accuracy can hide availability problems. A tiny shared set cannot establish superiority.
Cases without human labels may measure operational behavior but never label accuracy.

Run metadata pins the dataset, models, policy and retrieval configuration. Changing
those requires a new `--run` name. Retries retain every attempt and its usage; outputs
from separate attempts are never merged into a supposedly complete council. Writes
are atomic. Legacy results do not have a full attempt history and are marked as such.
Historical mixed model configurations are shown as separate model-ID cohorts.
Different configurations are not used as a repeated-run stability measurement.

The CLI enforces explicit zero-price OpenRouter routes, a hard request cap, no paid
fallback and no automatic retries. It stops on quota/authentication errors or an
unavailable model (404). The app's current `.env` model IDs may no longer be available;
check the provider catalog and use a new explicit experiment configuration when needed.

## Latency, tokens and cost

Every requested model records its API-call duration, reported input/output/total
tokens, reported billing cost and API success/failure. Usage is recorded even if the
response is truncated or later fails quote validation. Reports keep per-step timings.
The comparison exports p50 and nearest-rank p95, per-role tokens and billing coverage.
All retry attempts contribute to costs and request counts, including failed attempts.

Reviewer API timing is a component measurement, not standalone end-to-end latency.
Council end-to-end timings include local preparation and retrieval. Reviewer timing
statistics include failed attempts; API outcome counts are shown alongside them.
Historical records cannot supply missing per-model durations or billing retroactively.

OpenRouter's `usage.cost` is recorded directly according to its
[usage-accounting documentation](https://openrouter.ai/docs/cookbook/administration/usage-accounting).
No model-price guesses are made. Explicit reported zero is zero; omitted billing is
**unknown**, even for a `:free` model. Known-cost subtotals are not a complete bill
when any request lacks billing data. LLM charges exclude hosting, local CPU work and
storage. Token usage remains relevant even when the reported charge is zero.

## Collect actual user feedback

Both result pages contain an optional feedback form: report usefulness (1-5), evidence
clarity (1-5), willingness to use again, respondent role and a free-text comment.
There are no preselected ratings. One latest response is saved per report in its
existing owner-scoped JSONB document; resubmitting updates it. Deleting/expiring the
report removes its feedback. The sample's ratings are always separate from live results.

`GET /api/reviews/feedback` exports **only the signed-in owner's** responses and separate
live/sample summaries; `POST /api/reviews/{run_id}/feedback` saves a response. The export
contains no transcript or resume. Feedback is a subjective product measure, not an
accuracy label, not a unique-user count and not a representative satisfaction survey.
Memory-mode responses disappear on process restart; use PostgreSQL for persistent testing.

Suggested first study:

1. Ask willing testers to check one synthetic resume/transcript and inspect two quotes.
2. Observe whether they finish without help, whether they can find a source, and where
   they get stuck. Record task completion and observed time separately from opinions.
3. Ask them to submit the in-app form and optionally share their own feedback export.
4. Separate founder/developer testing, recruiter feedback, sample trials and live trials.
5. Keep raw response counts and negative comments. Record one concrete change and retest.

No external testers have submitted responses as part of this implementation. The project
owner reported not yet completing the full upload-to-report flow, so usability testing
is still pending; no ratings or testimonials are inferred from that answer.
