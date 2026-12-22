"""Review evaluation: compare the Review Council with a human answer key.

    python -m tools.review_eval --humans            # agreement between labellers, 0 model calls
    python -m tools.review_eval                     # plan only, 0 model calls
    python -m tools.review_eval --live --max-requests 30
    python -m tools.review_eval --live --run run2   # same cases again, to check stability
    python -m tools.review_eval --report            # score saved runs, 0 model calls

Design decisions are in eval/README.md. Results are a small development test,
not an accuracy claim.
"""

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import hashlib
import math
import os
import tempfile
from pathlib import Path
import re
import time

from app.core.paths import ROOT
from app.review.models import Criterion, ReviewInput

STATUSES = ("demonstrated", "needs_verification", "not_assessed")
SYSTEMS = ("reviewer_1", "reviewer_2", "council")
STOP_CODES = ("401", "402", "403", "404", "429")
EVAL = ROOT / "eval"
KEY = "vanshikha"


def load_cases(path=EVAL / "cases.json"):
    cases = json.loads(Path(path).read_text(encoding="utf-8"))["cases"]
    for case in cases:
        review_input(case)  # Same limits as the application.
    return cases


def load_suite(suite="all"):
    cases = load_cases() if suite != "extended" else []
    if suite != "development":
        cases += load_cases(EVAL / "extended_cases.json")
    if len({c["id"] for c in cases}) != len(cases):
        raise ValueError("Duplicate evaluation case IDs")
    return cases


