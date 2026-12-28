import { useEffect, useState } from "react";
import { ApiError, DEMO, errorText, logout, Me, me } from "./api";
import Ask from "./Ask";
import Documents from "./Documents";
import DocumentView from "./DocumentView";
import Login from "./Login";
import Home, { SiteFooter, SiteHeader } from "./Home";
import Queue from "./Queue";
import Results from "./Results";
import Samples from "./Samples";
import SettingsView from "./SettingsView";

const TITLES: Record<string, string> = {
  documents: "Documents", document: "Document", review: "Review", ask: "Ask", settings: "Settings", results: "Results", samples: "Samples",
};
const route = () => location.hash.replace(/^#\/?/, "").split("/");

export default function App() {
  const [user, setUser] = useState<Me | null | undefined>(undefined); // undefined: not known yet
  const [at, setAt] = useState(route);
  const [error, setError] = useState("");

  useEffect(() => {
    me().then(setUser, (e) => {
      setUser(null);
      if (!(e instanceof ApiError && e.status === 401)) setError(errorText(e));
    });
    const onHash = () => setAt(route());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const [view, docId, subId] = at;
  useEffect(() => {
    document.title = TITLES[view] ? `${TITLES[view]} · paperProof` : "paperProof";
    if (view !== "how") window.scrollTo({ top: 0, behavior: "instant" });
  }, [view, docId]);

  if (DEMO && (!view || view === "how" || view === "results" || view === "samples"))
    return (
      <div className="site">
        <SiteHeader view={view} />
        <main>{view === "results" ? <Results /> : view === "samples" ? <Samples /> : <Home section={view} />}</main>
        <SiteFooter />
      </div>
    );
  if (user === undefined) return null;
  if (user === null)
    return (
      <>
        <Login onLogin={setUser} />
        {error && <p className="reason">{error}</p>}
      </>
    );

  const can = (scope: string) => user.scopes.includes(scope);
  const tab = (name: string, title: string) => (
    <a className={view === name || (name === "documents" && (!view || view === "document")) ? "tab on" : "tab"} href={`#/${name}`}>
      {title}
    </a>
  );
  return (
    <div className="app">
      <header className="bar">
        <a className="logo" href="#/">paperProof</a>
        <nav className="tabs">
          {tab("documents", "Documents")}
          {tab("review", "Review")}
          {tab("ask", "Ask")}
          {can("admin") && tab("settings", "Settings")}
        </nav>
        <span className="user">
          {DEMO ? (
            <a href="#/samples">Samples</a>
          ) : (
            <>
            {user.email}{" "}
            <button
              onClick={() =>
                logout().then(
                  () => setUser(null),
                  (e) => setError(errorText(e)),
                )
              }
            >
              Sign out
            </button>
            </>
          )}
        </span>
      </header>
      <main>
      {error && <p className="reason">{error}</p>}
      {view === "document" && docId ? (
        <DocumentView key={`${docId}/${subId}`} docId={docId} subId={subId} canReview={can("review:write")} />
      ) : view === "ask" ? (
        <Ask key={docId} docId={docId || undefined} />
      ) : view === "review" ? (
        <Queue />
      ) : view === "settings" && can("admin") ? (
        <SettingsView />
      ) : (
        <Documents canUpload={!DEMO && can("documents:write")} canDelete={!DEMO && can("admin")} />
      )}
      </main>
    </div>
  );
}
