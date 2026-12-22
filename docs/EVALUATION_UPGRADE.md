# Evaluation and user-feedback upgrade

## Dataset

The suite has 100 synthetic cases: the original 20 human-labelled development cases
plus 80 candidate cases awaiting independent human review. Proposed labels in
`eval/draft_labels_extended.json` are explicitly drafts and are never loaded as gold.
The new cases cover ten topic groups and eight evidence/ownership scenarios per group.
They are not an independently validated or held-out benchmark.

## Single-model versus council

The following is a re-analysis of archived results, not a new model run. All three
systems are compared on the same eleven cases with completed outputs and human labels:

| System | Agreement with author key | Accuracy on shared completed cases |
| --- | --- | --- |
| Reviewer 1 | 11/11 | 100% |
| Reviewer 2 | 10/11 | 90.9% |
| Council | 9/11 | 81.8% |

The original per-system completed-case totals were 12/13, 10/11 and 9/11. Different
completion counts make those raw percentages an unsuitable direct comparison. Even
the paired set is tiny and success-conditioned: the council does not demonstrate a
benefit here, and no result establishes production accuracy or group-level fairness.
The keyword baseline matches 13 of all 20 human-labelled cases (65%).

The updated harness reports both all-case completion rates and paired accuracy,
fixed-three-class macro F1, per-class metrics, overclaims, underclaims and confusion
counts. Model/dataset/policy changes require a new run. Retry attempts retain costs
without mixing their predictions. The single-reviewer baselines share the council's
evidence and initial prompts, but use smaller request budgets; this is not an
equal-budget benchmark.

## Timing and billing

Archived completed councils had median latency 6.14 seconds, nearest-rank p95 of
16.82 seconds, and median total usage of 4,280 tokens. Historical billing and
per-reviewer timing were not recorded and cannot be reconstructed.

New runs record model-call durations, API success/failure, input/output/total tokens,
provider-reported billing, per-step timings and all retry attempts. Missing cost is
unknown, never assumed zero. Reviewer API durations and council end-to-end duration
have different scopes, stated explicitly in reports. Infrastructure costs are excluded.

A fresh bounded run with the configured Particle and ERNIE reviewers returned HTTP
404 for both reviewers. A separately named experiment used catalog-listed zero-price
Gemma and Liquid reviewers with the Nemotron judge. That attempt returned a 429 for
Gemma and unusable output for Liquid; the harness stopped without running the judge.
No new completed council accuracy or successful end-to-end latency can be claimed.
The application's configured model IDs were not silently replaced.

## Real user feedback

Both results screens now provide a voluntary feedback form and a private JSON export.
Responses contain usefulness and evidence-clarity ratings, willingness to use again,
role and comment. There is one latest response per report; live and sample feedback
are summarized separately. The response lives inside the report JSONB, so owner access,
report deletion and saved-check expiry apply. The export has no transcript or resume.

The project owner reported that they have not yet completed the whole upload-to-report
flow. No satisfaction score or completed user trial is inferred from that response.
External user testing and feedback collection remain pending. An automated browser
smoke test submitted clearly labelled test feedback in disposable local memory; this
is not user-study evidence and was discarded when the test server stopped.

For commands, independent labelling and the first user-study protocol, see
[`eval/README.md`](../eval/README.md).
