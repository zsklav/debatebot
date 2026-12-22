"""Owner-only operational measurements; feedback is never called accuracy."""

import math
from collections import defaultdict
from .metrics import usage_totals


def percentile(values, fraction):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * fraction) - 1)]


def summarize(rows, reports):
    models, stages = defaultdict(list), defaultdict(list)
    seconds, all_metrics = [], []
    human_total, human_agree = 0, 0
    by_id = {report.get("run_id"): report for report in reports}
    unresolved_dispatches = 0
    for row in rows:
        report = by_id.get(row.get("run_id"), {})
        metrics = row["checkpoint"].get("metrics", report.get("audit", {}).get("model_metrics", []))
        if not row["demo"]:
            unresolved_dispatches += len(row["checkpoint"].get("pending", {})) + len(row["checkpoint"].get("uncertain_dispatches", []))
        for metric in metrics:
            if metric.get("requests"):
                models[(metric["provider"], metric["model"])].append(metric)
                all_metrics.append(metric)
    for report in reports:
        audit = report.get("audit", {})
        seconds.append(audit.get("elapsed_seconds", 0))
        for step in (report.get("trace") or {}).get("steps", []):
            if step.get("ms") is not None:
                stages[step["node"]].append(step["ms"])
        latest = {c["criterion_id"]: c for c in report.get("corrections", [])}
        for correction in latest.values():
            human_total += 1
            human_agree += correction["ai_status"] == correction["human_status"]
    done = [r for r in rows if r["status"] not in {"queued", "running", "cancelled"}]
    usage = usage_totals(all_metrics)
    if unresolved_dispatches:
        usage.update(cost_complete=False, tokens_complete=False)
    return {"jobs": len(rows), "complete": sum(r["status"] == "complete" for r in rows),
            "failed_or_partial": sum(r["status"] in {"failed", "partial"} for r in rows),
            "failure_rate": sum(r["status"] in {"failed", "partial"} for r in done) / len(done) if done else None,
            "cache_hits": sum(r["cache_hits"] for r in rows),
            "latency_seconds": {"p50": percentile(seconds, .5), "p95": percentile(seconds, .95)},
            "usage": usage, "unresolved_dispatches": unresolved_dispatches,
            "models": [{"provider": provider, "model": model, "requests": sum(m["requests"] for m in values),
                "api_failures": sum(m.get("api_succeeded") is False for m in values),
                "p95_seconds": percentile([m["seconds"] for m in values if m.get("seconds") is not None], .95)}
                for (provider, model), values in models.items()],
            "stages": [{"node": node, "mean_ms": round(sum(values)/len(values))} for node, values in stages.items()],
            "human_review": {"reviewed_claims": human_total, "matching_labels": human_agree,
                "note": "Voluntary human corrections are a selected sample, not benchmark accuracy."},
            "scope": "Latest 100 unexpired jobs for your account. Live and sample runs are reported separately. Latency is the latest recorded graph attempt; usage includes recorded previous attempts."}
