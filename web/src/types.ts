// Shapes returned by the FastAPI review routes (see app/review/council.py and routes.py).
import type { Project, ResumeClaim } from "./claims/models";

export type Status = "demonstrated" | "needs_verification" | "not_assessed";

export interface Criterion { id: string; label: string; description: string }

export interface Source {
  id: string; kind: "transcript" | "resume"; speaker: string;
  start_line: number; end_line: number; text: string; start_time?: string | null;
}

export interface Citation { source_id: string; quote: string }

export interface Finding {
  criterion_id: string; status: Status; explanation: string; evidence: Citation[];
  resolution?: "agreed" | "proposed_resolution" | "unresolved";
}

export interface MeaningFlag { criterion_id: string; source_id: string; quote: string; sentence: string; reasons: string[] }

export interface Correction {
  criterion_id: string; ai_status: Status | null; human_status: Status; reason: string; by: string; at: string;
}

export interface FollowUp { criterion_id: string; question: string; source_id: string; quote: string }

export interface Ranked { id: string; score: number }

export interface Trace {
  steps: { node: string; label: string; status: "ok" | "failed" | "skipped"; ms?: number | null; reason?: string }[];
  retrieval: {
    criteria?: { criterion_id: string; query: string; dense: Ranked[]; words: Ranked[]; fused: string[]; kept: string[];
      expansion?: { attempted: boolean; reason: string; lexical_coverage: number; candidates: string[]; added: string[] } }[];
    added_context?: string[]; indexed?: number; embedding_model?: string; method?: string;
  };
  quote_checks: { who: string; passed: boolean; quotes: number; detail: string }[];
  judge_adjustments: { criterion_id: string; from: string; to: string }[];
}

export interface Report {
  claim_contexts?: ResumeClaim[]; projects?: Project[];
  feedback?: ReviewFeedback;
  follow_ups?: FollowUp[] | null;
  trace?: Trace;
  status: "complete" | "partial"; demo: boolean; criteria: Criterion[]; sources: Source[];
  reviews: { reviewer_id: string; findings: Finding[] }[];
  final: { summary: string; findings: Finding[] } | null;
  errors: string[]; meaning_flags?: MeaningFlag[]; corrections?: Correction[];
  run_id?: string; storage?: string; notebook_id?: string; scope: string;
  audit: { model_requests: number; elapsed_seconds: number; [key: string]: unknown };
}

export interface ReviewFeedback {
  usefulness: number; evidence_clarity: number; would_use_again: boolean;
  respondent_role: "recruiter" | "developer" | "other"; comment: string; updated_at: string;
}

export interface Identity { authenticated: boolean; required: boolean; user?: { username: string; id: string } }

export interface ReviewSettings {
  configured: boolean; models: { provider: string; model: string }[];
  daily_limit?: number; daily_remaining?: number | null; detail?: string;
}
