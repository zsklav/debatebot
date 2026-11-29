import { useEffect, useState, type ChangeEvent } from "react";
import { Eye, FileUp, Save, Users } from "lucide-react";
import { api } from "../api";
import type { Format, ImportContext, ImportInput, NotebookRecord, Preview, Turn } from "./types";

const ROLES = [["", "Choose a role"], ["Candidate", "Candidate"], ["Interviewer", "Interviewer"], ["Exclude", "Exclude"]];

interface Props {
  input: ImportInput;
  setInput: (next: ImportInput) => void;
  context: ImportContext | null;
  autoPreview: number;
  run: (step: () => Promise<void>, working?: string) => void;
  busy: boolean;
  onCreated: (record: NotebookRecord, jobId?: string) => void;
  onError: (text: string) => void;
}

// Step 1: paste or import a transcript. Step 2: confirm who each speaker is. Then save.
export default function ImportFlow({ input, setInput, context, autoPreview, run, busy, onCreated, onError }: Props) {
  const [preview, setPreview] = useState<{ key: string; data: Preview } | null>(null);
  const [roles, setRoles] = useState<Record<string, string>>({});
  const key = JSON.stringify({ content: input.content, format: input.format });
  const current = preview?.key === key ? preview.data : null;
  const assigned = !!current && current.speakers.every(name => roles[name]);
  const candidates = Object.values(roles).filter(role => role === "Candidate").length;

  const loadPreview = () => run(async () => {
    const data = await api<Preview>("/api/notebooks/preview", "POST", input);
    setPreview({ key, data }); setRoles({ ...data.speaker_roles });
  }, "Reading the transcript…");
  useEffect(() => { if (autoPreview) loadPreview(); }, [autoPreview]);

  async function importFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (file.size > 240_000 || !/\.(txt|md|vtt|json)$/i.test(file.name)) return onError("Use a TXT, MD, VTT or JSON file under 240 KB.");
    const text = await file.text();
    if (text.length > 60_000) return onError("Keep the transcript within 60,000 characters.");
    const format: Format = /\.vtt$/i.test(file.name) ? "vtt" : /\.json$/i.test(file.name) ? "meet_json" : "text";
    setInput({ ...input, content: text, format });
  }

  const save = () => run(async () => {
    const record = context
      ? await api<NotebookRecord>(`/api/integrations/google/jobs/${encodeURIComponent(context.job_id)}/complete`, "POST", { title: input.title, speaker_roles: roles })
      : await api<NotebookRecord>("/api/notebooks", "POST", { ...input, speaker_roles: roles });
    onCreated(record, context?.job_id);
  }, "Saving the notebook…");

  return (
    <div className="grid gap-6 2xl:grid-cols-2">
      <section className="card space-y-4 p-5">
        <h2 className="text-sm font-semibold">Transcript</h2>
        {context && <p className="text-xs text-muted">{context.provider === "demo" ? "Sample Meet transcript (synthetic)" : "Google Meet transcript"}</p>}
        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-48 flex-1">
            <label className="label" htmlFor="title">Title</label>
            <input id="title" className="field" minLength={2} maxLength={100} value={input.title} onChange={e => setInput({ ...input, title: e.target.value })} />
          </div>
          <div>
            <label className="label" htmlFor="format">Format</label>
            <select id="format" className="field" value={input.format} onChange={e => setInput({ ...input, format: e.target.value as Format })}>
              <option value="text">Speaker-labelled text</option><option value="vtt">WebVTT captions</option><option value="meet_json">Meet JSON</option>
            </select>
          </div>
          <label className="btn-ghost cursor-pointer"><FileUp size={15} /> Import file
            <input type="file" accept=".txt,.md,.vtt,.json" className="hidden" onChange={importFile} />
          </label>
        </div>
        <textarea aria-label="Transcript" className="field font-mono text-[13px]" rows={16} maxLength={60000} value={input.content}
                  placeholder={"[00:12] Interviewer: Describe your caching implementation.\n[00:19] Candidate: I added Redis with a 60-second TTL…"}
                  onChange={e => setInput({ ...input, content: e.target.value })} />
        <p className="text-xs text-muted">Text, VTT or Meet JSON, up to 60,000 characters. Reading it makes no model call.</p>
        <button className="btn-ghost" disabled={busy || input.content.trim().length < 30} onClick={loadPreview}><Eye size={15} /> Preview</button>
      </section>

      <section className="card space-y-4 p-5">
        <h2 className="flex items-center gap-2 text-sm font-semibold"><Users size={15} /> Speakers</h2>
        {!current ? <p className="text-sm text-muted">Preview the transcript to confirm who is who.</p> : (
          <>
            <div className="grid gap-3 sm:grid-cols-2">
              {current.speakers.map(name => (
                <div key={name}>
                  <label className="label" htmlFor={`role-${name}`}>{context?.display_names?.[name] ? `${context.display_names[name]} · ${name}` : name}</label>
                  <select id={`role-${name}`} className="field" value={roles[name] ?? ""}
                          onChange={e => setRoles(r => { const next = { ...r }; if (e.target.value) next[name] = e.target.value; else delete next[name]; return next; })}>
                    {ROLES.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
                  </select>
                </div>
              ))}
            </div>
            {!(assigned && candidates === 1) && <p className="text-xs text-warn">Give every speaker a role, with exactly one candidate.</p>}
            <Turns turns={current.turns} />
            <button className="btn-primary" disabled={busy || !assigned || candidates !== 1} onClick={save}><Save size={15} /> Save notebook</button>
          </>
        )}
      </section>
    </div>
  );
}

export function Turns({ turns, idPrefix }: { turns: Turn[]; idPrefix?: string }) {
  return (
    <div className="max-h-[28rem] space-y-2 overflow-auto pr-1">
      {turns.map((turn, i) => (
        <div key={turn.id ?? i} id={idPrefix ? idPrefix + turn.id : undefined} className="rounded-md bg-page p-3">
          <p className="mb-1 text-xs text-muted">{turn.speaker}{turn.start_time ? ` · ${turn.start_time}${turn.end_time ? ` → ${turn.end_time}` : ""}` : ""}</p>
          <p className="whitespace-pre-wrap text-sm">{turn.text}</p>
        </div>
      ))}
    </div>
  );
}
