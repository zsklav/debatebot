import { useEffect, useMemo, useRef, useState, type ChangeEvent, type ReactNode } from "react";
import { Eye, FileUp, FlaskConical, FolderOpen, Loader2, Play, Plus, ScanSearch } from "lucide-react";
import { api } from "../api";
import type { Report as ReportData, ReviewSettings, Source, Status } from "../types";
import Report, { Sources } from "./Report";
import { PRESETS } from "./presets";

type Skill = { label: string; description: string };
const EMPTY: Skill = { label: "", description: "" };
const FIRST: Skill = { label: "Caching", description: "Explain the implemented caching mechanism, trade-offs and limitations using interview evidence." };

export default function ReviewPage() {
  const [job, setJob] = useState("");
  const [transcript, setTranscript] = useState("");
  const [resume, setResume] = useState("");
  const [skills, setSkills] = useState<Skill[]>([FIRST]);
  const [notebook, setNotebook] = useState<{ id: string; title: string } | null>(null);
  const [settings, setSettings] = useState<ReviewSettings | null>(null);
  const [preview, setPreview] = useState<{ key: string; sources: Source[] } | null>(null);
  const [consent, setConsent] = useState(false);
  const [report, setReport] = useState<ReportData | null>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [reportId, setReportId] = useState("");
  const result = useRef<HTMLDivElement>(null);

  const payload = useMemo(() => ({
    transcript, job_description: job, resume,
    criteria: skills.filter(s => s.label.trim() || s.description.trim())
      .map((s, i) => ({ id: `criterion_${i + 1}`, label: s.label.trim(), description: s.description.trim() })),
    ...(notebook ? { notebook_id: notebook.id } : {}),
  }), [transcript, job, resume, skills, notebook]);
  const key = JSON.stringify(payload);
  const previewed = preview?.key === key;
  const canRun = !busy && previewed && consent && !!settings?.configured;

  useEffect(() => {
    api<ReviewSettings>("/api/reviews/configuration").then(setSettings).catch(e => setMessage(e.message));
    const saved = new URLSearchParams(window.location.search).get("report");
    if (saved) return void run(async () => show(await api<ReportData>(`/api/reviews/${encodeURIComponent(saved)}`), "Saved report opened. No model call."));
    const id = new URLSearchParams(window.location.search).get("notebook");
    if (id) run(async () => {
      const n = await api<{ id: string; document: { title: string; transcript: string } }>(`/api/notebooks/${encodeURIComponent(id)}`);
      setTranscript(n.document.transcript); setNotebook({ id: n.id, title: n.document.title });
    });
  }, []);
  useEffect(() => { if (!previewed) setConsent(false); }, [previewed]);

  async function run(step: () => Promise<void>, working = "Working…") {
    if (busy) return;
    setBusy(true); setMessage(working);
    try { await step(); } catch (e) { setMessage((e as Error).message); } finally { setBusy(false); }
  }

  function show(next: ReportData, note = "") {
    setReport(next); setReportId(next.run_id ?? ""); setMessage(note);
    requestAnimationFrame(() => result.current?.scrollIntoView({ block: "start" }));
  }

  function applyPreset(name: string) {
    const preset = PRESETS[name];
    if (!preset) return;
    setJob(preset.job); setSkills(preset.criteria.map(([label, description]) => ({ label, description })));
  }

  async function importFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    run(async () => {
      if (file.size > 240_000 || !/\.(txt|md)$/i.test(file.name)) throw new Error("Use a .txt or .md file under 240 KB. Import VTT or JSON in Notebook.");
      const text = await file.text();
      if (text.length > 60_000) throw new Error("Keep the transcript within 60,000 characters.");
      setTranscript(text); setNotebook(null); setMessage("");
    });
  }

  const correct = (criterionId: string, status: Status, reason: string) => run(async () => {
    show(await api<ReportData>(`/api/reviews/${encodeURIComponent(reportId)}/corrections`, "POST",
      { criterion_id: criterionId, status, reason }), "Decision saved next to the AI finding.");
  });
  const remove = () => {
    if (!window.confirm("Delete this report? This cannot be undone.")) return;
    run(async () => {
      await api(`/api/reviews/${encodeURIComponent(reportId)}`, "DELETE");
      setReport(null); setReportId(""); setMessage("Report deleted.");
    });
  };

  return (
    <div className="flex min-h-screen flex-col">
      <header className="sticky top-0 z-10 flex flex-wrap items-center gap-3 border-b border-line bg-page/95 px-8 py-4 backdrop-blur">
        <h1 className="mr-auto text-lg font-semibold">Review</h1>
        <form className="flex gap-2" onSubmit={e => { e.preventDefault(); run(async () => show(await api<ReportData>(`/api/reviews/${encodeURIComponent(reportId.trim())}`), "Saved report opened. No model call.")); }}>
          <input aria-label="Report ID" className="field w-64 py-1.5" placeholder="Report ID" value={reportId} onChange={e => setReportId(e.target.value)} />
          <button className="btn-ghost py-1.5" disabled={busy || !reportId.trim()}><FolderOpen size={15} /> Open</button>
        </form>
        <button className="btn-ghost py-1.5" disabled={busy}
                onClick={() => run(async () => show(await api<ReportData>("/api/reviews/demo", "POST")), "Running the sample through search and the review graph…")}>
          <FlaskConical size={15} /> Try a sample
        </button>
      </header>

      <div className="grid flex-1 gap-6 p-8 xl:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <div className="space-y-5">
          <Panel step={1} title="Interview">
            <div className="flex items-end gap-3">
              <div className="flex-1">
                <label className="label" htmlFor="preset">Role preset</label>
                <select id="preset" className="field" defaultValue="" onChange={e => applyPreset(e.target.value)}>
                  <option value="">Write my own</option>
                  {Object.entries(PRESETS).map(([k, p]) => <option key={k} value={k}>{p.label}</option>)}
                </select>
              </div>
              <label className="btn-ghost cursor-pointer"><FileUp size={15} /> Import .txt
                <input type="file" accept=".txt,.md,text/plain,text/markdown" className="hidden" onChange={importFile} />
              </label>
            </div>
            <Field label="Job description" id="job">
              <textarea id="job" className="field" rows={3} minLength={20} maxLength={3000} value={job}
                        placeholder="The role and what it involves" onChange={e => setJob(e.target.value)} />
            </Field>
            <Field label={notebook ? `Transcript · from notebook “${notebook.title}”` : "Transcript"} id="transcript">
              <textarea id="transcript" className="field font-mono text-[13px]" rows={10} maxLength={60000} value={transcript}
                        placeholder={"[00:12] Interviewer: How did you implement caching?\n[00:19] Candidate: I used Redis with a 60-second TTL…"}
                        onChange={e => { setTranscript(e.target.value); setNotebook(null); }} />
            </Field>
            <Field label="Resume (optional, kept apart from proof)" id="resume">
              <textarea id="resume" className="field" rows={2} maxLength={4000} value={resume} onChange={e => setResume(e.target.value)} />
            </Field>
          </Panel>

          <Panel step={2} title="Skills">
            {skills.map((skill, i) => (
              <div key={i} className="space-y-2 rounded-md bg-raised/50 p-3">
                <input aria-label={`Skill ${i + 1}`} className="field" maxLength={70} placeholder="Skill" value={skill.label}
                       onChange={e => setSkills(s => s.map((x, j) => j === i ? { ...x, label: e.target.value } : x))} />
                <textarea aria-label={`Skill ${i + 1} rubric`} className="field" rows={2} maxLength={300} value={skill.description}
                          placeholder="What evidence would show this skill?"
                          onChange={e => setSkills(s => s.map((x, j) => j === i ? { ...x, description: e.target.value } : x))} />
              </div>
            ))}
            {skills.length < 3 && (
              <button className="btn-ghost w-full" onClick={() => setSkills(s => [...s, EMPTY])}><Plus size={15} /> Add skill</button>
            )}
          </Panel>

          <Panel step={3} title="Check and run">
            <div className="flex flex-wrap gap-2">
              <button className="btn-ghost" disabled={busy}
                      onClick={() => run(async () => {
                        const data = await api<{ sources: Source[] }>("/api/reviews/prepare", "POST", payload);
                        setPreview({ key, sources: data.sources }); setMessage("");
                      }, "Splitting the transcript…")}>
                <Eye size={15} /> Preview sources
              </button>
              <button className="btn-primary ml-auto" disabled={!canRun}
                      onClick={() => run(async () => show(await api<ReportData>("/api/reviews/run", "POST",
                        { ...payload, consent_to_external_processing: true, evidence_confirmed: true })),
                        "Two reviewers and a judge are reading the evidence. Up to 4 model calls.")}>
                <Play size={15} /> Run review
              </button>
            </div>
            <label className={`flex items-start gap-2.5 text-sm ${previewed ? "text-ink" : "text-muted"}`}>
              <input type="checkbox" className="mt-1 accent-[var(--color-accent)]" disabled={!previewed} checked={consent}
                     onChange={e => setConsent(e.target.checked)} />
              I checked the sources and may send them to the model providers below.
            </label>
            <p className="text-xs text-muted">
              {!settings ? "Checking models…" : settings.configured
                ? `${settings.models.map(m => m.model).join(" · ")}${settings.daily_limit ? ` · ${settings.daily_remaining} of ${settings.daily_limit} left today` : ""}`
                : "No models connected, so only the sample works here."}
            </p>
          </Panel>
          {message && (
            <p role="status" className="flex items-center gap-2 text-sm text-muted">
              {busy && <Loader2 size={15} className="animate-spin" />} {message}
            </p>
          )}
        </div>

        <div ref={result} className="min-w-0 scroll-mt-24">
          {report ? <Report report={report} onCorrect={correct} onDelete={remove} />
            : previewed ? (
              <div className="space-y-3">
                <h2 className="text-lg font-semibold">Sources to send</h2>
                <Sources sources={preview.sources} />
              </div>
            ) : <Empty />}
        </div>
      </div>
    </div>
  );
}

function Panel({ step, title, children }: { step: number; title: string; children: ReactNode }) {
  return (
    <section className="card space-y-4 p-5">
      <h2 className="flex items-center gap-2.5 text-sm font-semibold">
        <span className="grid h-6 w-6 place-items-center rounded-full bg-raised text-xs text-accent">{step}</span>{title}
      </h2>
      {children}
    </section>
  );
}

function Field({ label, id, children }: { label: string; id: string; children: ReactNode }) {
  return <div><label className="label" htmlFor={id}>{label}</label>{children}</div>;
}

function Empty() {
  return (
    <div className="card grid h-full min-h-96 place-items-center p-10 text-center">
      <div>
        <ScanSearch size={34} className="mx-auto mb-3 text-accent" />
        <p className="text-sm font-medium">No report yet</p>
        <p className="mt-1 text-sm text-muted">Fill in the interview, preview the sources, then run. Or try the sample.</p>
      </div>
    </div>
  );
}
