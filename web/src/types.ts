// Shapes returned by the FastAPI review routes (see app/review/council.py and routes.py).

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

export interface Report {
  status: "complete" | "partial"; demo: boolean; criteria: Criterion[]; sources: Source[];
  reviews: { reviewer_id: string; findings: Finding[] }[];
  final: { summary: string; findings: Finding[] } | null;
  errors: string[]; meaning_flags?: MeaningFlag[]; corrections?: Correction[];
  run_id?: string; storage?: string; notebook_id?: string; scope: string;
  audit: { model_requests: number; elapsed_seconds: number; [key: string]: unknown };
}

export interface Identity { authenticated: boolean; required: boolean; user?: { username: string; id: string } }

export interface ReviewSettings {
  configured: boolean; models: { provider: string; model: string }[];
  daily_limit?: number; daily_remaining?: number | null; detail?: string;
}
