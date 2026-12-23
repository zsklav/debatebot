import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  ArrowLeft, ArrowRight, Check, ChevronDown, Code as CodeIcon, ExternalLink, GitFork, CircleCheck, CircleDashed, CircleHelp, FileText, FlaskConical,
  Loader2, MessageCircleQuestion, Quote, RotateCcw, Trash2, Upload,
} from "lucide-react";
import { api } from "../api";
import { activeJob, jobNodes, reviewerComparison, type AnalysisJob } from "./jobs";
import ClaimSelection from "./ClaimSelection";
import ProjectMapping from "./ProjectMapping";
import { codeCounts, type CodeMatch, type CodeResult, type Project, type ResumeClaim } from "./models";
import type { Finding, Report, ReviewSettings, Status } from "../types";
import Pipeline from "../review/HowItWorked";
import Feedback from "../review/Feedback";
import RunMetrics from "../review/RunMetrics";

const LOOK: Record<Status, { text: string; className: string; Icon: typeof CircleCheck }> = {
  demonstrated: { text: "Backed", className: "text-good", Icon: CircleCheck },
  needs_verification: { text: "Needs proof", className: "text-warn", Icon: CircleHelp },
  not_assessed: { text: "Not discussed", className: "text-off", Icon: CircleDashed },
};
// The Code stage appears only when the user turns on the GitHub check.
const stagesFor = (withCode: boolean) => ["Resume", "Claims", ...(withCode ? ["Code"] : []), "Interview", "Analysis", "Results"];
const CODE_LOOK: Record<CodeMatch["status"], { text: string; className: string }> = {
  in_code: { text: "In code", className: "text-good" },
  partial: { text: "Partly in code", className: "text-warn" },
  readme_only: { text: "Docs only", className: "text-warn" },
  not_found: { text: "Not found", className: "text-off" },
  not_checked: { text: "Not checked", className: "text-muted" },
};
// Graph nodes in app/review/council.py, in order, with the name shown while they run.
const NODES: [string, string][] = [["ingest", "Reading the interview"], ["retrieve", "Searching for evidence"],
  ["reviewers", "Two reviewers assessing"], ["adjudicate", "Judge reconciling"], ["follow_up", "Writing follow-up questions"]];

type Step = "resume" | "parsing" | "claims" | "code" | "scanning" | "interview" | "analysis" | "results";
type SavedCheck = {
  id: string; candidate: string; created_at: string; demo: boolean;
  interview: { backed: number; total: number }; code: { found: number; total: number } | null;
  assessment: { assessed: number; total: number };
};
type Loaded = { name: string; text: string };
type NodeState = "waiting" | "running" | "done" | "skipped";

const stageName = (step: Step) => ({ resume: "Resume", parsing: "Resume", claims: "Claims", code: "Code", scanning: "Code",
  interview: "Interview", analysis: "Analysis", results: "Results" })[step];
const shortFile = (file?: string) => file?.split("/").slice(2).join("/") ?? "";
const wait = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
const toBase64 = (file: File) => new Promise<string>((resolve, reject) => {
  const reader = new FileReader();
  reader.onload = () => resolve(String(reader.result).split(",")[1] ?? "");
  reader.onerror = () => reject(new Error("The file could not be read"));
  reader.readAsDataURL(file);
});
const textToBase64 = (text: string) => btoa(String.fromCharCode(...new TextEncoder().encode(text)));

