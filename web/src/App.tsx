import { useEffect, useState } from "react";
import { ApiError, DEMO, errorText, logout, Me, me } from "./api";
import Ask from "./Ask";
import Documents from "./Documents";
import DocumentView from "./DocumentView";
import Login from "./Login";
import Queue from "./Queue";
import SettingsView from "./SettingsView";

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

  if (user === undefined) return null;
  if (user === null)
    return (
      <>
        <Login onLogin={setUser} />
        {error && <p className="reason">{error}</p>}
      </>
    );

  const can = (scope: string) => user.scopes.includes(scope);
  const [view, docId, subId] = at;
  const tab = (name: string, title: string) => (
    <a className={view === name ? "tab on" : "tab"} href={`#/${name}`}>
      {title}
    </a>
  );
  return (
    <main>
      <header>
        <h1>paperProof</h1>
        <nav>
          {tab("documents", "Documents")}
          {tab("review", "Review")}
          {tab("ask", "Ask")}
          {can("admin") && tab("settings", "Settings")}
        </nav>
        <span className="user">
          {user.email}{" "}
          {!DEMO && (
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
          )}
        </span>
      </header>
      {DEMO && (
        <p className="demo">
          <b>Live demo.</b> Drop in a PDF and the real pipeline reads it inside your browser: the file is not sent anywhere,
          and is gone when you close the tab. The other documents are made up. Scans, photos and questions about your own
          files need the <a href="https://github.com/AR10129/paperProof">full version</a>.
        </p>
      )}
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
        DEMO ? (
        <Documents canUpload={false} canDelete={false} />
      ) : (
        <Documents canUpload={can("documents:write")} canDelete={can("admin")} />
      )
      )}
    </main>
  );
}
