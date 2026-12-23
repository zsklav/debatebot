export interface ResumeClaim { id: string; text: string; section: "experience" | "project" | "other"; project_id: string | null }
export interface Project { id: string; name: string; repo: string | null }
export interface CodeMatch {
  claim: string; claim_id?: string | null; status: "in_code" | "partial" | "readme_only" | "not_found" | "not_checked";
  checked?: boolean | null; section?: ResumeClaim["section"] | null; project_id?: string | null;
  repo?: string | null; reason?: string | null; file?: string; line_number?: number; line?: string;
}
export interface CodeResult {
  repos: { name: string; fork: boolean; language?: string | null; files_scanned: number }[];
  claims: CodeMatch[]; links: { url: string; ok: boolean; detail: string }[]; demo: boolean; scope_version?: number;
}
export function codeCounts(code: CodeResult, texts: string[]) {
  const matches = new Map(code.claims.filter(c => texts.includes(c.claim) && c.status !== "not_checked" && c.checked !== false && c.section !== 'experience')
    .map(c => [c.claim_id ?? c.claim, c]));
  return { found: [...matches.values()].filter(c => c.status === "in_code").length, total: matches.size };
}