export default function ClaimsPage() {
  const [step, setStep] = useState<Step>("resume");
  const [resume, setResume] = useState<Loaded | null>(null);
  const [claims, setClaims] = useState<ResumeClaim[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [picked, setPicked] = useState<string[]>([]);
  const [transcript, setTranscript] = useState<Loaded | null>(null);
  const [sample, setSample] = useState(false);
  const [settings, setSettings] = useState<ReviewSettings | null>(null);
  const [consent, setConsent] = useState(false);
  const [nodes, setNodes] = useState<Record<string, { state: NodeState; ms?: number }>>({});
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState("");
  const [maxClaims, setMaxClaims] = useState(8);
  const [repos, setRepos] = useState<string[]>([]); // Found in the resume, plus any added by hand (max 3).
  const [newRepo, setNewRepo] = useState("");
  const [links, setLinks] = useState<string[]>([]);
  const [code, setCode] = useState<CodeResult | null>(null);
  const [withCode, setWithCode] = useState(false); // GitHub check is opt-in.
  const [candidate, setCandidate] = useState("");
  const [checkId, setCheckId] = useState<string | null>(null);
  const [history, setHistory] = useState<SavedCheck[]>([]);
  const [retention, setRetention] = useState(30);
  const loadHistory = () => api<{ checks: SavedCheck[]; retention_days: number }>("/api/reviews/claims/history")
    .then(d => { setHistory(d.checks); setRetention(d.retention_days); }).catch(() => {});
  const [job, setJob] = useState<AnalysisJob | null>(null);
  const [recentJobs, setRecentJobs] = useState<AnalysisJob[]>([]);
  const activeReport = useRef<string | undefined>(undefined);
  const navigation = useRef(0);
  const stages = stagesFor(withCode);
  const selectedClaims = picked.map(id => claims.find(c => c.id === id)).filter((c): c is ResumeClaim => !!c);
  const selectedTexts = selectedClaims.map(c => c.text);

  useEffect(() => {
    api<ReviewSettings>("/api/reviews/configuration").then(setSettings).catch(() => {});
    loadHistory();
    api<{ jobs: AnalysisJob[] }>("/api/reviews/claims/jobs").then(d => setRecentJobs(d.jobs)).catch(() => {});
    const savedJob = new URLSearchParams(window.location.search).get("job");
    if (savedJob) { void openJob(savedJob); return; }
    const savedCheck = new URLSearchParams(window.location.search).get("check");
    if (savedCheck) { void openCheck(savedCheck); return; }
    const saved = new URLSearchParams(window.location.search).get("report");
    if (saved) api<Report>(`/api/reviews/${encodeURIComponent(saved)}`).then(r => { activeReport.current = r.run_id; setReport(r); setStep("results"); }).catch(e => setError(e.message));
  }, []);

  // The job outlives this connection. SSE reconnects; polling covers proxies
  // that buffer streams. URLs carry only an opaque, owner-scoped job ID.
  useEffect(() => {
    if (!job) return;
    let closed = false;
    const accept = (next: AnalysisJob) => {
      if (closed) return;
      setNodes(jobNodes(next));
      setJob(previous => ({ ...next, cache_hit: previous?.cache_hit ?? next.cache_hit }));
    };
    if (!activeJob(job)) {
      if (job.run_id && (job.status === "complete" || job.status === "partial")) {
        api<Report>(`/api/reviews/${encodeURIComponent(job.run_id)}`).then(next => {
          if (closed) return;
          activeReport.current = next.run_id; setReport(next); setStep("results"); void save(next, job.metadata);
        }).catch(e => { if (!closed) setError(e.message); });
      }
      return () => { closed = true; };
    }
    const source = typeof EventSource === "undefined" ? null : new EventSource(`/api/reviews/claims/jobs/${job.id}/events`);
    source?.addEventListener("progress", event => {
      try { accept(JSON.parse((event as MessageEvent).data)); } catch { /* polling recovers */ }
    });
    source?.addEventListener("gone", () => { if (!closed) { source.close(); setError("This analysis expired or was deleted."); } });
    const poll = () => api<AnalysisJob>(`/api/reviews/claims/jobs/${job.id}`).then(accept)
      .catch(e => { if (!closed) setError(e.message); });
    void poll();
    const timer = setInterval(poll, 3000);
    return () => { closed = true; clearInterval(timer); source?.close(); };
  }, [job?.id, job?.status]);

  async function readResume(name: string, base64: string) {
    setError(""); setStep("parsing");
    try {
      const [data] = await Promise.all([
        api<{ resume: string; claims: string[]; claim_details?: ResumeClaim[]; projects?: Project[]; max_claims: number }>("/api/reviews/claims/extract", "POST", { filename: name, content_base64: base64 }),
        wait(1100)]);
      if (!data.claims.length) throw new Error("No claims found. Claims are resume lines that start with a verb, like “Built…”.");
      const details = data.claim_details ?? data.claims.map((text, i) => ({ id: `claim_${i+1}`, text, section: 'other' as const, project_id: null }));
      setResume({ name, text: data.resume }); setClaims(details); setPicked(details.slice(0, data.max_claims).map(c => c.id));
      setProjects(data.projects ?? []);
      setMaxClaims(data.max_claims); setCode(null);
      const found = await api<{ repos: string[]; links: string[] }>("/api/reviews/claims/links", "POST", { resume: data.resume });
      setRepos(found.repos); setLinks(found.links);
      setStep("claims");
    } catch (e) {
      setError((e as Error).message); setStep("resume");
    }
  }

  async function startSample() {
    const files = await api<{ resume: string; transcript: string }>("/api/reviews/claims/sample").catch(e => { setError(e.message); return null; });
    if (!files) return;
    setSample(true); setTranscript({ name: "interview_transcript.txt", text: files.transcript });
    await readResume("asha_rao_resume.txt", textToBase64(files.resume));
  }

  async function scanCode() {
    setError(""); setStep("scanning");
    try {
      const [result] = await Promise.all([
        api<CodeResult>(sample ? "/api/reviews/claims/code/sample" : "/api/reviews/claims/code", "POST",
          { repos, links, claims: selectedTexts, claim_contexts: selectedClaims, projects }),
        wait(1200)]);
      setCode(result);
    } catch (e) {
      setError((e as Error).message);
    }
    setStep("code");
  }

  async function analyse() {
    const generation = ++navigation.current;
    setError(""); setNodes({}); setStep("analysis");
    const metadata = { candidate_name: candidate.trim() || (sample ? "Asha Rao (sample)" : "Unnamed candidate"),
      code: withCode ? code : null, claim_contexts: selectedClaims, projects };
    const body = sample ? metadata : { ...metadata, transcript: transcript!.text, resume: resume!.text, claims: selectedTexts, consent_to_external_processing: consent };
    try {
      const next = await api<AnalysisJob>(sample ? "/api/reviews/claims/jobs/demo" : "/api/reviews/claims/jobs", "POST", body);
      if (navigation.current !== generation) return;
      setJob(next); window.history.replaceState(null, "", `/check?job=${next.id}`);
    } catch (e) { setError((e as Error).message); setStep("interview"); }
  }

  async function openJob(id: string) {
    const generation = ++navigation.current;
    activeReport.current = undefined;
    setError(""); setReport(null); setCheckId(null);
    try {
      const next = await api<AnalysisJob>(`/api/reviews/claims/jobs/${encodeURIComponent(id)}`);
      if (navigation.current !== generation) return;
      setCandidate(next.metadata.candidate_name); setCode(next.metadata.code as CodeResult | null); setSample(next.demo);
      setWithCode(!!next.metadata.code);
      setJob(next); setNodes(jobNodes(next)); setStep("analysis");
      window.history.replaceState(null, "", `/check?job=${next.id}`);
    } catch (e) { setError((e as Error).message); }
  }

  async function retryJob() {
    if (!job) return;
    setError("");
    try {
      const next = await api<AnalysisJob>(`/api/reviews/claims/jobs/${job.id}/retry`, "POST");
      setReport(null); setJob(next); setNodes({}); setStep("analysis");
    } catch (e) { setError((e as Error).message); }
  }

  function restart() {
    navigation.current += 1; activeReport.current = undefined;
    setStep("resume"); setResume(null); setClaims([]); setPicked([]); setProjects([]); setTranscript(null); setSample(false);
    setConsent(false); setReport(null); setError(""); setCode(null); setRepos([]); setNewRepo(""); setLinks([]); setWithCode(false);
    setCandidate(""); setCheckId(null); loadHistory();
    setJob(null); setNodes({});
    api<{ jobs: AnalysisJob[] }>("/api/reviews/claims/jobs").then(d => setRecentJobs(d.jobs)).catch(() => {});
    window.history.replaceState(null, "", "/check");
  }

  const remove = async () => {
    if (!report?.run_id || !window.confirm("Delete this check and its report?")) return;
    const path = checkId ? `/api/reviews/claims/history/${checkId}` : `/api/reviews/${encodeURIComponent(report.run_id)}`;
    try { await api(path, "DELETE"); restart(); }
    catch (e) { setError((e as Error).message); }
  };

  // Save every finished check under the candidate's name, with the code result if there was one.
  async function save(next: Report, metadata?: AnalysisJob["metadata"]) {
    if (!next.run_id) return;
    const saved = await api<{ id: string }>("/api/reviews/claims/save", "POST", {
      run_id: next.run_id, candidate_name: metadata?.candidate_name ?? (candidate.trim() || (sample ? "Asha Rao (sample)" : "Unnamed candidate")),
      code: metadata ? metadata.code : code,
    }).catch(() => null);
    if (saved && activeReport.current === next.run_id) setCheckId(saved.id);
  }

  async function openCheck(id: string) {
    const generation = ++navigation.current;
    activeReport.current = undefined;
    setJob(null);
    setError("");
    try {
      const data = await api<{ check: SavedCheck & { code_result: CodeResult | null }; report: Report }>(`/api/reviews/claims/history/${id}`);
      if (navigation.current !== generation) return;
      activeReport.current = data.report.run_id;
      setReport(data.report); setCode(data.check.code_result); setCheckId(id); setCandidate(data.check.candidate); setStep("results");
      setWithCode(!!data.check.code_result);
      window.history.replaceState(null, "", `/check?check=${encodeURIComponent(id)}`);
    } catch (e) { setError((e as Error).message); }
  }

  const live = !!settings?.configured;

  return (
    <div className="mx-auto w-full max-w-5xl px-8 py-10">
      <Stepper stages={stages} current={stages.indexOf(stageName(step))} />

      <div className={step === "results" ? "mt-10" : "card mx-auto mt-10 max-w-2xl p-8"}>
        {step === "resume" && (
          <Screen title="Upload a resume">
            <Drop accept=".pdf,.txt,.md" hint="PDF or TXT" onFile={async f => readResume(f.name, await toBase64(f))} />
            <button className="btn-ghost mx-auto mt-5 flex" onClick={startSample}><FlaskConical size={15} /> Use sample files</button>
            {recentJobs.length > 0 && <div className="mt-6"><p className="label">Recent analyses</p>
              <ul className="divide-y divide-line rounded-md border border-line">{recentJobs.slice(0, 6).map(item => <li key={item.id}>
                <button className="flex w-full justify-between gap-3 px-4 py-3 text-left text-sm hover:bg-raised/40" onClick={() => openJob(item.id)}>
                  <span>{item.metadata.candidate_name}</span><span className="text-xs text-muted">{item.demo ? "Sample · " : ""}{item.status}</span>
                </button></li>)}</ul></div>}
            {history.length > 0 && (
              <div className="mt-8">
                <p className="label">Recent checks</p>
                <ul className="divide-y divide-line rounded-md border border-line">
                  {history.slice(0, 6).map(h => (
                    <li key={h.id}>
                      <button onClick={() => openCheck(h.id)} className="flex w-full items-center gap-3 px-4 py-2.5 text-left text-sm hover:bg-raised/40">
                        <span className="min-w-0 flex-1 truncate font-medium">{h.candidate}</span>
                        <span className="text-xs text-muted">{new Date(h.created_at).toLocaleDateString()}</span>
                        <span className="w-28 text-right text-xs">
                          <span className={`block ${h.interview.total ? "text-good" : "text-muted"}`}>
                            {h.interview.total ? `${h.interview.backed}/${h.interview.total} interview` : "Not assessed"}
                          </span>
                          <span className="block text-muted">{h.assessment.assessed}/{h.assessment.total} assessed</span>
                        </span>
                          <span className="w-20 text-right text-xs text-muted">{h.code ? h.code.total ? `${h.code.found}/${h.code.total} code` : "Code not checked" : "—"}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </Screen>
        )}

        {step === "parsing" && (
          <Screen title="Reading resume">
            <Progress items={[["Extracting text", "done"], ["Finding claims", "running"]]} />
          </Screen>
        )}

        {step === "claims" && (
          <Screen title={`${claims.length} claims found`} file={resume?.name}>
            <ClaimSelection claims={claims} picked={picked} projects={projects} maxClaims={maxClaims}
              onPick={ids => { setPicked(ids); setCode(null); }} onChange={next => { setClaims(next); setCode(null); }}
              onProjects={next => { setProjects(next); setCode(null); }}
              onAddProject={() => { setProjects(p => [...p, { id: `project_${p.length+1}`, name: `Project ${p.length+1}`, repo: null }]); setCode(null); }} />
            <p className="mt-3 text-xs text-muted">{picked.length} of {maxClaims} selected</p>
            <button role="switch" aria-checked={withCode} onClick={() => { setWithCode(on => !on); setCode(null); }}
                    className="mt-6 flex w-full items-center gap-3 rounded-md border border-line px-4 py-3 text-left text-sm">
              <span className={`relative h-5 w-9 shrink-0 rounded-full transition-colors ${withCode ? "bg-accent" : "bg-raised"}`}>
                <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-ink transition-all ${withCode ? "left-4.5" : "left-0.5"}`} />
              </span>
              <CodeIcon size={15} className="text-muted" /> Also check GitHub
              <span className="ml-auto text-xs text-muted">{repos.length ? `${repos.length} found in resume` : "none in resume"}</span>
            </button>
            <Nav back={restart} next={() => setStep(withCode ? "code" : "interview")} disabled={!picked.length}
                 label={`Check ${picked.length} claim${picked.length === 1 ? "" : "s"}`} />
          </Screen>
        )}

        {step === "code" && (
          <Screen title="Check the code">
            {!code ? (
              <>
                <ProjectMapping projects={projects} claims={selectedClaims} repos={repos}
                  onChange={next => { setProjects(next); setCode(null); }} />
                <p className="label">Repositories {repos.length ? "found in the resume" : ""}</p>
                <div className="flex flex-wrap gap-2">
                  {repos.map(url => (
                    <span key={url} className="flex items-center gap-2 rounded-full border border-line bg-raised px-3 py-1.5 text-sm">
                      <CodeIcon size={13} className="text-accent" /> {url.replace("https://github.com/", "")}
                      {!sample && <button aria-label="Remove" onClick={() => { setRepos(r => r.filter(x => x !== url)); setProjects(p => p.map(project => project.repo === url ? { ...project, repo: null } : project)); }} className="text-muted hover:text-ink">×</button>}
                    </span>
                  ))}
                  {!repos.length && <span className="text-sm text-muted">None found</span>}
                </div>
                {!sample && repos.length < 3 && (
                  <form className="mt-4 flex gap-2" onSubmit={e => {
                    e.preventDefault();
                    const url = newRepo.trim().replace(/\/+$/, "");
                    if (!/^https:\/\/github\.com\/[A-Za-z0-9-]+\/[A-Za-z0-9._-]+$/.test(url)) return setError("Use a link like https://github.com/owner/repository");
                    setError(""); setRepos(r => r.includes(url) ? r : [...r, url]); setNewRepo("");
                  }}>
                    <input aria-label="Add a repository" className="field" placeholder="https://github.com/owner/repository"
                           value={newRepo} onChange={e => setNewRepo(e.target.value)} />
                    <button className="btn-ghost shrink-0" disabled={!newRepo.trim()}>Add</button>
                  </form>
                )}
                {links.length > 0 && <p className="mt-4 text-xs text-muted">Links to open: {links.join(", ")}</p>}
              </>
            ) : <><CodeSummary code={code} />
              <button className="btn-ghost mt-4" onClick={() => setCode(null)}>Change repository mapping</button>
            </>}
            <div className="mt-8 flex items-center">
              <button onClick={() => setStep("claims")} className="flex items-center gap-1.5 text-sm text-muted hover:text-ink"><ArrowLeft size={15} /> Back</button>
              {!code ? (
                <span className="ml-auto flex gap-2">
                  <button className="btn-primary px-5" disabled={projects.some(p => selectedClaims.some(c => c.project_id === p.id) && !p.name.trim())} onClick={scanCode}>
                    <CodeIcon size={15} /> Check code
                  </button>
                  <button className="btn-ghost" onClick={() => { setCode(null); setStep("interview"); }}>Skip code check</button>
                </span>
              ) : <button className="btn-primary ml-auto px-5" onClick={() => setStep("interview")}>Continue <ArrowRight size={15} /></button>}
            </div>
          </Screen>
        )}

        {step === "scanning" && (
          <Screen title="Checking the code">
            <Progress items={[["Reading the repository", "running"], ["Matching claims to code", "waiting"], ["Opening demo links", "waiting"]]} />
          </Screen>
        )}

        {step === "interview" && (
          <Screen title="Upload the interview transcript">
            <label className="label" htmlFor="candidate">Candidate name</label>
            <input id="candidate" className="field mb-5" maxLength={80} placeholder={sample ? "Asha Rao (sample)" : "Name, to find this check later"}
                   value={candidate} onChange={e => setCandidate(e.target.value)} />
            {transcript
              ? <FileRow name={transcript.name} onClear={sample ? undefined : () => setTranscript(null)} />
              : <Drop accept=".txt,.md" hint="TXT with Interviewer: and Candidate: lines"
                      onFile={async f => {
                        if (!/\.(txt|md)$/i.test(f.name) || f.size > 240_000) return setError("Use a .txt transcript under 240 KB");
                        setError(""); setTranscript({ name: f.name, text: await f.text() });
                      }} />}
            {!sample && (live
              ? <label className="mt-5 flex items-center gap-2 text-sm text-muted">
                  <input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)} /> Send to AI models
                </label>
              : settings && <p className="mt-5 text-sm text-muted">Live analysis is off on this server. Use the sample files.</p>)}
            <Nav back={() => setStep(withCode ? "code" : "claims")} next={analyse} label="Analyze"
                 disabled={!transcript || (!sample && (!live || !consent))} />
          </Screen>
        )}

        {step === "analysis" && (
          <Screen title="Analyzing">
            <Progress items={NODES.map(([key, label]) => [label, nodes[key]?.state ?? "waiting", nodes[key]?.ms])} />
            <p className="mt-5 text-sm text-muted">{job?.message ?? "Submitting analysis…"}</p>
            {job && <p className="mt-2 text-xs text-muted">Attempt {job.attempts}/3. You can close this tab and reopen the analysis from Recent analyses.</p>}
            {job?.can_retry && <><p className="mt-3 text-xs text-muted">An interrupted provider call may have been processed. Retrying can repeat that call.</p>
              <button className="btn-primary mt-4" onClick={retryJob}>Retry failed steps</button></>}
            {job && activeJob(job) && <button className="btn-ghost mt-4" onClick={async () => {
              try { setJob(await api<AnalysisJob>(`/api/reviews/claims/jobs/${job.id}/cancel`, "POST")); }
              catch (e) { setError((e as Error).message); }
            }}>Cancel analysis</button>}
            {job && !activeJob(job) && <button className="btn-ghost mt-4 ml-3" onClick={restart}>New check</button>}
          </Screen>
        )}

        {step === "results" && report && <Results report={report} code={code} onDelete={remove} onRestart={restart}
                                                  retry={job?.can_retry ? retryJob : undefined} cached={!!job?.cache_hit}
                                                  saved={checkId ? `${candidate.trim() || "Saved"} · kept ${retention} days` : ""} />}

        {error && <p role="alert" className="mt-5 text-center text-sm text-warn">{error}</p>}
      </div>
    </div>
  );
}

function Stepper({ stages, current }: { stages: string[]; current: number }) {
  return (
    <ol className="mx-auto flex max-w-2xl items-center">
      {stages.map((name, i) => (
        <li key={name} className="flex flex-1 items-center last:flex-none">
          <span className="flex flex-col items-center gap-1.5">
            <span className={`grid h-7 w-7 place-items-center rounded-full text-xs font-medium ${
              i < current ? "bg-accent text-page" : i === current ? "border-2 border-accent text-accent" : "border border-line text-muted"}`}>
              {i < current ? <Check size={13} strokeWidth={3} /> : i + 1}
            </span>
            <span className={`text-xs ${i <= current ? "text-ink" : "text-muted"}`}>{name}</span>
          </span>
          {i < stages.length - 1 && <span className={`mx-2 mb-5 h-px flex-1 ${i < current ? "bg-accent" : "bg-line"}`} />}
        </li>
      ))}
    </ol>
  );
}

function Screen({ title, file, children }: { title: string; file?: string; children: ReactNode }) {
  return (
    <div>
      <h2 className="text-xl font-semibold">{title}</h2>
      {file && <p className="mt-1 text-sm text-muted">{file}</p>}
      <div className="mt-6">{children}</div>
    </div>
  );
}

function Drop({ accept, hint, onFile }: { accept: string; hint: string; onFile: (file: File) => void }) {
  const [over, setOver] = useState(false);
  return (
    <label onDragOver={e => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
           onDrop={e => { e.preventDefault(); setOver(false); const f = e.dataTransfer.files[0]; if (f) onFile(f); }}
           className={`flex cursor-pointer flex-col items-center gap-3 rounded-lg border-2 border-dashed px-6 py-12 transition-colors ${over ? "border-accent bg-accent/5" : "border-line hover:border-muted/60"}`}>
      <span className="grid h-12 w-12 place-items-center rounded-full bg-raised text-accent"><Upload size={20} /></span>
      <span className="text-sm font-medium">Drop a file or click to browse</span>
      <span className="text-xs text-muted">{hint}</span>
      <input type="file" accept={accept} className="hidden" onChange={e => { const f = e.target.files?.[0]; e.target.value = ""; if (f) onFile(f); }} />
    </label>
  );
}

function FileRow({ name, onClear }: { name: string; onClear?: () => void }) {
  return (
    <div className="flex items-center gap-3 rounded-lg border border-line px-4 py-3">
      <span className="grid h-9 w-9 place-items-center rounded-md bg-good/10 text-good"><FileText size={17} /></span>
      <span className="mr-auto text-sm">{name}</span>
      {onClear && <button onClick={onClear} className="text-xs text-muted hover:text-ink">Replace</button>}
    </div>
  );
}

function Progress({ items }: { items: [string, NodeState, number?][] }) {
  return (
    <ul className="space-y-3">
      {items.map(([label, state, ms]) => (
        <li key={label} className={`flex items-center gap-3 text-sm ${state === "waiting" || state === "skipped" ? "text-muted" : ""}`}>
          <span className="grid h-5 w-5 place-items-center">
            {state === "running" ? <Loader2 size={17} className="animate-spin text-accent" />
              : state === "done" ? <CircleCheck size={17} className="text-good" />
              : <CircleDashed size={17} className="opacity-50" />}
          </span>
          <span className={state === "skipped" ? "line-through" : ""}>{label}</span>
          {state === "done" && ms !== undefined && <span className="ml-auto text-xs text-muted">{ms} ms</span>}
          {state === "skipped" && <span className="ml-auto text-xs text-muted">not needed</span>}
        </li>
      ))}
    </ul>
  );
}

function Nav({ back, next, label, disabled }: { back: () => void; next: () => void; label: string; disabled: boolean }) {
  return (
    <div className="mt-8 flex items-center">
      <button onClick={back} className="flex items-center gap-1.5 text-sm text-muted hover:text-ink"><ArrowLeft size={15} /> Back</button>
      <button onClick={next} disabled={disabled} className="btn-primary ml-auto px-5">{label} <ArrowRight size={15} /></button>
    </div>
  );
}

// Plain reason for a partial run, from the audit's failure kinds (type names and HTTP status only).
function partialReason(report: Report) {
  const kinds = (report.audit.failure_kinds ?? {}) as Record<string, string>;
  const names: Record<string, string> = { reviewer_1: "Reviewer 1", reviewer_2: "Reviewer 2", adjudicator: "The judge" };
  const [who, kind] = Object.entries(kinds).find(([key]) => key in names) ?? [];
  if (!who || !kind) return "A model step failed.";
  if (/ 429/.test(kind)) return `${names[who]}'s free model is busy (rate limit). Try again in a few minutes.`;
  if (/ 40[13]/.test(kind)) return `${names[who]}'s model key was refused. Check the API key.`;
  if (/ValueError/.test(kind)) return `${names[who]}'s answer failed the quote check, so it was not used.`;
  return `${names[who]} did not answer. Try again.`;
}

function CodeSummary({ code }: { code: CodeResult }) {
  return (
    <div className="space-y-4">
      {code.repos.map(r => (
        <p key={r.name} className="flex items-center gap-2 text-sm">
          <CodeIcon size={15} className="text-accent" /> {r.name}
          <span className="text-xs text-muted">· {r.language ?? "—"} · {r.files_scanned} files</span>
          {r.fork && <span className="flex items-center gap-1 rounded-full bg-warn/10 px-2 py-0.5 text-xs text-warn"><GitFork size={11} /> fork</span>}
          {code.demo && <span className="rounded-full bg-raised px-2 py-0.5 text-xs text-muted">Sample</span>}
        </p>
      ))}
      <ul className="divide-y divide-line rounded-md border border-line">
        {code.claims.map(c => (
          <li key={c.claim_id ?? c.claim} title={c.line} className="flex items-center gap-3 px-4 py-2.5 text-sm">
            <span className="min-w-0 flex-1"><span className="block truncate">{c.claim}</span>{c.reason && <span className="text-xs text-muted">{c.reason}</span>}</span>
            {c.file && <span className="shrink-0 font-mono text-xs text-muted">{shortFile(c.file)}:{c.line_number}</span>}
            <span className={`w-28 shrink-0 text-right text-xs ${CODE_LOOK[c.status].className}`}>{CODE_LOOK[c.status].text}</span>
          </li>
        ))}
      </ul>
      {code.links.map(l => (
        <p key={l.url} className="flex items-center gap-2 text-xs text-muted">
          <ExternalLink size={13} className={l.ok ? "text-good" : ""} /> {l.url} · {l.detail}
        </p>
      ))}
    </div>
  );
}

function claimLabel(report: Report, id: string) {
  const context = report.claim_contexts?.find(c => c.id === id);
  if (context?.section === 'experience') return 'Experience';
  if (context?.section === 'project') return `Project · ${report.projects?.find(p => p.id === context.project_id)?.name ?? 'Unassigned project'}`;
  return 'Other';
}

function findingGroups(report: Report, findings: Finding[]) {
  if (!report.claim_contexts?.length) return [{ label: '', findings }];
  const groups = new Map<string, { label: string; findings: Finding[]; order: number }>();
  for (const finding of findings) {
    const context = report.claim_contexts.find(c => c.id === finding.criterion_id);
    const key = context?.section === 'project' ? `project:${context.project_id}` : context?.section ?? 'other';
    if (!groups.has(key)) groups.set(key, { label: claimLabel(report, finding.criterion_id), findings: [],
      order: context?.section === 'experience' ? 0 : context?.section === 'project' ? 1 : 2 });
    groups.get(key)!.findings.push(finding);
  }
  return [...groups.values()].sort((a, b) => a.order - b.order);
}

function Results({ report, code, onDelete, onRestart, saved, retry, cached }: {
  report: Report; code: CodeResult | null; onDelete: () => void; onRestart: () => void; saved: string;
  retry?: () => void; cached?: boolean;
}) {
  const findings = report.final?.findings ?? [];
  const count = (s: Status) => findings.filter(f => f.status === s).length;
  const claimText = Object.fromEntries(report.criteria.map(c => [c.id, c.description]));
  return (
    <section className="space-y-4">
      {saved && <p className="text-xs text-muted">{saved}</p>}
      <RunMetrics report={report} />
      {cached && <p className="text-xs text-good">Reused a completed analysis · no new model calls</p>}
      {Array.isArray(report.audit.reused_steps) && report.audit.reused_steps.length > 0 && <p className="text-xs text-muted">Validated steps reused: {report.audit.reused_steps.join(", ")}</p>}
      {report.criteria.length > 0 && (
        <div className={`grid gap-4 ${code ? "md:grid-cols-[2fr_1fr]" : ""}`}>
          <Coverage findings={findings} totalClaims={report.criteria.length} />
          {code && <CodeCoverage code={code} claims={report.criteria.map(c => c.description)} />}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-5">
        {(["demonstrated", "needs_verification", "not_assessed"] as Status[]).map(s => {
          const { text, className, Icon } = LOOK[s];
          return <span key={s} className={`flex items-center gap-1.5 text-sm ${className}`}><Icon size={15} /> {count(s)} {text}</span>;
        })}
        {report.demo && <span className="rounded-full bg-raised px-2.5 py-1 text-xs text-muted">Sample</span>}
        <span className="ml-auto flex items-center gap-4">
          {report.run_id && <button onClick={onDelete} title="Delete report" className="text-muted hover:text-ink"><Trash2 size={16} /></button>}
          <button onClick={onRestart} className="btn-ghost"><RotateCcw size={15} /> New check</button>
        </span>
      </div>
      {report.status !== "complete" && <p className="text-sm text-warn">Partial result. {partialReason(report)}</p>}
      {code && code.scope_version !== 2 && <p className="text-xs text-muted">Earlier code check: project-to-repository mapping was not recorded.</p>}
      {retry && <button className="btn-primary" onClick={retry}>Retry failed steps</button>}
      <div className="card divide-y divide-line">
        {findingGroups(report, findings).map(group => <section key={group.label}>
          {group.label && <h3 className="bg-raised/40 px-5 py-3 text-sm font-medium">{group.label}</h3>}
          <div className="divide-y divide-line">{group.findings.map(f => <Row key={f.criterion_id} finding={f}
            claim={claimText[f.criterion_id]} report={report}
            code={code?.claims.find(c => c.claim_id ? c.claim_id === f.criterion_id : c.claim === claimText[f.criterion_id])} />)}</div>
        </section>)}
        {!report.final && report.criteria.map(c => <div key={c.id} className="space-y-3 p-5">
          {report.claim_contexts?.length ? <p className="text-xs text-muted">{claimLabel(report, c.id)}</p> : null}
          <p className="text-sm font-medium">{c.description}</p>
          <p className="text-xs text-warn">Combined assessment unavailable; individual reviews below are provisional.</p>
          <ReviewerPanel report={report} criterionId={c.id} />
        </div>)}
      </div>
      <details className="card group p-4">
        <summary className="flex cursor-pointer list-none items-center gap-2 text-sm text-muted">
          <ChevronDown size={15} className="-rotate-90 transition-transform group-open:rotate-0" /> Pipeline
        </summary>
        <div className="mt-4"><Pipeline report={report} /></div>
      </details>
      <Feedback key={report.run_id} report={report} />
    </section>
  );
}

// Support is backed / assessed. Coverage is assessed / selected. Unassessed
// claims remain visible without counting against the interview support rate.
export function Coverage({ findings, totalClaims }: { findings: Finding[]; totalClaims?: number }) {
  const total = totalClaims ?? findings.length;
  const backed = findings.filter(f => f.status === "demonstrated").length;
  const assessed = findings.filter(f => f.status === "demonstrated" || f.status === "needs_verification").length;
  const coverage = total ? Math.round((assessed / total) * 100) : 0;
  return (
    <div className="card flex flex-wrap items-center gap-6 p-5">
      <div role="group" aria-label="Interview score">
        {assessed
          ? <p className="text-4xl font-semibold tabular-nums">{backed}<span className="text-xl text-muted">/{assessed}</span></p>
          : <p className="text-2xl font-semibold text-muted">Not assessed</p>}
        <p className="mt-1 text-xs text-muted">assessed claims backed</p>
        {assessed > 0 && <p className="mt-1 text-xs text-good">{Math.round((backed / assessed) * 100)}% backed among assessed claims</p>}
      </div>
      <div className="min-w-48 flex-1">
        <p className="mb-2 text-xs font-medium">Assessment coverage</p>
        <div role="progressbar" aria-label="Assessment coverage" aria-valuemin={0} aria-valuemax={100}
             aria-valuenow={coverage} aria-valuetext={total ? `${assessed} of ${total} claims assessed` : "No claims selected"}
             className="flex h-2.5 overflow-hidden rounded-full bg-raised">
          <span className="bg-accent" style={{ width: `${coverage}%` }} />
        </div>
        <p className="mt-2 text-xs text-muted">{total ? `${assessed}/${total} claims assessed · ${coverage}%` : "No claims selected"}</p>
        {total > assessed && <p className="mt-1 text-xs text-muted">{total - assessed} claim{total - assessed === 1 ? "" : "s"} not assessed</p>}
      </div>
    </div>
  );
}

// Code evidence is a separate number on purpose: a word found in code is weaker evidence than an interview answer.
export function CodeCoverage({ code, claims }: { code: CodeResult; claims: string[] }) {
  const { found, total } = codeCounts(code, claims);
  return (
    <div className="card flex items-center gap-4 p-5">
      <CodeIcon size={22} className="text-accent" />
      <div>
        {total ? <p className="text-3xl font-semibold tabular-nums">{found}<span className="text-lg text-muted">/{total}</span></p>
          : <p className="text-xl font-semibold text-muted">Not checked</p>}
        <p className="text-xs text-muted">{total ? "found among code-checked claims" : "No claims were code-checked"}</p>
        {claims.length > total && <p className="mt-1 text-xs text-muted">{claims.length - total} claim{claims.length - total === 1 ? '' : 's'} excluded from code score</p>}
      </div>
    </div>
  );
}

function Row({ finding, claim, report, code }: { finding: Finding; claim: string; report: Report; code?: CodeMatch }) {
  const [open, setOpen] = useState(false);
  const { text, className, Icon } = LOOK[finding.status];
  const questions = (report.follow_ups ?? []).filter(q => q.criterion_id === finding.criterion_id);
  const proof = finding.evidence[0]?.quote;
  return (
    <div>
      <button onClick={() => setOpen(o => !o)} className="grid w-full grid-cols-[minmax(0,5fr)_minmax(0,6fr)_9rem] items-center gap-4 px-5 py-4 text-left hover:bg-raised/40">
        <span>
          <span className="block text-sm font-medium">{claim}</span>
          {code && (
            <span className={`mt-1 flex items-center gap-1.5 text-xs ${CODE_LOOK[code.status].className}`}>
              <CodeIcon size={12} /> {CODE_LOOK[code.status].text}{code.file ? ` · ${shortFile(code.file)}:${code.line_number}` : ""}
            </span>
          )}
        </span>
        <span className="truncate text-sm text-muted">{proof ? `“${proof}”` : "—"}</span>
        <span className={`flex items-center justify-end gap-1.5 text-sm ${className}`}><Icon size={15} /> {text}</span>
      </button>
      {open && (
        <div className="space-y-3 px-5 pb-5">
          {finding.evidence.map(e => (
            <p key={e.source_id + e.quote} className="flex gap-2 text-sm"><Quote size={13} className="mt-1 shrink-0 text-accent" /> {e.quote}</p>
          ))}
          <p className="text-sm text-muted">{finding.explanation}</p>
          {code?.reason && <p className="text-xs text-muted">{code.reason}</p>}
          <ReviewerPanel report={report} criterionId={finding.criterion_id} finding={finding} />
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

export function ReviewerPanel({ report, criterionId, finding }: { report: Report; criterionId: string; finding?: Finding }) {
  const reviews = reviewerComparison(report, criterionId);
  const disagreed = new Set(reviews.map(r => r.status)).size > 1;
  return <div className="rounded-md border border-line p-3" aria-label="Reviewer comparison">
    <p className="mb-3 text-xs font-medium">{disagreed ? "Reviewers disagreed" : "Reviewer assessments"}</p>
    <div className="grid gap-4 md:grid-cols-3">
      {reviews.map(review => <div key={review.reviewer} className="space-y-2 text-xs">
        <p className="font-medium">{review.reviewer} · {LOOK[review.status].text}</p>
        <p className="text-muted">{review.explanation}</p>
        {review.evidence.map(e => <blockquote key={e.source_id + e.quote} className="border-l border-accent pl-2">“{e.quote}”</blockquote>)}
      </div>)}
      {!reviews.length && <p className="text-xs text-muted">No validated reviewer output yet.</p>}
      {finding && <div className="space-y-2 text-xs"><p className="font-medium">Combined assessment · {LOOK[finding.status].text}</p>
        <p className="text-muted">{finding.explanation}</p><p>{finding.resolution?.replaceAll("_", " ")}</p></div>}
    </div>
    <p className="mt-3 text-xs text-muted">Matching reviewers keep their agreed status. Agreement does not establish correctness or fairness.</p>
  </div>;
}
