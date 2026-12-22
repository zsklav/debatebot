import type { Report } from "../types";

export interface AnalysisJob {
  id: string; status: "queued" | "running" | "complete" | "partial" | "failed" | "cancelled";
  demo: boolean; attempts: number; cache_hits: number; run_id: string | null; message: string;
  created_at: number; updated_at: number; expires_at: number; cache_hit: boolean; can_retry: boolean;
  events: { step: string; state: "start" | "end"; ms?: number }[];
  metadata: { candidate_name: string; code: unknown };
}

export const activeJob = (job: AnalysisJob) => job.status === "queued" || job.status === "running";

export function jobNodes(job: AnalysisJob): Record<string, { state: "running" | "done"; ms?: number }> {
  return Object.fromEntries(job.events.map(event => [event.step,
    { state: event.state === "start" ? "running" : "done", ms: event.ms }]));
}

export function reviewerComparison(report: Report, criterionId: string) {
  return report.reviews.flatMap(review => review.findings.filter(f => f.criterion_id === criterionId)
    .map(finding => ({ ...finding, reviewer: review.reviewer_id })));
}
