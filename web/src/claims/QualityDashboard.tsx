import { useEffect, useState } from "react";
import { api } from "../api";

type Measurements = {
  jobs: number; complete: number; failed_or_partial: number; failure_rate: number | null; cache_hits: number;
  latency_seconds: { p50: number | null; p95: number | null };
  usage: { reported_cost_usd: number; cost_complete: boolean; reported_total_tokens: number; tokens_complete: boolean };
  models: { provider: string; model: string; requests: number; api_failures: number; p95_seconds: number | null }[];
  stages: { node: string; mean_ms: number }[];
  human_review: { reviewed_claims: number; matching_labels: number; note: string }; scope: string;
  unresolved_dispatches: number;
};

export default function QualityDashboard() {
  const [data, setData] = useState<{ live: Measurements; sample: Measurements } | null>(null);
  const [sample, setSample] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { api<typeof data>("/api/reviews/claims/quality").then(setData).catch(e => setError(e.message)); }, []);
  const selected = sample ? data?.sample : data?.live;
  return <section aria-label="Analysis quality dashboard" className="space-y-4 text-sm">
    <div className="flex items-center gap-3"><h3 className="font-semibold">Analysis measurements</h3>
      <label className="ml-auto text-xs text-muted"><input type="checkbox" checked={sample} onChange={e => setSample(e.target.checked)} /> Sample runs</label>
    </div>
    {error && <p role="alert">{error}</p>}
    {!selected ? <p className="text-muted">Loading measurements…</p> : <>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Metric label="Completed" value={`${selected.complete}/${selected.jobs}`} />
        <Metric label="Failed / partial" value={String(selected.failed_or_partial)} />
        <Metric label="Cache hits" value={String(selected.cache_hits)} />
        <Metric label="Processing p95" value={selected.latency_seconds.p95 === null ? "—" : `${selected.latency_seconds.p95}s`} />
        <Metric label="Processing p50" value={selected.latency_seconds.p50 === null ? "—" : `${selected.latency_seconds.p50}s`} />
        <Metric label="Failure rate" value={selected.failure_rate === null ? "—" : `${Math.round(selected.failure_rate * 100)}%`} />
        <Metric label="Reported tokens" value={selected.usage.tokens_complete ? selected.usage.reported_total_tokens.toLocaleString() : "Incomplete"} />
        <Metric label="Reported LLM cost" value={sample ? "Sample · $0" : selected.usage.cost_complete ? `$${selected.usage.reported_cost_usd.toPrecision(3)}` : "Unavailable / incomplete"} />
      </div>
      {selected.models.length > 0 && <div className="overflow-x-auto"><table className="w-full text-left text-xs">
        <thead><tr className="text-muted"><th className="py-2">Model</th><th>Calls</th><th>API failures</th><th>p95</th></tr></thead>
        <tbody>{selected.models.map(m => <tr key={`${m.provider}/${m.model}`} className="border-t border-line">
          <td className="py-2 pr-3">{m.model}</td><td>{m.requests}</td><td>{m.api_failures}</td><td>{m.p95_seconds === null ? "—" : `${m.p95_seconds}s`}</td>
        </tr>)}</tbody>
      </table></div>}
      {selected.stages.length > 0 && <p className="text-xs text-muted">Mean stage time: {selected.stages.map(s => `${s.node} ${s.mean_ms}ms`).join(" · ")}</p>}
      {selected.unresolved_dispatches > 0 && <p className="text-xs text-warn">{selected.unresolved_dispatches} interrupted dispatches have unknown billing; recorded usage may be incomplete.</p>}
      <p className="text-xs text-muted">Human-reviewed claims: {selected.human_review.reviewed_claims}; matching labels: {selected.human_review.matching_labels}. {selected.human_review.note}</p>
      <p className="text-xs text-muted">{selected.scope}</p>
    </>}
  </section>;
}

function Metric({ label, value }: { label: string; value: string }) {
  return <div className="rounded-md bg-page p-3"><p className="text-xs text-muted">{label}</p><p className="mt-1 font-medium">{value}</p></div>;
}
