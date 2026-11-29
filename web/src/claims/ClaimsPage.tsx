import { useEffect, useState } from "react";
import { ChevronDown, CircleCheck, CircleDashed, CircleHelp, FileText, FlaskConical, Loader2, MessageCircleQuestion, Quote, Trash2, Upload } from "lucide-react";
import { api } from "../api";
import type { Finding, Report, ReviewSettings, Status } from "../types";
import Pipeline from "../review/HowItWorked";

const LOOK: Record<Status, { text: string; className: string; Icon: typeof CircleCheck }> = {
  demonstrated: { text: "Backed", className: "text-good", Icon: CircleCheck },
  needs_verification: { text: "Needs proof", className: "text-warn", Icon: CircleHelp },
  not_assessed: { text: "Not discussed", className: "text-off", Icon: CircleDashed },
};

type Loaded = { name: string; text: string };

const toBase64 = (file: File) => new Promise<string>((resolve, reject) => {
  const reader = new FileReader();
  reader.onload = () => resolve(String(reader.result).split(",")[1] ?? "");
  reader.onerror = () => reject(new Error("The file could not be read"));
  reader.readAsDataURL(file);
});
const textToBase64 = (text: string) => btoa(String.fromCharCode(...new TextEncoder().encode(text)));

export default function ClaimsPage() {
  const [resume, setResume] = useState<Loaded | null>(null);
  const [transcript, setTranscript] = useState<Loaded | null>(null);
  const [claims, setClaims] = useState<string[]>([]);
  const [picked, setPicked] = useState<string[]>([]);
  const [settings, setSettings] = useState<ReviewSettings | null>(null);
  const [consent, setConsent] = useState(false);
  const [report, setReport] = useState<Report | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    api<ReviewSettings>("/api/reviews/configuration").then(setSettings).catch(() => {});
    const saved = new URLSearchParams(window.location.search).get("report");
    if (saved) run("Opening report", async () => setReport(await api<Report>(`/api/reviews/${encodeURIComponent(saved)}`)));
  }, []);

  async function run(label: string, step: () => Promise<void>) {
    if (busy) return;
    setBusy(label); setError("");
    try { await step(); } catch (e) { setError((e as Error).message); } finally { setBusy(""); }
  }

  async function readResume(name: string, base64: string) {
    const data = await api<{ resume: string; claims: string[]; max_claims: number }>("/api/reviews/claims/extract", "POST",
      { filename: name, content_base64: base64 });
    if (!data.claims.length) throw new Error("No claims found. Use resume lines that start with a verb, like “Built…”.");
    setResume({ name, text: data.resume }); setClaims(data.claims); setPicked(data.claims.slice(0, data.max_claims)); setReport(null);
  }

  const uploadResume = (file: File) => run("Reading resume", async () => readResume(file.name, await toBase64(file)));
  const uploadTranscript = (file: File) => run("Reading transcript", async () => {
    if (!/\.(txt|md)$/i.test(file.name) || file.size > 240_000) throw new Error("Use a .txt transcript under 240 KB");
    setTranscript({ name: file.name, text: await file.text() }); setReport(null);
  });

  const sample = () => run("Running sample", async () => {
    const files = await api<{ resume: string; transcript: string }>("/api/reviews/claims/sample");
    await readResume("asha_rao_resume.txt", textToBase64(files.resume));
    setTranscript({ name: "interview_transcript.txt", text: files.transcript });
    setReport(await api<Report>("/api/reviews/claims/demo", "POST"));
  });

  const check = () => run("Checking claims", async () => {
    setReport(await api<Report>("/api/reviews/claims/check", "POST", {
      transcript: transcript!.text, resume: resume!.text, claims: picked, consent_to_external_processing: true }));
  });

  const remove = () => {
    if (!report?.run_id || !window.confirm("Delete this report?")) return;
    run("Deleting", async () => { await api(`/api/reviews/${encodeURIComponent(report.run_id!)}`, "DELETE"); setReport(null); });
  };

  const live = !!settings?.configured;
  const ready = !!resume && !!transcript && picked.length > 0;

  return (
    <div className="mx-auto w-full max-w-6xl px-8 py-10">
      <div className="mb-8 flex items-center gap-3">
        <h1 className="mr-auto text-2xl font-semibold tracking-tight">Resume claim check</h1>
        <button className="btn-ghost" disabled={!!busy} onClick={sample}><FlaskConical size={15} /> Try sample</button>
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <Drop label="Resume" hint="PDF or TXT" accept=".pdf,.txt,.md" loaded={resume} onFile={uploadResume} />
        <Drop label="Interview transcript" hint="TXT with Interviewer: / Candidate:" accept=".txt,.md" loaded={transcript} onFile={uploadTranscript} />
      </div>

      {claims.length > 0 && (
        <div className="mt-6">
          <p className="label">Claims to check ({picked.length}/5)</p>
          <div className="flex flex-wrap gap-2">
            {claims.map(claim => {
              const on = picked.includes(claim);
              return (
                <button key={claim} onClick={() => setPicked(p => on ? p.filter(c => c !== claim) : p.length < 5 ? [...p, claim] : p)}
                        className={`rounded-full border px-3 py-1.5 text-left text-sm ${on ? "border-accent/60 bg-accent/10" : "border-line text-muted"}`}>
                  {claim}
                </button>
              );
            })}
          </div>
        </div>
      )}

      <div className="mt-6 flex flex-wrap items-center gap-4">
        {live && (
          <label className="flex items-center gap-2 text-sm text-muted">
            <input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)} /> Send to AI models
          </label>
        )}
        {!live && settings && <span className="text-sm text-muted">Live check off · use the sample</span>}
        <button className="btn-primary ml-auto px-5" disabled={!ready || !live || !consent || !!busy} onClick={check}>Check claims</button>
      </div>

      {(busy || error) && (
        <p role="status" className={`mt-4 flex items-center gap-2 text-sm ${error ? "text-warn" : "text-muted"}`}>
          {busy && <Loader2 size={15} className="animate-spin" />} {error || `${busy}…`}
        </p>
      )}

      {report && <Results report={report} onDelete={remove} />}
    </div>
  );
}

