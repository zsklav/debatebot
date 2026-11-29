import { useEffect, useState } from "react";
import { ChevronRight, Download, History, RotateCcw, Save, Scale, Sparkles } from "lucide-react";
import { api } from "../api";
import type { NotebookRecord, Revision } from "./types";
import { Turns } from "./ImportFlow";

interface Props {
  record: NotebookRecord;
  digestModel: string | null;
  run: (step: () => Promise<void>, working?: string) => void;
  busy: boolean;
  onSaved: (record: NotebookRecord, note?: string) => void;
  onDirty: (dirty: boolean) => void;
}

// Notes start as exact answer excerpts. Edits are saved as new revisions; the original
// transcript used by Review Council never changes.
export default function Editor({ record, digestModel, run, busy, onSaved, onDirty }: Props) {
  const doc = record.document;
  const original = { title: doc.title, notes: Object.fromEntries(doc.notes.map(n => [n.id, n.body])) };
  const [title, setTitle] = useState(original.title);
  const [notes, setNotes] = useState(original.notes);
  const [consent, setConsent] = useState(false);
  const [history, setHistory] = useState<Revision[] | null>(null);
  useEffect(() => { setTitle(original.title); setNotes(original.notes); setHistory(null); setConsent(false); }, [record]);

  const dirty = title !== original.title || doc.notes.some(n => notes[n.id] !== n.body);
  useEffect(() => onDirty(dirty), [dirty]);

  const sources = Object.fromEntries(doc.sources.map(s => [s.id, s]));
  const byNote = Object.fromEntries(doc.notes.map(n => [n.id, n]));
  const provenance = doc.import_provenance;

  const save = () => run(async () => onSaved(await api<NotebookRecord>(`/api/notebooks/${encodeURIComponent(record.id)}`, "PATCH",
    { revision: record.revision, title, notes: doc.notes.map(n => ({ id: n.id, body: notes[n.id] })) }), "Saved."), "Saving…");
  const digest = () => run(async () => {
    const next = await api<NotebookRecord>(`/api/notebooks/${encodeURIComponent(record.id)}/digest`, "POST",
      { revision: record.revision, consent_to_external_processing: true });
    onSaved(next, next.digest_reused ? "Saved AI notes reused." : "AI notes saved. Check them against the sources.");
  }, "Writing AI notes (1 model call)…");

  return (
    <div className="grid gap-6 2xl:grid-cols-[minmax(0,1fr)_24rem]">
      <div className="space-y-4">
        <div className="flex flex-wrap items-center gap-3">
          <input aria-label="Notebook title" className="field max-w-xl flex-1 text-base font-semibold" minLength={2} maxLength={100}
                 value={title} onChange={e => setTitle(e.target.value)} />
          <span className="text-xs text-muted">
            {dirty ? "Unsaved changes" : record.storage === "memory" ? "Saved in memory only" : "Saved"} · revision {record.revision}
            {provenance ? ` · ${provenance.provider === "demo" ? "sample import" : "Google Meet"}` : ""}
          </span>
        </div>

        {doc.timeline.map((group, i) => {
          const note = byNote[group.note_id];
          const question = group.question_source_ids.map(id => sources[id]?.text).join("\n");
          const edited = notes[note.id] !== note.excerpt;
          return (
            <article key={note.id} className="card space-y-3 p-4">
              <p className="text-xs text-muted">Question {i + 1}</p>
              <h3 className="whitespace-pre-wrap text-sm font-semibold">{question || "Answer without a question before it"}</h3>
              {!group.answer_source_ids.length && <p className="text-xs text-muted">No candidate answer captured.</p>}
              <textarea aria-label={`Note for question ${i + 1}`} className="field" rows={3} maxLength={1200}
                        value={notes[note.id] ?? ""} onChange={e => setNotes(n => ({ ...n, [note.id]: e.target.value }))} />
              <p className="text-xs text-muted">{edited ? "Your note" : "Exact excerpt from the answer"}</p>
              <details className="group">
                <summary className="flex cursor-pointer list-none items-center gap-1.5 text-xs text-muted hover:text-ink">
                  <ChevronRight size={13} className="transition-transform group-open:rotate-90" /> Sources ({note.source_ids.length})
                </summary>
                <div className="mt-2"><Turns turns={note.source_ids.map(id => sources[id]).filter(Boolean)} idPrefix="source-" /></div>
              </details>
            </article>
          );
        })}

        <div className="sticky bottom-0 flex flex-wrap items-center gap-2 border-t border-line bg-page/95 py-3 backdrop-blur">
          <button className="btn-primary" disabled={busy || !dirty} onClick={save}><Save size={15} /> Save</button>
          {dirty && <button className="btn-ghost" onClick={() => { setTitle(original.title); setNotes(original.notes); }}><RotateCcw size={15} /> Discard</button>}
          <a className={`btn-ghost ml-auto ${dirty ? "pointer-events-none opacity-50" : ""}`} href={`/api/notebooks/${encodeURIComponent(record.id)}/export`}>
            <Download size={15} /> Export
          </a>
          <a className={`btn-ghost ${dirty ? "pointer-events-none opacity-50" : ""}`} href={`/review?notebook=${encodeURIComponent(record.id)}`}>
            <Scale size={15} /> Review this interview
          </a>
        </div>
      </div>

      <aside className="space-y-4">
        <section className="card space-y-3 p-4">
          <h3 className="flex items-center gap-2 text-sm font-semibold"><Sparkles size={15} className="text-accent" /> AI notes</h3>
          <p className="text-xs text-muted">{digestModel ? `${digestModel} · one model call, no retries` : "Needs a server model key. Your own notes work without it."}</p>
          {doc.ai_digest?.points.map(point => (
            <div key={point.source_id + point.text} className="rounded-md bg-page p-3">
              <p className="text-sm">{point.text}</p>
              <blockquote className="mt-2 border-l-2 border-accent/60 pl-2 text-xs text-ink/80">{point.quote}</blockquote>
              <a href={`#source-${point.source_id}`} className="mt-1 block text-xs text-muted hover:text-ink">
                {sources[point.source_id]?.start_time ?? point.source_id}
              </a>
            </div>
          ))}
          {digestModel && (
            <>
              <label className="flex items-start gap-2 text-xs text-muted">
                <input type="checkbox" className="mt-0.5" checked={consent} onChange={e => setConsent(e.target.checked)} />
                I may send the original transcript to this model.
              </label>
              <button className="btn-ghost w-full" disabled={busy || !consent || dirty} onClick={digest}><Sparkles size={15} /> Write AI notes</button>
            </>
          )}
        </section>

        <details className="card group p-4" onToggle={e => {
          if ((e.target as HTMLDetailsElement).open && !history)
            run(async () => setHistory((await api<{ revisions: Revision[] }>(`/api/notebooks/${encodeURIComponent(record.id)}/history`)).revisions));
        }}>
          <summary className="flex cursor-pointer list-none items-center gap-2 text-sm font-semibold"><History size={15} /> Edit history</summary>
          <div className="mt-3 space-y-3">
            {history?.map(r => (
              <div key={r.revision} className="text-xs">
                <p className="font-medium">Revision {r.revision} · {new Date(r.created_at).toLocaleString()}</p>
                {r.changes.map((c, i) => c.field === "created"
                  ? <p key={i} className="text-muted">Created from confirmed sources.</p>
                  : <p key={i} className="mt-1 text-muted"><span className="text-ink">{c.field}:</span> {c.before || "(empty)"} → {c.after || "(empty)"}</p>)}
              </div>
            ))}
            {history && !history.length && <p className="text-xs text-muted">No revisions.</p>}
          </div>
        </details>
      </aside>
    </div>
  );
}
