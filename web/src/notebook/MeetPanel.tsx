import { useEffect, useRef, useState } from "react";
import { ExternalLink, Link2, Link2Off, PlayCircle, RefreshCw, Video, XCircle } from "lucide-react";
import { api } from "../api";
import type { ImportInput, MeetJob } from "./types";

const BASE = "/api/integrations/google";
const LABELS: Record<string, string> = {
  waiting: "Waiting for transcript", processing: "Checking Google", needs_speakers: "Ready: confirm speakers",
  complete: "Notebook ready", failed: "Needs attention", expired: "Stopped waiting", cancelled: "Cancelled",
};
const ACTIVE = ["waiting", "processing", "needs_speakers"];

export interface Prepared {
  job_id: string; display_names: Record<string, string>; notebook_input: ImportInput; provenance: { provider: string };
}

// Real Google OAuth (read-only). The sample import is synthetic and says so.
export default function MeetPanel({ onPrepared, refreshKey }: { onPrepared: (data: Prepared) => boolean; refreshKey: number }) {
  const [status, setStatus] = useState<{ connected: boolean; configured: boolean } | null>(null);
  const [jobs, setJobs] = useState<MeetJob[]>([]);
  const [meetings, setMeetings] = useState<{ name: string; start_time?: string; end_time?: string }[] | null>(null);
  const [code, setCode] = useState("");
  const [message, setMessage] = useState("");
  const autoOpen = useRef<string | null>(null);

  async function refresh() {
    const data = await api<{ jobs: MeetJob[] }>(`${BASE}/jobs`);
    setJobs(data.jobs);
    const ready = data.jobs.find(j => j.id === autoOpen.current && j.status === "needs_speakers");
    if (ready) { autoOpen.current = null; await prepare(ready); }
  }
  async function prepare(job: MeetJob) {
    const data = await api<Prepared>(`${BASE}/jobs/${encodeURIComponent(job.id)}/prepare`);
    setMessage(onPrepared(data) ? "Transcript loaded. Confirm the speakers." : "Save or discard your notebook edits first.");
  }
  const guard = (step: () => Promise<void>) => step().catch(e => setMessage(e.message));

  useEffect(() => {
    guard(async () => {
      const data = await api<{ connected: boolean; configured: boolean; worker_error?: string; worker_running?: boolean }>(`${BASE}/status`);
      setStatus(data);
      const outcome = new URLSearchParams(window.location.search).get("google");
      if (outcome === "denied") setMessage("Google access was not approved.");
      if (outcome === "connection_failed") setMessage("Connection did not finish. Check the OAuth setup and try again.");
      if (data.worker_error) setMessage(data.worker_error);
      await refresh();
    });
    const timer = setInterval(() => guard(refresh), 3000);
    return () => clearInterval(timer);
  }, []);
  useEffect(() => { if (refreshKey) guard(refresh); }, [refreshKey]);

  const connect = () => guard(async () => {
    const { authorization_url } = await api<{ authorization_url: string }>(`${BASE}/connect`, "POST");
    const url = new URL(authorization_url);
    if (url.origin !== "https://accounts.google.com") throw new Error("Unexpected sign-in address.");
    window.location.assign(url.href);
  });
  const start = (body: object, path = "/jobs") => guard(async () => {
    const job = await api<MeetJob>(`${BASE}${path}`, "POST", body);
    autoOpen.current = job.id;
    setMessage(job.status === "complete" ? "Already imported. Open it below." : "Import queued.");
    await refresh();
  });

  return (
    <section className="card space-y-3 p-4">
      <h3 className="flex items-center gap-2 text-sm font-semibold"><Video size={15} /> Google Meet</h3>
      <p className="text-xs text-muted">
        {!status ? "Checking…" : status.connected ? "Connected · read-only" : status.configured ? "Not connected" : "Needs OAuth setup (docs/GOOGLE_MEET_SETUP.md)"}
      </p>
      <div className="flex flex-wrap gap-2">
        {status?.connected
          ? <button className="btn-ghost py-1.5 text-xs" onClick={() => guard(async () => { await api(`${BASE}/disconnect`, "POST"); setStatus({ ...status, connected: false }); })}><Link2Off size={14} /> Disconnect</button>
          : <button className="btn-ghost py-1.5 text-xs" disabled={!status?.configured} onClick={connect}><Link2 size={14} /> Connect</button>}
        <button className="btn-ghost py-1.5 text-xs" onClick={() => start({}, "/demo")}><PlayCircle size={14} /> Sample import</button>
      </div>
      {status?.connected && (
        <div className="space-y-2">
          <div className="flex gap-2">
            <input aria-label="Meet code" className="field py-1.5" placeholder="abc-defg-hij (optional)" maxLength={200} value={code} onChange={e => setCode(e.target.value)} />
            <button className="btn-ghost py-1.5 text-xs" onClick={() => guard(async () => setMeetings((await api<{ meetings: typeof meetings }>(`${BASE}/meetings?code=${encodeURIComponent(code.trim())}`)).meetings))}>
              <RefreshCw size={14} /> Load
            </button>
          </div>
          {meetings?.map(m => (
            <button key={m.name} className="block w-full rounded-md bg-page px-3 py-2 text-left text-xs hover:bg-raised"
                    onClick={() => start({ conference_record: m.name })}>
              {m.start_time ? new Date(m.start_time).toLocaleString() : m.name} · {m.end_time ? "ended" : "in progress"}
            </button>
          ))}
          {meetings && !meetings.length && <p className="text-xs text-muted">No meetings found.</p>}
        </div>
      )}
      {jobs.map(job => (
        <div key={job.id} className="rounded-md bg-page p-3 text-xs">
          <p className="font-medium">{job.provider === "demo" ? "Sample import" : "Meet import"} · {LABELS[job.status] ?? job.status}</p>
          <p className="mt-0.5 text-muted">{job.message}</p>
          <div className="mt-2 flex flex-wrap gap-3">
            {job.status === "needs_speakers" && <button className="text-accent hover:underline" onClick={() => guard(() => prepare(job))}>Confirm speakers</button>}
            {job.status === "complete" && job.notebook_id && <a className="inline-flex items-center gap-1 text-accent hover:underline" href={`/notebook?id=${encodeURIComponent(job.notebook_id)}`}>Open <ExternalLink size={12} /></a>}
            {ACTIVE.includes(job.status) && <button className="inline-flex items-center gap-1 text-muted hover:text-ink" onClick={() => guard(async () => { await api(`${BASE}/jobs/${encodeURIComponent(job.id)}/action`, "POST", { action: "cancel" }); await refresh(); })}><XCircle size={12} /> Cancel</button>}
            {["failed", "expired", "cancelled"].includes(job.status) && <button className="text-muted hover:text-ink" onClick={() => guard(async () => { await api(`${BASE}/jobs/${encodeURIComponent(job.id)}/action`, "POST", { action: "retry" }); autoOpen.current = job.id; await refresh(); })}>Retry</button>}
          </div>
        </div>
      ))}
      {message && <p role="status" className="text-xs text-warn">{message}</p>}
    </section>
  );
}
