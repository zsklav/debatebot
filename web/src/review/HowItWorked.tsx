import { ArrowRight, Check, CircleSlash, MessageCircleQuestion, ShieldCheck, ShieldX, Wrench } from "lucide-react";
import type { Report, Source, Trace } from "../types";

// Pipeline view: graph steps, retrieval rankings and validation results from the report trace.

export default function Pipeline({ report }: { report: Report }) {
  const trace = report.trace;
  if (!trace) return null;
  const sources = Object.fromEntries(report.sources.map(s => [s.id, s]));
  const labels = Object.fromEntries(report.criteria.map(c => [c.id, c.label]));
  return (
    <section className="card space-y-5 p-5">
      <h3 className="text-sm font-semibold">Pipeline</h3>
      <Steps steps={trace.steps} />
      <Retrieval retrieval={trace.retrieval} sources={sources} labels={labels} />
      <Validation trace={trace} labels={labels} />
    </section>
  );
}

function Steps({ steps }: { steps: Trace["steps"] }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      {steps.map((step, i) => (
        <div key={step.node} className="flex items-center gap-2">
          <span title={step.reason}
                className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs ${
                  step.status === "skipped" ? "border-dashed border-line text-muted"
                  : step.status === "failed" ? "border-warn/50 text-warn" : "border-line bg-raised"}`}>
            {step.status === "skipped" ? <CircleSlash size={12} /> : <Check size={12} className={step.status === "ok" ? "text-good" : ""} />}
            {step.label}
            {step.status !== "skipped" && <span className="text-muted">{step.ms ?? 0}ms</span>}
          </span>
          {i < steps.length - 1 && <ArrowRight size={13} className="text-muted" />}
        </div>
      ))}
    </div>
  );
}

function Retrieval({ retrieval, sources, labels }: { retrieval: Trace["retrieval"]; sources: Record<string, Source>; labels: Record<string, string> }) {
  if (!retrieval.criteria?.length) return null;
  return (
    <div className="space-y-3">
      {retrieval.criteria.map(c => (
        <div key={c.criterion_id} className="rounded-md bg-page p-3">
          <p className="mb-2 text-xs font-medium">{labels[c.criterion_id] ?? c.criterion_id}</p>
          {c.expansion?.attempted && <p className="mb-2 text-xs text-muted">Expanded search: {c.expansion.reason}; {c.expansion.added.length} additional answers kept within the context budget. This is a search heuristic, not a confidence score.</p>}
          <div className="grid gap-3 md:grid-cols-3">
            <Ranking title="Semantic" items={c.dense.map(r => ({ id: r.id, value: r.score.toFixed(2) }))} kept={c.kept} sources={sources} />
            <Ranking title="BM25" items={c.words.map(r => ({ id: r.id, value: r.score.toFixed(2) }))} kept={c.kept} sources={sources} />
            <Ranking title="Fused" items={c.fused.map((id, i) => ({ id, value: `#${i + 1}` }))} kept={c.kept} sources={sources} />
          </div>
        </div>
      ))}
    </div>
  );
}

function Ranking({ title, items, kept, sources }: { title: string; items: { id: string; value: string }[]; kept: string[]; sources: Record<string, Source> }) {
  return (
    <div>
      <p className="text-[11px] uppercase tracking-wide text-muted">{title}</p>
      <ol className="mt-1 space-y-1">
        {items.length ? items.map(item => (
          <li key={item.id} title={sources[item.id]?.text}
              className={`flex items-baseline gap-2 rounded px-2 py-1 text-xs ${kept.includes(item.id) ? "bg-accent/10 text-ink" : "text-muted"}`}>
            <span className="shrink-0 tabular-nums">{item.value}</span>
            <span className="truncate">{sources[item.id]?.text ?? item.id}</span>
          </li>
        )) : <li className="px-2 py-1 text-xs text-muted">—</li>}
      </ol>
    </div>
  );
}

function Validation({ trace, labels }: { trace: Trace; labels: Record<string, string> }) {
  return (
    <ul className="flex flex-wrap gap-x-5 gap-y-1.5 text-xs">
      {trace.quote_checks.map((c, i) => (
        <li key={i} title={c.detail} className="flex items-center gap-1.5">
          {c.passed ? <ShieldCheck size={13} className="text-good" /> : <ShieldX size={13} className="text-warn" />}
          {c.who} <span className="text-muted">{c.passed ? `${c.quotes} verified` : "rejected"}</span>
        </li>
      ))}
      {trace.judge_adjustments.map(a => (
        <li key={a.criterion_id} className="flex items-center gap-1.5">
          <Wrench size={13} className="text-accent" />
          {labels[a.criterion_id] ?? a.criterion_id}
          <span className="text-muted">{a.from.replaceAll("_", " ")} → {a.to.replaceAll("_", " ")}</span>
        </li>
      ))}
    </ul>
  );
}

export function FollowUps({ report }: { report: Report }) {
  if (!report.follow_ups?.length) return null;
  const labels = Object.fromEntries(report.criteria.map(c => [c.id, c.label]));
  return (
    <section className="card p-5">
      <h3 className="mb-3 flex items-center gap-2 text-sm font-semibold"><MessageCircleQuestion size={16} className="text-accent" /> Follow-up questions</h3>
      <ol className="space-y-2">
        {report.follow_ups.map((q, i) => (
          <li key={i} title={`“${q.quote}”`} className="flex items-baseline justify-between gap-4 rounded-md bg-page px-3 py-2.5">
            <span className="text-sm">{q.question}</span>
            <span className="shrink-0 text-xs text-muted">{labels[q.criterion_id] ?? q.criterion_id}</span>
          </li>
        ))}
      </ol>
    </section>
  );
}
