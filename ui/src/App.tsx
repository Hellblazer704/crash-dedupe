import { type FormEvent, type ReactNode, useCallback, useEffect, useState } from "react";
import { ApiError, call, type Project, token } from "./api";
import { GroupPage } from "./GroupPage";
import { GroupsPage } from "./GroupsPage";
import { HistoryPage } from "./HistoryPage";
import { SuggestionsPage } from "./SuggestionsPage";

/** Load data, and load it again after a change. */
export function useLoad<T>(path: string): {
  data: T | null;
  error: string | null;
  reload: () => void;
} {
  const [state, setState] = useState<{ path: string; data: T | null; error: string | null }>({
    path,
    data: null,
    error: null,
  });
  const [turn, setTurn] = useState(0);
  useEffect(() => {
    let current = true;
    call<T>("GET", path).then(
      (data) => current && setState({ path, data, error: null }),
      (error: unknown) => {
        if (!current) return;
        if (error instanceof ApiError && (error.status === 401 || error.status === 403)) {
          token.clear();
          window.dispatchEvent(new Event("signed-out"));
        }
        setState({ path, data: null, error: String((error as Error).message) });
      },
    );
    return () => {
      current = false;
    };
  }, [path, turn]);
  const reload = useCallback(() => setTurn((n) => n + 1), []);
  // Never show the data of the previous path under the new one.
  return state.path === path ? { ...state, reload } : { data: null, error: null, reload };
}

export function Notice({ children }: { children: ReactNode }) {
  return (
    <p className="notice" role="alert">
      {children}
    </p>
  );
}

function SignIn({ onDone }: { onDone: () => void }) {
  const [error, setError] = useState<string | null>(null);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    token.set(String(new FormData(event.currentTarget).get("token")));
    try {
      await call("GET", "/projects");
      onDone();
    } catch (problem) {
      token.clear();
      setError((problem as Error).message);
    }
  }
  return (
    <form className="sign-in" onSubmit={submit}>
      <h1>crash-dedupe</h1>
      <label htmlFor="token">Admin token</label>
      <input id="token" name="token" type="password" autoComplete="current-password" required />
      {error && <Notice>{error}</Notice>}
      <button className="primary">Sign in</button>
    </form>
  );
}

function useHash(): string[] {
  const [hash, setHash] = useState(location.hash);
  useEffect(() => {
    const update = () => setHash(location.hash);
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  return hash.replace(/^#\/?/, "").split("/").filter(Boolean);
}

function Shell() {
  const { data: projects, error, reload } = useLoad<Project[]>("/projects");
  const [first, page = "groups", id] = useHash();
  // The counts in the title change when bugs are merged on another page.
  useEffect(reload, [reload, page, id]);
  if (error) return <Notice>{error}</Notice>;
  if (!projects) return <p className="quiet pad">Loading…</p>;
  const project = projects.find((p) => p.id === Number(first)) ?? projects[0];
  if (!project)
    return (
      <div className="pad">
        <h1>No projects yet</h1>
        <p>Create one with the API, then send it events:</p>
        <pre>{`curl -X POST ${location.origin}/api/v1/projects \\
  -H "Authorization: Bearer $CRASH_DEDUPE_ADMIN_TOKEN" \\
  -H "Content-Type: application/json" -d '{"name": "shop"}'`}</pre>
      </div>
    );
  const base = `#/${project.id}`;
  const tabs = [
    ["groups", "Bugs"],
    ["suggestions", "Suggested merges"],
    ["history", "History"],
  ] as const;
  return (
    <>
      <header>
        <a className="brand" href={base}>
          crash-dedupe
        </a>
        <select
          aria-label="Project"
          value={project.id}
          onChange={(e) => (location.hash = `#/${e.target.value}`)}
        >
          {projects.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
        <nav>
          {tabs.map(([key, label]) => (
            <a key={key} href={`${base}/${key}`} aria-current={page === key ? "page" : undefined}>
              {label}
            </a>
          ))}
        </nav>
      </header>
      <main>
        {page === "groups" && !id && <GroupsPage key={project.id} project={project} />}
        {page === "groups" && id && <GroupPage key={id} id={Number(id)} base={base} />}
        {page === "suggestions" && <SuggestionsPage project={project} base={base} />}
        {page === "history" && <HistoryPage project={project} base={base} />}
      </main>
    </>
  );
}

export function App() {
  const [signedIn, setSignedIn] = useState(token.get() !== null);
  useEffect(() => {
    const signOut = () => setSignedIn(false);
    window.addEventListener("signed-out", signOut);
    return () => window.removeEventListener("signed-out", signOut);
  }, []);
  return signedIn ? <Shell /> : <SignIn onDone={() => setSignedIn(true)} />;
}
