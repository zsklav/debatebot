import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import { Coverage } from "./ClaimsPage";
import type { Finding, Status } from "../types";

const finding = (status: Status): Finding => ({ criterion_id: status + Math.random(), status, explanation: "x", evidence: [] });

describe("Coverage", () => {
  it("counts only backed claims, out of all checked claims", () => {
    const text = render(<Coverage findings={["demonstrated", "demonstrated", "needs_verification", "not_assessed"].map(s => finding(s as Status))} />)
      .container.textContent;
    expect(text).toContain("2/4");
    expect(text).toContain("50% claim coverage");
  });
});
