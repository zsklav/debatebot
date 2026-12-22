"""Provider-reported usage; missing billing data must never be presented as zero."""


def model_metrics(adapters):
    records = []
    for index, adapter in enumerate(adapters):
        usage = getattr(adapter, "usage", {})
        records.append({"role": ("reviewer_1", "reviewer_2", "judge", "follow_up")[index],
                        "model": adapter.route.model, "provider": adapter.route.provider,
                        "requests": adapter.requests,
                        "seconds": getattr(adapter, "elapsed_seconds", None),
                        "api_succeeded": getattr(adapter, "api_succeeded", None),
                        "prompt_tokens": usage.get("prompt_tokens"),
                        "completion_tokens": usage.get("completion_tokens"),
                        "total_tokens": usage.get("total_tokens", adapter.tokens),
                        "cost_usd": usage.get("cost_usd")})
    return records


def usage_totals(records):
    attempted = [r for r in records if r["requests"]]
    costs = [r["cost_usd"] for r in attempted if r.get("cost_usd") is not None]
    tokens = [r["total_tokens"] for r in attempted if r.get("total_tokens") is not None]
    return {"reported_cost_usd": round(sum(costs), 10),
            "cost_complete": len(costs) == len(attempted),
            "cost_missing_requests": sum(r["requests"] for r in attempted if r.get("cost_usd") is None),
            "reported_total_tokens": sum(tokens),
            "tokens_complete": len(tokens) == len(attempted)}
