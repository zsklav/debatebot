# Review evaluation: design decisions

1. **Who labels.** Two people label each case separately: the project author and a friend. Neither sees the other's labels.
2. **Cases.** 20 synthetic interviews. Transcripts were written with AI help. The AI did not write any label.
3. **Mix.** Clear proof, vague answers, no proof, and traps (leading questions, resume-only claims, confident but wrong answers, an instruction aimed at the reviewer, one detail buried in a long answer).
4. **Labels.** `demonstrated`, `needs_verification`, `not_assessed`. Only Candidate lines count as proof. Talked about or planned, but not done by the candidate: `not_assessed` (added after cases 08 and 14 split the two labellers).
5. **Disagreements.** The author's label is the answer key. The friend's labels are used only to measure how much two people agree (Cohen's kappa). That number shows how clear the labels are, and it is computed before any discussion.

Files: `cases.json` (no answers), `labels_vanshikha.json` (answer key), `labels_friend.json` (agreement check).
