import { useCallback, useEffect, useState } from "react";
import { LogOut } from "lucide-react";
import { api } from "./api";
import type { Identity } from "./types";
import SignIn from "./SignIn";
import ClaimsPage from "./claims/ClaimsPage";
import ReviewPage from "./review/ReviewPage";
import NotebookPage from "./notebook/NotebookPage";

export default function App() {
  const [identity, setIdentity] = useState<Identity | null>(null);
  const [error, setError] = useState("");

  const refresh = useCallback(() => {
    api<Identity>("/api/auth/me").then(setIdentity).catch(e => setError(e.message));
  }, []);
  useEffect(refresh, [refresh]);

  async function signOut() {
    await api("/api/auth/logout", "POST").catch(e => setError(e.message));
    refresh();
  }

  if (!identity) return <div className="grid h-full place-items-center text-sm text-muted">{error || "Loading…"}</div>;
  if (!identity.authenticated) return <SignIn onSignedIn={refresh} />;

  // The claim checker is the product. The skill review and notebook stay reachable by address.
  const here = window.location.pathname;
  const page = here.startsWith("/notebook") ? <NotebookPage key={identity.user?.id} />
    : here.startsWith("/review") ? <ReviewPage key={identity.user?.id} />
    : <ClaimsPage key={identity.user?.id} />;

  return (
    <div className="flex min-h-full flex-col">
      <header className="flex items-center gap-3 border-b border-line px-8 py-3.5">
        <a href="/check" className="mr-auto flex items-center gap-2.5 text-[15px] font-semibold">
          <img src="/logo.svg" alt="" className="h-7 w-7" /> Review Council
        </a>
        <span className="text-xs text-muted">{identity.user?.username}</span>
        {identity.required && (
          <button onClick={signOut} title="Sign out" className="text-muted hover:text-ink"><LogOut size={15} /></button>
        )}
      </header>
      <main className="min-w-0 flex-1">{page}</main>
    </div>
  );
}
