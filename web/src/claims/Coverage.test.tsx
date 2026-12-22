import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, within } from "@testing-library/react";
import { Coverage } from "./ClaimsPage";
import type { Finding, Status } from "../types";

const finding = (status: Status, index: number): Finding => ({ criterion_id: `claim-${index}`, status, explanation: "x", evidence: [] });
afterEach(cleanup);

describe("Coverage", () => {
  it("excludes not-discussed claims from the score and shows coverage separately", () => {
    const { container } = render(<Coverage findings={(["demonstrated", "demonstrated", "needs_verification", "not_assessed"] as Status[]).map(finding)} />);
    const score = within(container).getByRole("group", { name: "Interview score" });
    expect(score.textContent).toContain("2/3");
    expect(score.textContent).toContain("67% backed among assessed claims");
    expect(score.textContent).not.toContain("2/4");
    expect(container.textContent).toContain("3/4 claims assessed · 75%");
    expect(container.textContent).toContain("1 claim not assessed");
    expect(within(container).getByRole("progressbar", { name: "Assessment coverage" }).getAttribute("aria-valuenow")).toBe("75");
  });

  it("shows no interview score when every claim is unassessed", () => {
    const { container } = render(<Coverage findings={Array.from({ length: 4 }, (_, i) => finding("not_assessed", i))} />);
    const score = within(container).getByRole("group", { name: "Interview score" });
    expect(score.textContent).toContain("Not assessed");
    expect(score.textContent).not.toMatch(/0\/0|0%|NaN/);
    expect(container.textContent).toContain("0/4 claims assessed · 0%");
  });

  it("keeps all selected claims in coverage when a partial result has no findings", () => {
    const { container } = render(<Coverage findings={[]} totalClaims={4} />);
    expect(container.textContent).toContain("Not assessed");
    expect(container.textContent).toContain("0/4 claims assessed · 0%");
    expect(container.textContent).not.toMatch(/NaN|Infinity/);
  });

  it("allows a zero support score for assessed claims that still need proof", () => {
    const { container } = render(<Coverage findings={[finding("needs_verification", 1), finding("needs_verification", 2)]} />);
    expect(within(container).getByRole("group", { name: "Interview score" }).textContent).toContain("0/2");
    expect(container.textContent).toContain("0% backed among assessed claims");
    expect(container.textContent).toContain("2/2 claims assessed · 100%");
  });

  it("handles an empty claim selection without inventing a score", () => {
    const { container } = render(<Coverage findings={[]} />);
    expect(container.textContent).toContain("No claims selected");
    expect(container.textContent).not.toMatch(/NaN|Infinity|0\/0/);
  });
});
