import { useEffect, useState } from "react";
import { FilePlus2, FlaskConical, Loader2, NotebookText } from "lucide-react";
import { api } from "../api";
import Editor from "./Editor";
import ImportFlow from "./ImportFlow";
import MeetPanel, { type Prepared } from "./MeetPanel";
import type { ImportContext, ImportInput, NotebookRecord } from "./types";

const BLANK: ImportInput = { title: "Interview notebook", content: "", format: "text" };

export default function NotebookPage() {
  const [record, setRecord] = useState<NotebookRecord | null>(null);
  const [saved, setSaved] = useState<{ id: string; title: string }[]>([]);
  const [input, setInput] = useState<ImportInput>(BLANK);
  const [context, setContext] = useState<ImportContext | null>(null);
  const [autoPreview, setAutoPreview] = useState(0);
  const [digestModel, setDigestModel] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [meetRefresh, setMeetRefresh] = useState(0);

  async function run(step: () => Promise<void>, working = "Working…") {
    if (busy) return;
    setBusy(true); setMessage(working);
    try { await step(); setMessage(m => (m === working ? "" : m)); } catch (e) { setMessage((e as Error).message); } finally { setBusy(false); }
  }
  const loadList = () => api<{ notebooks: { id: string; title: string }[] }>("/api/notebooks").then(d => setSaved(d.notebooks));
  function open(next: NotebookRecord | null) {
    setRecord(next); setDirty(false);
    window.history.replaceState(null, "", next ? `/notebook?id=${encodeURIComponent(next.id)}` : "/notebook");
  }
  const canLeave = () => !dirty || (setMessage("Save or discard your edits first."), false);

  useEffect(() => {
    loadList().catch(e => setMessage(e.message));
    api<{ ai_digest_configured: boolean; provider?: string; model?: string }>("/api/notebooks/capabilities")
      .then(d => setDigestModel(d.ai_digest_configured ? `${d.provider} / ${d.model}` : null)).catch(() => {});
    const id = new URLSearchParams(window.location.search).get("id");
    if (id) run(async () => open(await api<NotebookRecord>(`/api/notebooks/${encodeURIComponent(id)}`)), "Opening…");
  }, []);
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (dirty) e.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  function prepared(data: Prepared) {
    if (busy || !canLeave()) return false;
    open(null);
    setInput(data.notebook_input);
    setContext({ job_id: data.job_id, display_names: data.display_names, provider: data.provenance.provider });
    setAutoPreview(n => n + 1);
    return true;
  }

  return (
    <div className="flex min-h-screen flex-col">
      <header className="sticky top-0 z-10 flex flex-wrap items-center gap-3 border-b border-line bg-page/95 px-8 py-4 backdrop-blur">
        <h1 className="mr-auto text-lg font-semibold">Notebook</h1>
        {record
          ? <button className="btn-ghost py-1.5" onClick={() => { if (canLeave()) { open(null); setInput(BLANK); setContext(null); } }}><FilePlus2 size={15} /> New notebook</button>
          : <button className="btn-ghost py-1.5" disabled={busy} onClick={() => run(async () => {
              setInput(await api<ImportInput>("/api/notebooks/sample")); setContext(null);
            })}><FlaskConical size={15} /> Try a sample</button>}
      </header>

      <div className="grid flex-1 gap-6 p-8 lg:grid-cols-[18rem_minmax(0,1fr)]">
        <aside className="space-y-4">
          <section className="card p-4">
            <h3 className="mb-2 text-sm font-semibold">Saved</h3>
            {saved.length ? saved.map(n => (
              <button key={n.id} title={n.title}
                      className={`flex w-full items-center gap-2 truncate rounded-md px-2 py-1.5 text-left text-sm ${record?.id === n.id ? "bg-raised" : "text-muted hover:text-ink"}`}
                      onClick={() => { if (canLeave()) run(async () => open(await api<NotebookRecord>(`/api/notebooks/${encodeURIComponent(n.id)}`)), "Opening…"); }}>
                <NotebookText size={14} className="shrink-0" /> <span className="truncate">{n.title}</span>
              </button>
            )) : <p className="text-xs text-muted">No notebooks yet.</p>}
          </section>
          <MeetPanel onPrepared={prepared} refreshKey={meetRefresh} />
        </aside>

        <div className="min-w-0 space-y-4">
          {message && (
            <p role="status" className="flex items-center gap-2 text-sm text-muted">{busy && <Loader2 size={15} className="animate-spin" />} {message}</p>
          )}
          {record
            ? <Editor record={record} digestModel={digestModel} run={run} busy={busy} onDirty={setDirty}
                      onSaved={(next, note) => { open(next); loadList(); if (note) setMessage(note); }} />
            : <ImportFlow input={input} setInput={next => { setInput(next); }} context={context} autoPreview={autoPreview}
                          run={run} busy={busy} onError={setMessage}
                          onCreated={(next, jobId) => { open(next); setContext(null); loadList(); if (jobId) setMeetRefresh(n => n + 1); }} />}
        </div>
      </div>
    </div>
  );
}
