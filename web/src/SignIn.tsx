import { useState, type FormEvent } from "react";
import { LogIn, UserPlus } from "lucide-react";
import { ApiError, api } from "./api";

const MESSAGES: Record<number, string> = {
  401: "Wrong username or password.",
  409: "That username is taken.",
  422: "Use 3–40 letters, numbers, _ or -, and a 12–128 character password.",
  429: "Too many attempts. Wait a minute.",
  403: "Sign-in origin rejected. Check the server origin setting.",
  503: "Account storage is unavailable.",
};

export default function SignIn({ onSignedIn }: { onSignedIn: () => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const mode = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value") === "register" ? "register" : "login";
    setBusy(true); setError("");
    try {
      await api(`/api/auth/${mode}`, "POST", { username, password });
      onSignedIn();
    } catch (e) {
      setError(e instanceof ApiError ? MESSAGES[e.status] ?? "Sign-in failed. Try again." : "Sign-in failed.");
    } finally {
      setPassword(""); setBusy(false);
    }
  }

  return (
    <div className="grid min-h-full place-items-center px-6">
      <form onSubmit={submit} className="card w-full max-w-sm p-7">
        <img src="/logo.svg" alt="" className="mb-5 h-10 w-10" />
        <h1 className="text-xl font-semibold">Review Council</h1>
        <p className="mb-6 mt-1 text-sm text-muted">Sign in to keep reports private.</p>
        <label className="label" htmlFor="username">Username</label>
        <input id="username" className="field mb-4" autoComplete="username" required minLength={3} maxLength={40}
               pattern="[A-Za-z0-9_-]{3,40}" value={username} onChange={e => setUsername(e.target.value)} />
        <label className="label" htmlFor="password">Password</label>
        <input id="password" type="password" className="field mb-5" autoComplete="current-password" required
               minLength={12} maxLength={128} value={password} onChange={e => setPassword(e.target.value)} />
        {error && <p role="alert" className="mb-4 text-sm text-warn">{error}</p>}
        <div className="flex gap-2">
          <button className="btn-primary flex-1" type="submit" value="login" disabled={busy}><LogIn size={15} /> Sign in</button>
          <button className="btn-ghost flex-1" type="submit" value="register" disabled={busy}><UserPlus size={15} /> Create account</button>
        </div>
      </form>
    </div>
  );
}
