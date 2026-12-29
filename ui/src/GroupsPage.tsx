import { useDeferredValue, useState } from "react";
import type { GroupRow, Project } from "./api";
import { Notice, useLoad } from "./App";
import { ago, splitName } from "./frames";

const PAGE = 50;

export function GroupsPage({ project }: { project: Project }) {
  const [status, setStatus] = useState("open");
  const [sort, setSort] = useState("events");
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const q = useDeferredValue(search);
  const query = new URLSearchParams({ q, sort, limit: String(PAGE), offset: String(offset) });
  if (status) query.set("status", status);
  const { data, error } = useLoad<{ groups: GroupRow[]; total: number }>(
    `/projects/${project.id}/groups?${query}`,
  );
  const change = (set: (value: string) => void) => (value: string) => {
    set(value);
    setOffset(0);
  };
  return (
    <>
      <div className="title">
        <h1>
          {project.events.toLocaleString()} reports, {project.groups.toLocaleString()} bugs
        </h1>
      </div>
      <div className="filters">
        <input
          type="search"
          placeholder="Search type, message or frame"
          aria-label="Search"
          value={search}
          onChange={(e) => change(setSearch)(e.target.value)}
        />
        <select
          aria-label="Status"
          value={status}
          onChange={(e) => change(setStatus)(e.target.value)}
        >
          <option value="open">Open</option>
          <option value="resolved">Resolved</option>
          <option value="ignored">Ignored</option>
          <option value="">All</option>
        </select>
        <select aria-label="Sort" value={sort} onChange={(e) => change(setSort)(e.target.value)}>
          <option value="events">Most reports</option>
          <option value="last_seen">Last seen</option>
          <option value="first_seen">Newest</option>
        </select>
      </div>
      {error && <Notice>{error}</Notice>}
      {data?.groups.length === 0 && (
        <p className="quiet pad">{q ? "Nothing matches this search." : "No bugs here."}</p>
      )}
      <ul className="groups">
        {data?.groups.map((g) => {
          const [path, name] = splitName(g.top_frame ?? "");
          return (
            <li key={g.id}>
              <a href={`#/${project.id}/groups/${g.id}`}>
                <span className="count">{g.events.toLocaleString()}</span>
                <span className="what">
                  <strong>{splitName(g.type)[1]}</strong>
                  {g.message && <span> {g.message}</span>}
                  <code>
                    <i>{path}</i>
                    {name}
                  </code>
                </span>
                <span className="meta">
                  {g.regressed_at && g.status === "open" && <b className="tag">came back</b>}
                  <span>{g.signatures > 1 ? `${g.signatures} variants` : ""}</span>
                  <span>{ago(g.last_seen)}</span>
                </span>
              </a>
            </li>
          );
        })}
      </ul>
      {data && data.total > PAGE && (
        <div className="pager">
          <button disabled={offset === 0} onClick={() => setOffset(offset - PAGE)}>
            Previous
          </button>
          <span className="quiet">
            {offset + 1} to {Math.min(offset + PAGE, data.total)} of {data.total}
          </span>
          <button disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)}>
            Next
          </button>
        </div>
      )}
    </>
  );
}
