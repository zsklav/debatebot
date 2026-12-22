import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { api } from "../api";
import type { Report } from "../types";
import Feedback from "./Feedback";
import RunMetrics from "./RunMetrics";

vi.mock("../api", () => ({ api: vi.fn() }));
const report: Report = { status: "complete", demo: true, run_id: "sample-1", criteria: [], sources: [],
  reviews: [], final: null, errors: [], scope: "scope", audit: { model_requests: 0, elapsed_seconds: .2 } };
afterEach(() => { cleanup(); vi.resetAllMocks(); });

function fill() {
  fireEvent.change(screen.getByLabelText("How useful was the report?"), { target: { value: "4" } });
  fireEvent.change(screen.getByLabelText("How clear was the evidence?"), { target: { value: "3" } });
  fireEvent.change(screen.getByLabelText("Would you use this again?"), { target: { value: "true" } });
}

describe("Report feedback", () => {
  it("requires actual ratings and distinguishes sample feedback", async () => {
    vi.mocked(api).mockResolvedValue({ usefulness: 4, evidence_clarity: 3, would_use_again: true,
      respondent_role: "other", comment: "", updated_at: "now" });
    render(<Feedback report={report} />);
    expect((screen.getByRole("button", { name: "Send feedback" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/tracked separately from live reports/)).toBeTruthy();
    fill();
    fireEvent.click(screen.getByRole("button", { name: "Send feedback" }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("Feedback saved."));
    expect(api).toHaveBeenCalledWith("/api/reviews/sample-1/feedback", "POST", {
      usefulness: 4, evidence_clarity: 3, would_use_again: true, respondent_role: "other", comment: "",
    });
  });

  it("keeps user input and offers retry when saving fails", async () => {
    vi.mocked(api).mockRejectedValue(new Error("Could not reach the server."));
    render(<Feedback report={report} />);
    fill();
    fireEvent.change(screen.getByLabelText(/What worked/), { target: { value: "Please link the quote to the source." } });
    fireEvent.click(screen.getByRole("button", { name: "Send feedback" }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("Could not reach"));
    expect((screen.getByLabelText(/What worked/) as HTMLTextAreaElement).value).toContain("link the quote");
    expect(screen.queryByRole("status")).toBeNull();
  });
});

describe("Run measurements", () => {
  it("does not turn missing provider billing into a zero dollar claim", () => {
    const { container } = render(<RunMetrics report={{ ...report, demo: false, audit: {
      model_requests: 2, elapsed_seconds: 3, usage: { reported_cost_usd: 0, cost_complete: false,
        reported_total_tokens: 20, tokens_complete: false },
    } }} />);
    expect(container.textContent).toContain("LLM cost unavailable or incomplete");
    expect(container.textContent).not.toContain("$0.000000");
  });
});
