import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import Report from "./Report";
import type { Report as ReportData } from "../types";

const base: ReportData = {
  status: "complete", demo: true, criteria: [{ id: "c1", label: "Caching", description: "d" }], sources: [],
  reviews: [], errors: [], scope: "scope", run_id: "r1", audit: { model_requests: 0, elapsed_seconds: 1 },
  final: { summary: "<script>alert(1)</script>", findings: [{ criterion_id: "c1", status: "needs_verification",
    explanation: "<img src=x onerror=alert(1)>", evidence: [{ source_id: "transcript-001", quote: "Exact text" }] }] },
};

describe("Report", () => {
  it("shows model text as text, never as HTML", () => {
    const { container } = render(<Report report={base} />);
    expect(container.querySelector("script, img[src='x']")).toBeNull();
    expect(container.textContent).toContain("<script>alert(1)</script>");
    expect(container.textContent).toContain("Sample");
  });

  it("partial reports say so and show no combined finding", () => {
    const { container } = render(<Report report={{ ...base, demo: false, status: "partial", final: null }} />);
    expect(container.textContent).toContain("Partial review");
    expect(container.textContent).not.toContain("Exact text");
  });

  it("shows corrections and meaning warnings only with the decision controls", () => {
    const report = { ...base, corrections: [{ criterion_id: "c1", ai_status: "needs_verification" as const,
      human_status: "demonstrated" as const, reason: "Gave a concrete TTL example.", by: "u", at: "t" }] };
    expect(render(<Report report={report} onCorrect={() => {}} />).container.textContent).toContain("Reviewer decision: Demonstrated");
  });
});

describe("How it worked", () => {
  it("shows graph steps, both rankers, code corrections and follow-up questions", () => {
    const report: ReportData = { ...base,
      sources: [{ id: "transcript-002", kind: "transcript", speaker: "Candidate", start_line: 2, end_line: 2, text: "I added Redis" }],
      follow_ups: [{ criterion_id: "c1", question: "Why sixty seconds?", source_id: "transcript-002", quote: "Redis" }],
      trace: {
        steps: [{ node: "ingest", label: "Split transcript", status: "ok", ms: 1 },
                { node: "follow_up", label: "Follow-up questions", status: "skipped", reason: "no skill needs verification" }],
        retrieval: { criteria: [{ criterion_id: "c1", query: "q", dense: [{ id: "transcript-002", score: 0.77 }], words: [],
                                  fused: ["transcript-002"], kept: ["transcript-002"] }], indexed: 1 },
        quote_checks: [{ who: "Reviewer 2", passed: false, quotes: 0, detail: "cited a non-Candidate turn" }],
        judge_adjustments: [{ criterion_id: "c1", from: "agreed", to: "proposed_resolution" }],
      } };
    const { container } = render(<Report report={report} />);
    const text = container.textContent ?? "";
    for (const part of ["Pipeline", "Split transcript", "Follow-up questions", "0.77", "Semantic", "BM25", "Fused",
                        "Reviewer 2 rejected", "agreed → proposed resolution", "Why sixty seconds?"]) expect(text).toContain(part);
    expect(container.querySelector("[title='no skill needs verification']")).not.toBeNull();
  });
});
