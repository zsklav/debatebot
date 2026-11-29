import { ArrowRight, CircleCheck, CircleSlash, CircleX, MessageCircleQuestion, ShieldCheck, Wrench } from "lucide-react";
import type { Report, Source, Trace } from "../types";

// Makes the hidden work visible: the LangGraph steps, what hybrid RAG search found
// for each skill, which outputs passed the code's quote check, and what code corrected.

export default function HowItWorked({ report }: { report: Report }) {
  const trace = report.trace;
  if (!trace) return null;
  const sources = Object.fromEntries(report.sources.map(s => [s.id, s]));
  const labels = Object.fromEntries(report.criteria.map(c => [c.id, c.label]));
  return (
    <section className="card space-y-6 p-5">
      <h3 className="text-base font-semibold">How it worked</h3>
      <Graph steps={trace.steps} />
      <Retrieval retrieval={trace.retrieval} sources={sources} labels={labels} />
      <Checks trace={trace} labels={labels} />
    </section>
  );
}

function Graph({ steps }: { steps: Trace["steps"] }) {
  return (
    <div>
      <Heading title="LangGraph run" note="Each box is a node in a StateGraph. Arrows after the reviewers and the judge are conditional edges." />
      <div className="flex flex-wrap items-stretch gap-2">
        {steps.map((step, i) => (
          <div key={step.node} className="flex items-center gap-2">
            <div title={step.reason} className={`min-w-32 rounded-md border px-3 py-2 ${step.status === "skipped" ? "border-dashed border-line text-muted" : step.status === "failed" ? "border-warn/50" : "border-line bg-raised"}`}>
              <p className="flex items-center gap-1.5 text-xs font-medium">
                {step.status === "ok" ? <CircleCheck size={13} className="text-good" /> : step.status === "failed" ? <CircleX size={13} className="text-warn" /> : <CircleSlash size={13} />}
                {step.label}
              </p>
              <p className="mt-0.5 text-[11px] text-muted">{step.status === "skipped" ? `skipped: ${step.reason}` : `${step.ms ?? 0} ms`}</p>
            </div>
            {i < steps.length - 1 && <ArrowRight size={14} className="shrink-0 text-muted" />}
          </div>
        ))}
      </div>
    </div>
  );
}

function Retrieval({ retrieval, sources, labels }: { retrieval: Trace["retrieval"]; sources: Record<string, Source>; labels: Record<string, string> }) {
  if (!retrieval.criteria?.length) return null;
  return (
    <div>
      <Heading title="Hybrid RAG search"
               note={`${retrieval.indexed ?? 0} candidate answers embedded with ${retrieval.embedding_model ?? "the local model"} into a fresh in-memory Qdrant collection. Each answer is searched together with the question before it.`} />
      <div className="space-y-4">
        {retrieval.criteria.map(c => (
          <div key={c.criterion_id} className="rounded-md bg-page p-3">
            <p className="mb-2 text-sm font-medium">{labels[c.criterion_id] ?? c.criterion_id}</p>
            <div className="grid gap-3 md:grid-cols-3">
              <Ranking title="By meaning" hint="cosine, BGE + Qdrant" items={c.dense.map(r => ({ id: r.id, value: r.score.toFixed(2) }))} kept={c.kept} sources={sources} />
              <Ranking title="By exact words" hint="BM25" items={c.words.map(r => ({ id: r.id, value: r.score.toFixed(2) }))} kept={c.kept} sources={sources} />
              <Ranking title="Merged" hint="reciprocal rank fusion, top 3 kept" items={c.fused.map((id, i) => ({ id, value: `#${i + 1}` }))} kept={c.kept} sources={sources} />
            </div>
          </div>
        ))}
      </div>
      {!!retrieval.added_context?.length && (
        <p className="mt-2 text-xs text-muted">
          Added for context, never counted as proof: {retrieval.added_context.map(id => `${id} (${sources[id]?.speaker ?? "source"})`).join(", ")}.
        </p>
      )}
    </div>
  );
}

function Ranking({ title, hint, items, kept, sources }: {
  title: string; hint: string; items: { id: string; value: string }[]; kept: string[]; sources: Record<string, Source>;
}) {
  return (
    <div>
      <p className="text-xs font-medium">{title} <span className="font-normal text-muted">· {hint}</span></p>
      <ol className="mt-1.5 space-y-1">
        {items.length ? items.map(item => (
          <li key={item.id} title={sources[item.id]?.text}
              className={`flex items-baseline gap-2 rounded px-2 py-1 text-xs ${kept.includes(item.id) ? "bg-accent/10 text-ink" : "text-muted"}`}>
            <span className="shrink-0 tabular-nums">{item.value}</span>
            <span className="truncate">{sources[item.id]?.text ?? item.id}</span>
          </li>
        )) : <li className="px-2 py-1 text-xs text-muted">No shared words</li>}
      </ol>
    </div>
  );
}

function Checks({ trace, labels }: { trace: Trace; labels: Record<string, string> }) {
  return (
    <div>
      <Heading title="Checks done by code, not by a model" note="An output whose quotes are not found word for word in a candidate answer is thrown away." />
      <ul className="space-y-1.5">
        {trace.quote_checks.map((c, i) => (
          <li key={i} className="flex items-start gap-2 text-xs">
            {c.passed ? <ShieldCheck size={14} className="mt-px shrink-0 text-good" /> : <CircleX size={14} className="mt-px shrink-0 text-warn" />}
            <span><span className="font-medium text-ink">{c.who}</span><span className="text-muted"> · {c.quotes} quoted · {c.detail}</span></span>
          </li>
        ))}
        {trace.judge_adjustments.map(a => (
          <li key={a.criterion_id} className="flex items-start gap-2 text-xs">
            <Wrench size={14} className="mt-px shrink-0 text-accent" />
            <span className="text-muted">
              <span className="font-medium text-ink">{labels[a.criterion_id] ?? a.criterion_id}</span>: the judge said “{a.from.replaceAll("_", " ")}”, but the
              two reviewers gave different statuses, so code set “{a.to.replaceAll("_", " ")}”.
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function FollowUps({ report }: { report: Report }) {
  if (!report.follow_ups?.length) return null;
  const labels = Object.fromEntries(report.criteria.map(c => [c.id, c.label]));
  return (
    <section className="card p-5">
      <h3 className="mb-1 flex items-center gap-2 text-base font-semibold"><MessageCircleQuestion size={17} className="text-accent" /> Ask in the next round</h3>
      <p className="mb-3 text-xs text-muted">Written only for skills that need verification. Each one builds on the candidate's exact words.</p>
      <ol className="space-y-3">
        {report.follow_ups.map((q, i) => (
          <li key={i} className="rounded-md bg-page p-3">
            <p className="text-sm">{q.question}</p>
            <p className="mt-1.5 text-xs text-muted">{labels[q.criterion_id] ?? q.criterion_id} · builds on “{q.quote}”</p>
          </li>
        ))}
      </ol>
    </section>
  );
}

function Heading({ title, note }: { title: string; note: string }) {
  return (
    <div className="mb-2">
      <p className="text-sm font-semibold">{title}</p>
      <p className="text-xs text-muted">{note}</p>
    </div>
  );
}
