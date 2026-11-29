import { useState, type ReactNode } from "react";
import { ChevronRight, Quote, Trash2, TriangleAlert, UserCheck } from "lucide-react";
import type { Finding, Report as ReportData, Source, Status } from "../types";
import StatusPill, { STATUSES, statusText } from "./Status";
import HowItWorked, { FollowUps } from "./HowItWorked";

// Every model string is rendered as React text, so model output can never become HTML.

interface Props {
  report: ReportData;
  onCorrect?: (criterionId: string, status: Status, reason: string) => void;
  onDelete?: () => void;
}

export default function Report({ report, onCorrect, onDelete }: Props) {
  const labels = Object.fromEntries(report.criteria.map(c => [c.id, c.label]));
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-lg font-semibold">Report</h2>
        <span className="text-xs text-muted">
          {report.audit.model_requests} model calls · {report.audit.elapsed_seconds}s
        </span>
        {onDelete && report.run_id && (
          <button onClick={onDelete} className="btn-ghost ml-auto py-1.5 text-xs"><Trash2 size={14} /> Delete</button>
        )}
      </div>
      {report.demo && <Notice>Sample report. Outputs are scripted; no model was called.</Notice>}
      {report.status !== "complete" && <Notice>Partial review. One step failed, so there is no combined assessment.</Notice>}

      {report.final && (
        <>
          <p className="text-sm leading-relaxed text-ink/90">{report.final.summary}</p>
          <div className="grid gap-3 2xl:grid-cols-2">
            {report.final.findings.map(finding => (
              <FindingCard key={finding.criterion_id} finding={finding} label={labels[finding.criterion_id]}
                           report={report} onCorrect={onCorrect} />
            ))}
          </div>
        </>
      )}
      <FollowUps report={report} />
      <HowItWorked report={report} />

      <Section title={`Reviewer assessments (${report.reviews.length})`}>
        {report.reviews.map(review => (
          <div key={review.reviewer_id} className="space-y-2">
            <h4 className="text-xs font-medium text-muted">{review.reviewer_id}</h4>
            {review.findings.map(finding => (
              <FindingCard key={finding.criterion_id} finding={finding} label={labels[finding.criterion_id]} report={report} />
            ))}
          </div>
        ))}
      </Section>
      <Section title={`Source excerpts (${report.sources.length})`}><Sources sources={report.sources} /></Section>
      <Section title="Run details">
        <p className="mb-2 text-xs text-muted">Report {report.run_id ?? "unsaved"} · {report.storage ?? "unknown"} storage</p>
        <pre className="max-h-80 overflow-auto rounded-md bg-page p-3 text-[11px] text-muted">{JSON.stringify(report.audit, null, 2)}</pre>
        <p className="mt-2 text-xs text-muted">{report.scope}</p>
      </Section>
    </div>
  );
}

function FindingCard({ finding, label, report, onCorrect }: {
  finding: Finding; label?: string; report: ReportData; onCorrect?: Props["onCorrect"];
}) {
  const flags = onCorrect ? (report.meaning_flags ?? []).filter(f => f.criterion_id === finding.criterion_id) : [];
  const corrections = onCorrect ? (report.corrections ?? []).filter(c => c.criterion_id === finding.criterion_id) : [];
  return (
    <article className="card p-4">
      <header className="mb-2 flex items-start justify-between gap-3">
        <h3 className="text-sm font-semibold">{label ?? finding.criterion_id}</h3>
        <StatusPill status={finding.status} />
      </header>
      <p className="text-sm leading-relaxed text-ink/85">{finding.explanation}</p>
      {finding.resolution && <p className="mt-1 text-xs text-muted">{finding.resolution.replaceAll("_", " ")}</p>}
      {finding.evidence.map(citation => (
        <blockquote key={citation.source_id + citation.quote} className="mt-3 border-l-2 border-accent/60 pl-3">
          <p className="flex gap-2 text-sm text-ink/90"><Quote size={13} className="mt-1 shrink-0 text-accent" />{citation.quote}</p>
          <a href={`#source-${citation.source_id}`} className="mt-1 block text-xs text-muted hover:text-ink">{citation.source_id}</a>
        </blockquote>
      ))}
      {flags.map(flag => (
        <p key={flag.source_id + flag.quote} className="mt-3 flex gap-2 rounded-md bg-warn/10 p-2.5 text-xs text-warn">
          <TriangleAlert size={14} className="mt-0.5 shrink-0" />
          <span>Check meaning ({flag.reasons.join(", ").replaceAll("_", " ")}): “{flag.sentence}”</span>
        </p>
      ))}
      {corrections.map(c => (
        <p key={c.at} className="mt-3 flex gap-2 rounded-md bg-good/10 p-2.5 text-xs text-good">
          <UserCheck size={14} className="mt-0.5 shrink-0" />
          <span>Your decision: {statusText(c.human_status)} (AI: {c.ai_status ? statusText(c.ai_status) : "none"}). {c.reason}</span>
        </p>
      ))}
      {onCorrect && report.run_id && <Decision onSave={(s, r) => onCorrect(finding.criterion_id, s, r)} />}
    </article>
  );
}

function Decision({ onSave }: { onSave: (status: Status, reason: string) => void }) {
  const [status, setStatus] = useState<Status>("needs_verification");
  const [reason, setReason] = useState("");
  return (
    <div className="mt-4 flex flex-wrap gap-2 border-t border-line pt-3">
      <select aria-label="Your decision" className="field w-auto" value={status} onChange={e => setStatus(e.target.value as Status)}>
        {STATUSES.map(s => <option key={s} value={s}>{statusText(s)}</option>)}
      </select>
      <input aria-label="Reason" className="field min-w-48 flex-1" maxLength={500} placeholder="Reason (10+ characters)"
             value={reason} onChange={e => setReason(e.target.value)} />
      <button className="btn-ghost" disabled={reason.trim().length < 10} onClick={() => { onSave(status, reason); setReason(""); }}>
        Save decision
      </button>
    </div>
  );
}

export function Sources({ sources }: { sources: Source[] }) {
  return (
    <div className="space-y-2">
      {sources.map(source => (
        <div key={source.id} id={`source-${source.id}`} className="rounded-md bg-page p-3">
          <p className="mb-1 text-xs text-muted">
            {source.id} · {source.speaker} · lines {source.start_line}–{source.end_line}{source.start_time ? ` · ${source.start_time}` : ""}
          </p>
          <p className="whitespace-pre-wrap text-sm">{source.text}</p>
        </div>
      ))}
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <details className="card group p-4">
      <summary className="flex cursor-pointer list-none items-center gap-2 text-sm font-medium">
        <ChevronRight size={15} className="transition-transform group-open:rotate-90" /> {title}
      </summary>
      <div className="mt-3 space-y-3">{children}</div>
    </details>
  );
}

function Notice({ children }: { children: ReactNode }) {
  return <p className="rounded-md border border-line bg-raised px-3 py-2 text-xs text-muted">{children}</p>;
}
