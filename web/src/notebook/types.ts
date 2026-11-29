// Shapes returned by app/notebook/routes.py and app/integrations/routes.py.

export interface Turn { id: string; speaker: string; text: string; start_time?: string | null; end_time?: string | null }
export interface Note { id: string; body: string; excerpt: string; kind: string; source_ids: string[] }
export interface Group { note_id: string; question_source_ids: string[]; answer_source_ids: string[] }
export interface DigestPoint { text: string; quote: string; source_id: string }

export interface NotebookDocument {
  title: string; transcript: string; sources: Turn[]; notes: Note[]; timeline: Group[];
  ai_digest?: { model: string; scope: string; points: DigestPoint[] } | null;
  import_provenance?: { provider: string; entry_count?: number } | null;
}

export interface NotebookRecord { id: string; revision: number; storage: string; document: NotebookDocument; digest_reused?: boolean }

export interface Preview { speakers: string[]; speaker_roles: Record<string, string>; turns: Turn[] }

export interface Revision { revision: number; created_at: string; changes: { field: string; before?: string; after?: string }[] }

export type Format = "text" | "vtt" | "meet_json";
export interface ImportInput { title: string; content: string; format: Format }

export interface ImportContext { job_id: string; display_names: Record<string, string>; provider: string }

export interface MeetJob {
  id: string; provider: string; status: string; message: string; attempts: number; google_requests: number; notebook_id?: string | null;
}