function Drop({ label, hint, accept, loaded, onFile }: {
  label: string; hint: string; accept: string; loaded: Loaded | null; onFile: (file: File) => void;
}) {
  const [over, setOver] = useState(false);
  return (
    <label onDragOver={e => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
           onDrop={e => { e.preventDefault(); setOver(false); const f = e.dataTransfer.files[0]; if (f) onFile(f); }}
           className={`card flex cursor-pointer items-center gap-4 border-dashed p-6 transition-colors ${over ? "border-accent" : "hover:border-muted/50"}`}>
      <span className={`grid h-11 w-11 place-items-center rounded-lg ${loaded ? "bg-good/10 text-good" : "bg-raised text-accent"}`}>
        {loaded ? <FileText size={20} /> : <Upload size={20} />}
      </span>
      <span className="min-w-0">
        <span className="block text-sm font-medium">{label}</span>
        <span className="block truncate text-xs text-muted">{loaded ? loaded.name : hint}</span>
      </span>
      <input type="file" accept={accept} className="hidden" onChange={e => { const f = e.target.files?.[0]; e.target.value = ""; if (f) onFile(f); }} />
    </label>
  );
}

function Results({ report, onDelete }: { report: Report; onDelete: () => void }) {
  const findings = report.final?.findings ?? [];
  const count = (s: Status) => findings.filter(f => f.status === s).length;
  const claimText = Object.fromEntries(report.criteria.map(c => [c.id, c.description]));
  return (
    <section className="mt-10 space-y-4">
      <div className="flex flex-wrap items-center gap-5">
        <h2 className="text-lg font-semibold">Results</h2>
        {(["demonstrated", "needs_verification", "not_assessed"] as Status[]).map(s => {
          const { text, className, Icon } = LOOK[s];
          return <span key={s} className={`flex items-center gap-1.5 text-sm ${className}`}><Icon size={15} /> {count(s)} {text}</span>;
        })}
        {report.demo && <span className="rounded-full bg-raised px-2.5 py-1 text-xs text-muted">Sample</span>}
        {report.run_id && <button onClick={onDelete} title="Delete report" className="ml-auto text-muted hover:text-ink"><Trash2 size={16} /></button>}
      </div>

      {report.status !== "complete" && <p className="text-sm text-warn">Partial result. A model step failed.</p>}

      <div className="card divide-y divide-line">
        {findings.map(f => <Row key={f.criterion_id} finding={f} claim={claimText[f.criterion_id]} report={report} />)}
      </div>

      <details className="card group p-4">
        <summary className="flex cursor-pointer list-none items-center gap-2 text-sm text-muted">
          <ChevronDown size={15} className="-rotate-90 transition-transform group-open:rotate-0" /> Pipeline
        </summary>
        <div className="mt-4"><Pipeline report={report} /></div>
      </details>
    </section>
  );
}

function Row({ finding, claim, report }: { finding: Finding; claim: string; report: Report }) {
  const [open, setOpen] = useState(false);
  const { text, className, Icon } = LOOK[finding.status];
  const questions = (report.follow_ups ?? []).filter(q => q.criterion_id === finding.criterion_id);
  const proof = finding.evidence[0]?.quote;
  return (
    <div>
      <button onClick={() => setOpen(o => !o)} className="grid w-full grid-cols-[minmax(0,5fr)_minmax(0,6fr)_9rem] items-center gap-4 px-5 py-4 text-left hover:bg-raised/40">
        <span className="text-sm font-medium">{claim}</span>
        <span className="truncate text-sm text-muted">{proof ? `“${proof}”` : "—"}</span>
        <span className={`flex items-center justify-end gap-1.5 text-sm ${className}`}><Icon size={15} /> {text}</span>
      </button>
      {open && (
        <div className="space-y-3 px-5 pb-5">
          {finding.evidence.map(e => (
            <p key={e.source_id + e.quote} className="flex gap-2 text-sm"><Quote size={13} className="mt-1 shrink-0 text-accent" /> {e.quote}</p>
          ))}
          <p className="text-sm text-muted">{finding.explanation}</p>
          {questions.map((q, i) => (
            <p key={i} className="flex gap-2 rounded-md bg-page px-3 py-2 text-sm">
              <MessageCircleQuestion size={15} className="mt-0.5 shrink-0 text-accent" /> {q.question}
            </p>
          ))}
        </div>
      )}
    </div>
  );
}
