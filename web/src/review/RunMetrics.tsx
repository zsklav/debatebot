import type { Report } from "../types";

export default function RunMetrics({ report }: { report: Report }) {
  const usage = report.audit.usage as { reported_cost_usd: number; cost_complete: boolean; reported_total_tokens: number; tokens_complete: boolean } | undefined;
  if (!usage) return null;
  return <div className="flex flex-wrap gap-x-5 gap-y-1 text-xs text-muted" aria-label="Run measurements">
    <span>{report.audit.elapsed_seconds}s processing</span>
    <span>{report.audit.model_requests} recorded model calls</span>
    {typeof report.audit.unconfirmed_dispatches === "number" && report.audit.unconfirmed_dispatches > 0
      && <span>{report.audit.unconfirmed_dispatches} interrupted calls with unknown billing</span>}
    <span>{usage.tokens_complete ? usage.reported_total_tokens.toLocaleString() : "Unknown"} tokens</span>
    <span>{report.demo ? "Sample · no external model cost" : usage.cost_complete
      ? `$${usage.reported_cost_usd === 0 ? "0.00" : usage.reported_cost_usd.toPrecision(4)} reported LLM cost`
      : "LLM cost unavailable or incomplete"}</span>
  </div>;
}
