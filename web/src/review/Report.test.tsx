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
    expect(container.textContent).toContain("Sample report");
  });

  it("partial reports say so and show no combined finding", () => {
    const { container } = render(<Report report={{ ...base, demo: false, status: "partial", final: null }} />);
    expect(container.textContent).toContain("Partial review");
    expect(container.textContent).not.toContain("Exact text");
  });

  it("shows corrections and meaning warnings only with the decision controls", () => {
    const report = { ...base, corrections: [{ criterion_id: "c1", ai_status: "needs_verification" as const,
      human_status: "demonstrated" as const, reason: "Gave a concrete TTL example.", by: "u", at: "t" }] };
    expect(render(<Report report={report} onCorrect={() => {}} />).container.textContent).toContain("Your decision: Demonstrated");
  });
});
