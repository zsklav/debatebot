import { useCallback, useEffect, useState } from "react";
import { BookOpen, LogOut, Scale } from "lucide-react";
import { api } from "./api";
import type { Identity } from "./types";
import SignIn from "./SignIn";
import ReviewPage from "./review/ReviewPage";
import NotebookPage from "./notebook/NotebookPage";

const NAV = [
  { href: "/review", label: "Review", icon: Scale },
  { href: "/notebook", label: "Notebook", icon: BookOpen },
];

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

  if (!identity) {
    return <div className="grid h-full place-items-center text-sm text-muted">{error || "Loading…"}</div>;
  }
  if (!identity.authenticated) return <SignIn onSignedIn={refresh} />;

  const here = window.location.pathname;
  return (
    <div className="flex min-h-full">
      <aside className="sticky top-0 flex h-screen w-56 shrink-0 flex-col border-r border-line bg-panel px-3 py-4">
        <a href="/review" className="mb-6 flex items-center gap-2.5 px-2 text-[15px] font-semibold">
          <img src="/logo.svg" alt="" className="h-7 w-7" /> Review Council
        </a>
        <nav className="flex flex-col gap-1">
          {NAV.map(({ href, label, icon: Icon }) => (
            <a key={href} href={href}
               className={`flex items-center gap-2.5 rounded-md px-2.5 py-2 text-sm ${here.startsWith(href) ? "bg-raised text-ink" : "text-muted hover:text-ink"}`}>
              <Icon size={16} /> {label}
            </a>
          ))}
        </nav>
        <div className="mt-auto border-t border-line px-2 pt-3 text-xs text-muted">
          <div className="truncate">{identity.user?.username}</div>
          {identity.required && (
            <button onClick={signOut} className="mt-2 flex items-center gap-1.5 hover:text-ink">
              <LogOut size={13} /> Sign out
            </button>
          )}
        </div>
      </aside>
      <main className="min-w-0 flex-1">
        {here.startsWith("/notebook") ? <NotebookPage key={identity.user?.id} /> : <ReviewPage key={identity.user?.id} />}
      </main>
    </div>
  );
}
