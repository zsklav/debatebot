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
from pathlib import Path
import re
import time

from app.core.paths import ROOT
from app.review.models import Criterion, ReviewInput

STATUSES = ("demonstrated", "needs_verification", "not_assessed")
SYSTEMS = ("reviewer_1", "reviewer_2", "council")
STOP_CODES = ("401", "402", "403", "429")
EVAL = ROOT / "eval"
KEY = "vanshikha"


def load_cases(path=EVAL / "cases.json"):
    cases = json.loads(Path(path).read_text(encoding="utf-8"))["cases"]
    for case in cases:
        review_input(case)  # Same limits as the application.
    return cases


def load_labels(folder=EVAL):
    """Every labels_<name>.json file, as {name: {case_id: status}}."""
    out = {}
    for path in sorted(Path(folder).glob("labels_*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        out[data["labeller"]] = {case_id: label["status"] for case_id, label in data["labels"].items()}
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


def compare(key, predicted):
    """Score predictions against the key. Cases with no prediction are counted, not scored as wrong."""
    shared = sorted(case_id for case_id in key if predicted.get(case_id))
    a = [key[c] for c in shared]
    b = [predicted[c] for c in shared]
    return {
        "scored": len(shared), "missing": len(key) - len(shared),
        "agree": sum(x == y for x, y in zip(a, b)), "kappa": kappa(a, b),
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
            "seconds": round(time.monotonic() - started, 2), "tokens": sum(tokens) if tokens else None,
            "stopped": any(f" {code}" in " ".join(failures.values()) for code in STOP_CODES)}


def system_lines(name, s):
    lines = [f"  {name:<11} overclaim={len(s['overclaim'])} {s['overclaim'] or ''}",
             f"  {'':<11} underclaim={len(s['underclaim'])} {s['underclaim'] or ''}",
             f"  {'':<11} agree={s['agree']}/{s['scored']} kappa={s['kappa']} no_result={s['missing']}"]
    for kind, count in s["confusion"].items():
        if kind.split(" -> ")[0] != kind.split(" -> ")[1]:
            lines.append(f"  {'':<11}   wrong: {kind} x{count}")
    return lines


def report_text(saved, key, cases=None):
    lines = ["Small development test (20 synthetic cases). Not an accuracy claim. A person still decides.", ""]
    if cases:
        lines.append("[no-AI baseline: keyword rule, 0 model calls]")
        lines += system_lines("rule", compare(key, {c["id"]: baseline_rule(c) for c in cases}))
        lines.append("")
    runs = saved.get("runs", {})
    for run, run_cases in runs.items():
        complete = [c for c in run_cases.values() if c.get("status") == "complete"]
        lines.append(f"[{run}]  model requests: {sum(c['model_requests'] for c in run_cases.values())}; "
                     f"complete councils: {len(complete)}/{len(run_cases)}; "
                     f"median seconds per complete review: {median(c.get('seconds') for c in complete)}; "
                     f"median tokens: {median(c.get('tokens') for c in complete)}")
        for system in SYSTEMS:
            predicted = {case_id: c["outputs"][system] for case_id, c in run_cases.items()}
            lines += system_lines(system, compare(key, predicted))
        lines.append("")
    if len(runs) >= 2:
        first, second = list(runs)[:2]
        shared = [c for c in runs[first] if c in runs[second]
                  and runs[first][c]["outputs"]["council"] and runs[second][c]["outputs"]["council"]]
        same = sum(runs[first][c]["outputs"]["council"] == runs[second][c]["outputs"]["council"] for c in shared)
        lines.append(f"Stability: council gave the same status in {same} of {len(shared)} cases across {first} and {second}.")
    return "\n".join(lines)


def meaning_check_text(cases, key):
    """Stress test, 0 model calls: pretend the AI said 'demonstrated' and quoted every
    Candidate answer. Would the meaning check warn? Good on wrong cases, bad on right ones."""
    from app.review.evidence import prepare_transcript
    from app.review.meaning import meaning_flags

    caught, alarms = [], []
    for case in cases:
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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, default=ROOT / ".data/review_eval_v2.json")
    parser.add_argument("--live", action="store_true", help="Send cases to the configured free models")
    parser.add_argument("--max-requests", type=int, default=9, help="Hard cap on model requests (3 per case)")
    parser.add_argument("--run", default="run1", help="Run name; use a second name to check stability")
    parser.add_argument("--report", action="store_true", help="Score saved runs; no model request")
    parser.add_argument("--humans", action="store_true", help="Agreement between labellers; no model request")
    args = parser.parse_args(argv)

    cases = load_cases()
    labels = load_labels()
    key = labels[KEY]
    saved = json.loads(args.output.read_text(encoding="utf-8")) if args.output.exists() else {"runs": {}}
    if args.humans:
        print(humans_text(labels, KEY))
        return
    if args.report:
        print(report_text(saved, key, cases))
        print(meaning_check_text(cases, key))
        return
    done = saved["runs"].setdefault(args.run, {})
    # Rerun only cases cut short by the provider (limits, outages). A reviewer whose output
    # failed the quote check is a real result, so rerunning it would only waste requests.
    def unfinished(case_id):
        result = done.get(case_id)
        return result is None or any("ReviewProviderError" in kind for kind in result["failure_kinds"].values())
    todo = [c for c in cases if unfinished(c["id"])][: max(args.max_requests // 3, 0)]
    print(f"{len(cases)} cases; {len(done)} done in {args.run}; next {len(todo)} cases, up to {3 * len(todo)} model requests.")
    if not args.live:
        print("Dry run: no model request sent. Add --live to run.")
        return

    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    from app.review.council import evaluate
    from app.review.providers import ModelAdapter, configuration

    routes = configuration()  # Enforces the free-only policy before any request.
    saved["models"] = [route.public() for route in routes]
    for case in todo:
        result = run_case(case, [ModelAdapter(route) for route in routes], evaluate)
        old = done.get(case["id"], {}).get("outputs", {})
        if result["status"] != "complete":  # A failed retry must not erase an earlier valid answer.
            result["outputs"] = {s: result["outputs"][s] or old.get(s) for s in SYSTEMS}
        result["models"] = [route.model for route in routes]  # Models can change between batches.
        done[case["id"]] = result
        saved["recorded_at"] = datetime.now(timezone.utc).isoformat()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(saved, indent=2) + "\n", encoding="utf-8")
        print(f"{case['id']}: {result['status']} {result['outputs']} {result['failure_kinds'] or ''}")
        if result["stopped"]:
            print("Stopped: provider limit or auth error. Wait, then run the same command again.")
            break
    print()
    print(report_text(saved, key, cases))


if __name__ == "__main__":
    main()