def load_labels(folder=EVAL):
    """Every labels_<name>.json file, as {name: {case_id: status}}."""
    out = {}
    for path in sorted(Path(folder).glob("labels_*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        labels = {}
        for case_id, label in data["labels"].items():
            if label.get("review_status") in {"pending", "draft"}:
                continue
            if case_id.startswith("extended-") and label.get("review_status") != "human_reviewed":
                continue
            if label["status"] not in STATUSES:
                raise ValueError(f"Invalid human label for {case_id}")
            labels[case_id] = label["status"]
        out[data["labeller"]] = labels
    return out


def review_input(case):
    return ReviewInput(transcript=case["transcript"], job_description=case["job_description"],
                       resume=case.get("resume", ""), criteria=[Criterion(**case["criterion"])])


def kappa(a, b):
    """Cohen's kappa: agreement with the part expected by luck removed."""
    n = len(a)
    if n == 0:
        return None
    observed = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    chance = sum(ca[s] * cb[s] for s in STATUSES) / (n * n)
    return 1.0 if chance == 1 else round((observed - chance) / (1 - chance), 3)


GENERIC = {"explain", "using", "interview", "evidence", "implemented", "and", "the", "of", "a", "an", "how",
           "what", "were", "was", "why", "where", "it", "does", "do", "not", "with", "from", "used", "made",
           "choices", "using", "mechanism", "trade-offs", "limitations", "correctly", "actual"}
ACTION = re.compile(r"\bI (added|wrote|used|built|set|ran|lock|locked|implemented|created|made|delete|deleted|changed|load tested)\b")
DOUBT = re.compile(r"\b(never|not|didn't|did not|teammate|planned|plan to|i think|not sure|copied|would)\b", re.I)


def words(text):
    return set(re.findall(r"[a-z][a-z0-9_.-]*", text.lower()))


def baseline_rule(case):
    """No-AI baseline: a fixed keyword rule. It sees only Candidate lines, like the council.

    demonstrated: mentions the topic, uses a number, says "I <did something>", and has no doubt words.
    needs_verification: mentions the topic at all. not_assessed: does not mention it.
    Written after the cases existed, so it may score a little better than on new data.
    """
    lines = [line.split(":", 1)[1] for line in case["transcript"].splitlines() if line.startswith("Candidate:")]
    said = " ".join(lines)
    topic = words(case["criterion"]["label"] + " " + case["criterion"]["description"]) - GENERIC
    stems = {w[:5] for w in topic if len(w) > 3}
    mentions = any(w[:5] in stems for w in words(said) if len(w) > 3)
    if mentions and re.search(r"\d", said) and ACTION.search(said) and not DOUBT.search(said):
        return "demonstrated"
    return "needs_verification" if mentions else "not_assessed"


def median(values):
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    middle = len(values) // 2
    return values[middle] if len(values) % 2 else round((values[middle - 1] + values[middle]) / 2, 2)


def percentile(values, fraction):
    values = sorted(v for v in values if v is not None)
    return values[max(0, math.ceil(len(values) * fraction) - 1)] if values else None


def compare(key, predicted):
    """Score predictions against the key. Cases with no prediction are counted, not scored as wrong."""
    shared = sorted(case_id for case_id in key if predicted.get(case_id))
    a = [key[c] for c in shared]
    b = [predicted[c] for c in shared]
    per_class = {}
    for status in STATUSES:
        tp = sum(x == y == status for x, y in zip(a, b))
        fp = sum(x != status and y == status for x, y in zip(a, b))
        fn = sum(x == status and y != status for x, y in zip(a, b))
        per_class[status] = {"support": a.count(status), "precision": tp / (tp + fp) if tp + fp else 0,
                             "recall": tp / (tp + fn) if tp + fn else 0,
                             "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0}
    agree = sum(x == y for x, y in zip(a, b))
    return {
        "scored": len(shared), "missing": len(key) - len(shared),
        "agree": agree, "kappa": kappa(a, b),
        "accuracy": agree / len(shared) if shared else None,
        "completion_rate": len(shared) / len(key) if key else None,
        "macro_f1": sum(v["f1"] for v in per_class.values()) / len(STATUSES) if shared else None,
        "per_class": per_class,
        "overclaim": [c for c in shared if predicted[c] == "demonstrated" and key[c] != "demonstrated"],
        "underclaim": [c for c in shared if key[c] == "demonstrated" and predicted[c] != "demonstrated"],
        "confusion": dict(sorted(Counter(f"{key[c]} -> {predicted[c]}" for c in shared).items())),
    }


def outputs(report, criterion_id):
    """Status from each system in one council report, or None when that system gave nothing valid."""
    found = dict.fromkeys(SYSTEMS)
    for review in report.get("reviews", []):
        name = review["reviewer_id"].casefold().replace(" ", "_")
        found[name] = next((f["status"] for f in review["findings"] if f["criterion_id"] == criterion_id), None)
    if report.get("final"):
        found["council"] = next((f["status"] for f in report["final"]["findings"] if f["criterion_id"] == criterion_id), None)
    return found


def run_case(case, adapters, evaluate):
    started = time.monotonic()
    report = evaluate(review_input(case), adapters)
    audit = report.get("audit") or {}
    failures = audit.get("failure_kinds", {})
    tokens = [t for t in audit.get("reported_tokens", []) if isinstance(t, (int, float))]
    return {"status": report["status"], "outputs": outputs(report, case["criterion"]["id"]),
            "model_requests": audit.get("model_requests", 0), "failure_kinds": failures,
            "seconds": round(time.monotonic() - started, 4), "tokens": sum(tokens) if tokens else None,
            "model_metrics": audit.get("model_metrics", []), "usage": audit.get("usage"),
            "step_timings": {s["node"]: s.get("ms") for s in report.get("trace", {}).get("steps", [])},
            "case_hash": fingerprint(case), "policy_version": audit.get("policy_version"),
            "embedding_model": report.get("trace", {}).get("retrieval", {}).get("embedding_model"),
            "stopped": any(f" {code}" in " ".join(failures.values()) for code in STOP_CODES)}


def system_lines(name, s):
    lines = [f"  {name:<11} overclaim={len(s['overclaim'])} {s['overclaim'] or ''}",
             f"  {'':<11} underclaim={len(s['underclaim'])} {s['underclaim'] or ''}",
             f"  {'':<11} agree={s['agree']}/{s['scored']} kappa={s['kappa']} no_result={s['missing']}"]
    lines.append(f"  {'':<11} accuracy={s['accuracy']} macro_f1={s['macro_f1']} completion_rate={s['completion_rate']}")
    for kind, count in s["confusion"].items():
        if kind.split(" -> ")[0] != kind.split(" -> ")[1]:
            lines.append(f"  {'':<11}   wrong: {kind} x{count}")
    return lines


def report_data(saved, key, cases=None):
    """Complete-case accuracy uses one shared set; per-system missing results stay visible."""
    allowed = {c["id"] for c in cases} if cases is not None else set(key)
    key = {k: v for k, v in key.items() if k in allowed}
    result = {"cases": len(allowed), "human_labelled": len(key),
              "human_labels_pending": len(allowed - set(key)), "runs": {},
              "scope": "Synthetic development data. Draft labels are excluded. Shared cases control missing-result bias. "
                       "Single-model baselines reuse the initial reviewers on identical evidence; budgets are unequal. "
                       "Reviewer API latency is a component measurement, not a standalone end-to-end benchmark."}
    if cases:
        result["keyword_baseline"] = compare(key, {c["id"]: baseline_rule(c) for c in cases})
    for run, run_cases in saved.get("runs", {}).items():
        rows = {k: v for k, v in run_cases.items() if k in allowed}
        predictions = {s: {k: c["outputs"].get(s) for k, c in rows.items()} for s in SYSTEMS}
        common = sorted(k for k in key if all(predictions[s].get(k) for s in SYSTEMS))
        shared_key = {k: key[k] for k in common}
        attempts = [a for c in rows.values() for a in c.get("attempts", [c])]
        complete = [c for c in rows.values() if c.get("status") == "complete"]
        metrics = [m for a in attempts for m in a.get("model_metrics", []) if m.get("requests")]
        known_cost = sum(m["cost_usd"] for m in metrics if m.get("cost_usd") is not None)
        total_requests = sum(c.get("model_requests", 0) for c in attempts)
        cost_known_requests = sum(m["requests"] for m in metrics if m.get("cost_usd") is not None)
        role_metrics = {}
        for system in SYSTEMS:
            entries = metrics if system == "council" else [m for m in metrics if m["role"] == system]
            times = [c.get("seconds") for c in complete] if system == "council" else [m.get("seconds") for m in entries]
            role_metrics[system] = {"latency_scope": "complete council end-to-end" if system == "council" else "reviewer API call only",
                                    "p50_seconds": median(times), "p95_seconds": percentile(times, .95),
                                    "api_successes": sum(m.get("api_succeeded") is True for m in entries),
                                    "api_failures": sum(m.get("api_succeeded") is False for m in entries),
                                    "api_outcome_unknown": sum(m.get("api_succeeded") is None for m in entries),
                                    "reported_cost_usd": round(sum(m["cost_usd"] for m in entries if m.get("cost_usd") is not None), 10),
                                    "cost_missing_requests": sum(m["requests"] for m in entries if m.get("cost_usd") is None),
                                    "reported_tokens": sum(m["total_tokens"] for m in entries if m.get("total_tokens") is not None)}
        result["runs"][run] = {"attempted_cases": len(rows), "complete_councils": len(complete),
                                "shared_case_ids": common,
                                "systems": {s: compare(key, predictions[s]) for s in SYSTEMS},
                                "paired": {s: compare(shared_key, predictions[s]) for s in SYSTEMS},
                                "model_requests_all_attempts": total_requests,
                                "reported_cost_usd": round(known_cost, 10),
                                "cost_missing_requests": max(0, total_requests - cost_known_requests),
                                "performance": role_metrics}
        cohorts = {}
        for case_id, row in rows.items():
            # Historical batches sometimes changed models inside a run. Show each cohort,
            # rather than implying the pooled result describes one fixed configuration.
            models = row.get("models") or saved.get("run_metadata", {}).get(run, {}).get("models") or saved.get("models") or []
            # Older records stored just model IDs; newer ones stored route dictionaries.
            model_ids = [m.get("model") if isinstance(m, dict) else m for m in models]
            cohort_id = fingerprint(model_ids)[:12]
            cohort = cohorts.setdefault(cohort_id, {"models": model_ids, "case_ids": [], "paired": {}})
            cohort["case_ids"].append(case_id)
        for cohort in cohorts.values():
            ids = [k for k in common if k in cohort["case_ids"]]
            cohort["shared_case_ids"] = ids
            cohort["paired"] = {s: compare({k: key[k] for k in ids}, predictions[s]) for s in SYSTEMS}
        result["runs"][run]["cohorts"] = cohorts
        result["runs"][run]["mixed_models"] = len(cohorts) > 1
        result["runs"][run]["legacy_attempt_history"] = run not in saved.get("run_metadata", {})
    return result


def report_text(saved, key, cases=None):
    summary = report_data(saved, key, cases)
    allowed = {c["id"] for c in cases} if cases is not None else set(key)
    key = {k: v for k, v in key.items() if k in allowed}
    lines = [f"Synthetic development evaluation: {summary['cases']} cases; {summary['human_labelled']} human-labelled; "
             f"{summary['human_labels_pending']} labels pending. Not a production accuracy or fairness claim.", ""]
    if cases:
        lines.append("[no-AI baseline: keyword rule, 0 model calls]")
        lines += system_lines("rule", compare(key, {c["id"]: baseline_rule(c) for c in cases}))
        lines.append("")
    runs = saved.get("runs", {})
    for run, run_cases in runs.items():
        run_cases = {k: v for k, v in run_cases.items() if k in allowed}
        complete = [c for c in run_cases.values() if c.get("status") == "complete"]
        lines.append(f"[{run}]  model requests: {sum(c['model_requests'] for c in run_cases.values())}; "
                     f"complete councils: {len(complete)}/{len(run_cases)}; "
                     f"median seconds per complete review: {median(c.get('seconds') for c in complete)}; "
                     f"median tokens: {median(c.get('tokens') for c in complete)}")
        for system in SYSTEMS:
            predicted = {case_id: c["outputs"][system] for case_id, c in run_cases.items()}
            lines += system_lines(system, compare(key, predicted))
        paired = summary["runs"][run]
        lines.append(f"  Shared completed, human-labelled cases: {len(paired['shared_case_ids'])}")
        for system in SYSTEMS:
            lines += system_lines(system, paired["paired"][system])
            p = paired["performance"][system]
            lines.append(f"  {system}: p50={p['p50_seconds']}s p95={p['p95_seconds']}s ({p['latency_scope']}); "
                         f"API successes={p['api_successes']}, failures={p['api_failures']}; reviewer timings include failed attempts")
        lines.append(f"  Billing known subtotal across all attempts: USD {paired['reported_cost_usd']}; "
                     f"unknown billing for {paired['cost_missing_requests']} requests; requests={paired['model_requests_all_attempts']}")
        if paired["legacy_attempt_history"]:
            lines.append("  Legacy results: retry history and billing cannot be reconstructed; request totals are a lower bound.")
        if paired["mixed_models"]:
            lines.append("  Mixed model configurations: pooled numbers are exploratory. Compare the cohorts below separately.")
            for cohort in paired["cohorts"].values():
                lines.append(f"  Cohort {cohort['models']}: {len(cohort['shared_case_ids'])} shared labelled cases")
                for system in SYSTEMS:
                    lines += system_lines(system, cohort["paired"][system])
        lines.append("")
    if len(runs) >= 2:
        first, second = list(runs)[:2]
        metadata = saved.get("run_metadata", {})
        if first in metadata and second in metadata and metadata[first] != metadata[second]:
            return "\n".join(lines + ["Stability not compared: run configurations differ.", summary["scope"]])
        shared = [c for c in runs[first] if c in allowed and c in runs[second]
                  and runs[first][c]["outputs"]["council"] and runs[second][c]["outputs"]["council"]]
        same = sum(runs[first][c]["outputs"]["council"] == runs[second][c]["outputs"]["council"] for c in shared)
        lines.append(f"Stability: council gave the same status in {same} of {len(shared)} cases across {first} and {second}.")
    return "\n".join(lines + [summary["scope"]])


def meaning_check_text(cases, key):
    """Stress test, 0 model calls: pretend the AI said 'demonstrated' and quoted every
    Candidate answer. Would the meaning check warn? Good on wrong cases, bad on right ones."""
    from app.review.evidence import prepare_transcript
    from app.review.meaning import meaning_flags

    caught, alarms = [], []
    for case in cases:
        if case["id"] not in key:
            continue
        sources = prepare_transcript(case["transcript"], case.get("resume", ""))
        quotes = [{"source_id": s.id, "quote": s.text} for s in sources if s.speaker == "Candidate"]
        finding = {"criterion_id": case["criterion"]["id"], "status": "demonstrated", "evidence": quotes}
        flagged = bool(meaning_flags([finding], sources))
        (alarms if key[case["id"]] == "demonstrated" else caught).append((case["id"], flagged))
    lines = ["[meaning check stress test: every answer quoted as 'demonstrated', 0 model calls]",
             f"  wrong 'demonstrated' warned: {sum(f for _, f in caught)}/{len(caught)}  "
             f"missed: {[c for c, f in caught if not f]}",
             f"  false alarms on real 'demonstrated': {sum(f for _, f in alarms)}/{len(alarms)}  "
             f"{[c for c, f in alarms if f]}"]
    return "\n".join(lines)


def humans_text(labels, key):
    lines = []
    for name, theirs in labels.items():
        if name == key:
            continue
        shared = sorted(set(labels[key]) & set(theirs))
        a = [labels[key][c] for c in shared]
        b = [theirs[c] for c in shared]
        lines.append(f"{key} vs {name}: agree {sum(x == y for x, y in zip(a, b))}/{len(shared)}, kappa {kappa(a, b)}")
        lines += [f"  {c}: {key}={labels[key][c]} {name}={theirs[c]}" for c in shared if labels[key][c] != theirs[c]]
    return "\n".join(lines) or "Only one labeller."


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def record_attempt(done, case_id, result):
    """Never combine outputs from different attempts into an apparently complete council."""
    previous = done.get(case_id)
    history = previous.get("attempts", [{k: v for k, v in previous.items() if k != "attempts"}]) if previous else []
    done[case_id] = {**result, "attempts": [*history, result]}


def save_results(path, saved):
    """Atomic replacement prevents an interrupted write from corrupting completed runs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=path.name + ".", suffix=".tmp", delete=False) as handle:
        json.dump(saved, handle, indent=2, allow_nan=False)
        handle.write("\n")
        temporary = handle.name
    os.replace(temporary, path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, default=ROOT / ".data/review_eval_v3.json")
    parser.add_argument("--live", action="store_true", help="Send cases to the configured free models")
    parser.add_argument("--max-requests", type=int, default=9, help="Hard cap on model requests (3 per case)")
    parser.add_argument("--run", default="run1", help="Run name; use a second name to check stability")
    parser.add_argument("--report", action="store_true", help="Score saved runs; no model request")
    parser.add_argument("--humans", action="store_true", help="Agreement between labellers; no model request")
    parser.add_argument("--suite", choices=("development", "extended", "all"), default="all")
    parser.add_argument("--label-sheet", type=Path, help="Write blank labels for an independent human; no model calls")
    parser.add_argument("--labeller", default=KEY, help="Human answer key or labeller name for the blank sheet")
    parser.add_argument("--export-json", type=Path, help="Write machine-readable metrics in report mode")
    parser.add_argument("--export-markdown", type=Path, help="Write the comparison report in report mode")
    args = parser.parse_args(argv)

    if args.max_requests < 0:
        parser.error("--max-requests must be nonnegative")
    cases = load_suite(args.suite)
    labels = load_labels()
    key = {k: v for k, v in labels.get(args.labeller, {}).items() if k in {c['id'] for c in cases}}
    if args.label_sheet:
        if args.label_sheet.exists():
            parser.error("Label sheet already exists; choose another filename")
        args.label_sheet.parent.mkdir(parents=True, exist_ok=True)
        args.label_sheet.write_text(json.dumps({"labeller": args.labeller, "labels": {
            c["id"]: {"status": None, "reason": "", "review_status": "pending"} for c in cases}}, indent=2) + "\n", encoding="utf-8")
        print(f"Blank sheet written for {len(cases)} cases. Review independently; draft model labels are not a key.")
        return
    saved = json.loads(args.output.read_text(encoding="utf-8")) if args.output.exists() else {"runs": {}}
    if args.humans:
        if args.labeller not in labels:
            parser.error("No labels found for the requested labeller")
        print(humans_text(labels, args.labeller))
        return
    if args.report:
        text = report_text(saved, key, cases)
        print(text)
        print(meaning_check_text(cases, key))
        for path, content in ((args.export_json, json.dumps(report_data(saved, key, cases), indent=2) + "\n"),
                              (args.export_markdown, "# DebateBot evaluation\n\n```text\n" + text + "\n```\n")):
            if path:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
        return
    done = saved["runs"].setdefault(args.run, {})
    # Rerun only cases cut short by the provider (limits, outages). A reviewer whose output
    # failed the quote check is a real result, so rerunning it would only waste requests.
    def unfinished(case_id):
        result = done.get(case_id)
        return result is None or any("ReviewProviderError" in kind for kind in result["failure_kinds"].values())
    todo = [c for c in cases if unfinished(c["id"])][: max(args.max_requests // 3, 0)]
    print(f"{len(cases)} cases; {len(key)} human labels; {len(cases) - len(key)} pending; "
          f"{len(done)} attempted in {args.run}; next {len(todo)} cases, up to {3 * len(todo)} model requests.")
    if not args.live:
        print("Dry run: no model request sent. Add --live to run.")
        return

    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    # This CLI only runs zero-price OpenRouter routes, regardless of the app's policy.
    os.environ["POST_REVIEW_FREE_ONLY"] = "1"
    from app.review.council import evaluate
    from app.review.providers import ModelAdapter, configuration

    routes = configuration()  # Enforces the free-only policy before any request.
    from app.review.council import POLICY
    from app.review.evidence import RETRIEVAL
    from app.review.embedding import LocalEmbedder
    signature = {"models": [route.public() for route in routes], "suite_hash": fingerprint(cases),
                 "policy_hash": fingerprint(POLICY), "retrieval": RETRIEVAL, "embedding_model": LocalEmbedder.model_name,
                 "harness_version": 3}
    metadata = saved.setdefault("run_metadata", {})
    if (done and args.run not in metadata) or (args.run in metadata and metadata[args.run] != signature):
        parser.error("This run uses an older or different configuration. Choose a new --run name (or output file).")
    metadata[args.run] = signature
    saved["models"] = [route.public() for route in routes]
    for case in todo:
        result = run_case(case, [ModelAdapter(route) for route in routes], evaluate)
        result["models"] = [route.model for route in routes]  # Models can change between batches.
        record_attempt(done, case["id"], result)
        saved["recorded_at"] = datetime.now(timezone.utc).isoformat()
        save_results(args.output, saved)
        print(f"{case['id']}: {result['status']} {result['outputs']} {result['failure_kinds'] or ''}")
        if result["stopped"]:
            print("Stopped: provider limit, unavailable model or auth error. Resolve the cause before resuming.")
            break
    print()
    print(report_text(saved, key, cases))


if __name__ == "__main__":
    main()
