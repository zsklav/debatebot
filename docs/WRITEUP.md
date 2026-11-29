# Review Council: what I built, what broke, what I measured

## The problem

After an interview, a reviewer has short notes and a long transcript. The tool answers
one question per skill: what did the candidate actually say? It never recommends
hiring. A person decides.

## How it works

Transcript -> split into Candidate and Interviewer turns -> each answer embedded together
with the question before it (local BGE model, in-memory Qdrant) -> top 3 answers per skill
-> two reviewer models assess the same evidence in parallel -> code checks every quote
-> a judge model reconciles -> code decides "agreed" -> meaning check adds warnings ->
report. At most 3 model calls, no automatic retries.

## Things that broke, and what I changed

| What broke | What I changed |
|---|---|
| The judge said "agreed" when the two reviewers gave different statuses | Code now sets "agreed". It is a count, not a judgment. Changes are logged. |
| Short answers like "Yes" were not found by search | Each answer is embedded with the question before it. Recall on 3 long cases went from 2/4 to 4/4. |
| A reviewer quoted the interviewer as candidate evidence (3 times in the live run, including the leading-question case) | The quote check rejects non-Candidate quotes, so that reviewer's output is dropped and the report is marked partial. |
| A real quote can support the wrong claim ("I have never built a cache") | A meaning check reads the full sentence and warns on negation, someone else did it, plans, or copying. It warns, it never rejects. |
| A free model was removed from OpenRouter (404), others hit rate limits (429) | The evaluation stops on the first limit error, keeps finished cases, and reruns only unfinished ones. |
| Two human labellers disagreed on 2 of 20 cases | Both were "talked about it, did not do it". I added that rule to the label guide. |

## Evaluation

- 20 synthetic cases (transcripts written with AI help; no AI wrote a label).
- Two people labelled them separately: 18/20 agree, Cohen's kappa 0.85. The author's
  labels are the answer key.
- No-AI baseline (a fixed keyword rule, not tuned on the key): 13/20, kappa 0.48,
  0 overclaims, 4 underclaims.
- Meaning check stress test (every answer quoted as "demonstrated"): warns on 8 of 13
  wrong cases, false alarm on 2 of 7 right cases. It cannot catch off-topic or
  confident-but-wrong answers.
- Live run on free models (partial: free-tier rate limits stopped it after 11 of 20 complete
  councils): 0 overclaims for every system. Reviewer 1 agreed with the key on 12 of 13
  (kappa 0.88), Reviewer 2 on 10 of 11 (0.86), the council on 9 of 11 (0.73). Median 6.1 s
  and about 4,300 tokens per review. Reproduce with `python -m tools.review_eval --report`.
- Finding from that run: on case 12 both reviewers said "needs verification" and the judge
  changed it to "not assessed". Code blocked a false "agreed" but did not stop a judge from
  overruling two reviewers who agree. Fixed: when both reviewers give the same status, code keeps
  their (already quote-checked) finding and records the judge's change in the audit.

## Resume claim check

The home page applies the same pipeline to resumes: each claim (an exact resume line chosen by
a fixed rule) becomes one criterion. An optional code step downloads the candidate's public
GitHub repository as one zip and searches it for each claim's key terms with exact text search,
so every code line shown exists. Tested on this repository: 98 files in about 2 seconds.
A plan written in docs first counted as code; docs now count only as "docs only".

## Limits

Small synthetic test set. One person's answer key. Word rules miss paraphrases. Model
"families" are declared in configuration, not verified. No automatic personal-data
removal. The public demo uses scripted outputs and loses data on restart.
