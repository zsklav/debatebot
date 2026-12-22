import { useState, type FormEvent } from "react";
import { api } from "../api";
import type { Report, ReviewFeedback } from "../types";

export default function Feedback({ report }: { report: Report }) {
  const [saved, setSaved] = useState(report.feedback);
  const [usefulness, setUsefulness] = useState(String(report.feedback?.usefulness ?? ""));
  const [clarity, setClarity] = useState(String(report.feedback?.evidence_clarity ?? ""));
  const [again, setAgain] = useState(report.feedback ? String(report.feedback.would_use_again) : "");
  const [role, setRole] = useState<ReviewFeedback["respondent_role"]>(report.feedback?.respondent_role ?? "other");
  const [comment, setComment] = useState(report.feedback?.comment ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!report.run_id) return null;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!usefulness || !clarity || !again || busy) return;
    setBusy(true); setError("");
    try {
      const response = await api<ReviewFeedback>(`/api/reviews/${encodeURIComponent(report.run_id!)}/feedback`, "POST", {
        usefulness: Number(usefulness), evidence_clarity: Number(clarity), would_use_again: again === "true",
        respondent_role: role, comment,
      });
      setSaved(response);
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }

  return (
    <section className="card p-5" aria-labelledby="feedback-title">
      <h3 id="feedback-title" className="text-sm font-semibold">How was this report?</h3>
      <p className="mt-1 text-xs text-muted">{report.demo ? "Feedback on this sample is tracked separately from live reports." : "Your feedback helps us improve the report."} One saved response per report.</p>
      <form onSubmit={submit} className="mt-4 space-y-4">
        <fieldset disabled={busy} className="grid gap-4 sm:grid-cols-2">
          <Rating label="How useful was the report?" value={usefulness} onChange={setUsefulness} />
          <Rating label="How clear was the evidence?" value={clarity} onChange={setClarity} />
          <label className="text-sm">Would you use this again?
            <select required className="field mt-1" value={again} onChange={e => setAgain(e.target.value)}>
              <option value="">Choose an answer</option><option value="true">Yes</option><option value="false">No</option>
            </select>
          </label>
          <label className="text-sm">Your role
            <select className="field mt-1" value={role} onChange={e => setRole(e.target.value as ReviewFeedback["respondent_role"])}>
              <option value="other">Other</option><option value="recruiter">Recruiter / interviewer</option><option value="developer">Developer</option>
            </select>
          </label>
          <label className="text-sm sm:col-span-2">What worked, or what should change? (optional)
            <textarea className="field mt-1 min-h-20" maxLength={1000} value={comment} onChange={e => setComment(e.target.value)} />
          </label>
        </fieldset>
        <div className="flex flex-wrap items-center gap-3">
          <button className="btn-ghost" disabled={busy || !usefulness || !clarity || !again}>
            {busy ? "Saving…" : saved ? "Update feedback" : "Send feedback"}
          </button>
          {saved && <p role="status" className="text-xs text-good">Feedback saved.</p>}
          <a href="/api/reviews/feedback" download="debatebot-feedback.json" className="ml-auto text-xs text-muted underline">Export my feedback</a>
        </div>
        {error && <p role="alert" className="text-sm text-warn">{error}</p>}
      </form>
    </section>
  );
}

function Rating({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  return <label className="text-sm">{label}
    <select required className="field mt-1" value={value} onChange={e => onChange(e.target.value)}>
      <option value="">Choose a rating</option>
      {[1, 2, 3, 4, 5].map(n => <option key={n} value={n}>{n}{n === 1 ? " — low" : n === 5 ? " — high" : ""}</option>)}
    </select>
  </label>;
}
