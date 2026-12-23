import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import ClaimsPage, { ReviewerPanel } from "./ClaimsPage";
import { activeJob, jobNodes, type AnalysisJob } from "./jobs";
import { api } from "../api";
import type { Report } from "../types";

vi.mock("../api", () => ({ api: vi.fn() }));
const report: Report = {
  run_id: "synthetic-job", status: "complete", demo: true,
  criteria: [{ id: "claim_1", label: "Caching", description: "Built a caching service for a product team." }],
  sources: [], errors: [], scope: "Human assistance only.",
  reviews: [
    { reviewer_id: "Reviewer 1", findings: [{ criterion_id: "claim_1", status: "demonstrated", explanation: "The cache implementation is described.", evidence: [{ source_id: "t1", quote: "I used Redis." }] }] },
    { reviewer_id: "Reviewer 2", findings: [{ criterion_id: "claim_1", status: "needs_verification", explanation: "Performance measurements are missing.", evidence: [{ source_id: "t1", quote: "I used Redis." }] }] },
  ],
  final: { summary: "Implementation evidence with incomplete measurements.", findings: [{ criterion_id: "claim_1", status: "needs_verification", explanation: "No measurement baseline was supplied.", evidence: [], resolution: "proposed_resolution" }] },
  audit: { elapsed_seconds: 1, model_requests: 0 },
};

const job = (status: AnalysisJob["status"]): AnalysisJob => ({
  id: "synthetic-job", status, demo: true, attempts: 1, cache_hits: 0, run_id: status === "complete" ? "synthetic-job" : null,
  message: status === "failed" ? "Worker interrupted during a possible model call. Explicit retry required." : "Analysis complete",
  created_at: 1, updated_at: 2, expires_at: 9999999999, cache_hit: false, can_retry: status === "failed",
  events: [{ step: "reviewers", state: "end", ms: 100 }], metadata: { candidate_name: "Synthetic candidate", code: null },
});

afterEach(() => { cleanup(); vi.clearAllMocks(); window.history.replaceState(null, "", "/check"); });

function responses(state: { current: AnalysisJob }) {
  vi.mocked(api).mockImplementation(async (path, method) => {
    if (path === "/api/reviews/configuration") return { configured: false, models: [] } as never;
    if (path === "/api/reviews/claims/history") return { checks: [], retention_days: 30 } as never;
    if (path === "/api/reviews/claims/jobs") return { jobs: [state.current] } as never;
    if (path.endsWith("/retry") && method === "POST") { state.current = job("complete"); return state.current as never; }
    if (path === "/api/reviews/claims/jobs/synthetic-job") return state.current as never;
    if (path === "/api/reviews/synthetic-job") return report as never;
    if (path === "/api/reviews/claims/save") return { id: "saved-once" } as never;
    throw new Error(`Unexpected path: ${path}`);
  });
}

describe("Durable claim analysis", () => {
  it("reopens a completed job from its URL and saves the same run", async () => {
    window.history.replaceState(null, "", "/check?job=synthetic-job");
    responses({ current: job("complete") });
    render(<ClaimsPage />);
    await screen.findByText("Built a caching service for a product team.");
    await waitFor(() => expect(vi.mocked(api).mock.calls.some(([path, , body]) => path === "/api/reviews/claims/save"
      && (body as { candidate_name: string }).candidate_name === "Synthetic candidate")).toBe(true));
    expect(screen.getByText("Synthetic candidate · kept 30 days")).toBeTruthy();
  });

  it("offers explicit retry for an interrupted dispatch and reopens the recovered report", async () => {
    window.history.replaceState(null, "", "/check?job=synthetic-job");
    responses({ current: job("failed") });
    render(<ClaimsPage />);
    const retry = await screen.findByRole("button", { name: "Retry failed steps" });
    expect(screen.getByText(/Retrying can repeat that call/)).toBeTruthy();
    fireEvent.click(retry);
    await screen.findByText("Built a caching service for a product team.");
    expect(vi.mocked(api).mock.calls.filter(([path]) => path.endsWith("/retry"))).toHaveLength(1);
  });

  it("restores the Code stage when reopening a job with saved code evidence", async () => {
    window.history.replaceState(null, "", "/check?job=synthetic-job");
    const current = job("complete");
    current.metadata.code = { repos: [], claims: [], links: [], demo: true, scope_version: 2 };
    responses({ current });
    render(<ClaimsPage />);
    await screen.findByText("Built a caching service for a product team.");
    expect(screen.getByText('Code', { exact: true })).toBeTruthy();
    expect(screen.getByText('No claims were code-checked')).toBeTruthy();
  });

  it("shows each reviewer's evidence and the combined result separately", () => {
    const { container } = render(<ReviewerPanel report={report} criterionId="claim_1" finding={report.final!.findings[0]} />);
    expect(container.textContent).toContain("Reviewers disagreed");
    expect(container.textContent).toContain("Reviewer 1 · Backed");
    expect(container.textContent).toContain("Reviewer 2 · Needs proof");
    expect(container.textContent).toContain("Combined assessment · Needs proof");
    expect(container.textContent).toContain("Agreement does not establish correctness or fairness");
    expect(container.querySelectorAll("blockquote")).toHaveLength(2);
  });

  it("rebuilds live progress from the latest persisted events", () => {
    const running = { ...job("running"), events: [{ step: "reviewers", state: "start" as const }, { step: "reviewers", state: "end" as const, ms: 100 }] };
    expect(activeJob(running)).toBe(true);
    expect(activeJob(job("partial"))).toBe(false);
    expect(jobNodes(running)).toEqual({ reviewers: { state: "done", ms: 100 } });
  });
});
