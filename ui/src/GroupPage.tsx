import { useState } from "react";
import { call, type GroupDetail, type SignatureRow, type Status } from "./api";
import { Notice, useLoad } from "./App";
import { Comparison } from "./Comparison";
import { ago, splitName } from "./frames";

function reason(s: SignatureRow): string {
  switch (s.decision_kind) {
    case "attach":
      return `Merged automatically, score ${s.score?.toFixed(2)}`;
    case "merge":
      return "Merged by a person";
    case "split":
      return "Split off by a person";
    case "undo":
      return "Put back by an undo";
    case null:
      return "First variant of this bug";
  }
}

export function GroupPage({ id, base }: { id: number; base: string }) {
  const { data: group, error, reload } = useLoad<GroupDetail>(`/groups/${id}`);
  const [chosen, setChosen] = useState<ReadonlySet<number>>(new Set());
  const [open, setOpen] = useState<number | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  async function run(action: () => Promise<unknown>) {
    setProblem(null);
    try {
      await action();
      setChosen(new Set());
      reload();
    } catch (e) {
      setProblem((e as Error).message);
    }
  }

  if (error) return <Notice>{error}</Notice>;
  if (!group) return <p className="quiet pad">Loading…</p>;
  const main = group.signatures[0];
  if (!main)
    return (
      <p className="pad">
        This bug was merged into another one.{" "}
        {group.moved_to && <a href={`${base}/groups/${group.moved_to}`}>Go to bug {group.moved_to}</a>}
      </p>
    );
  const total = group.signatures.reduce((n, s) => n + s.event_count, 0);
  const setStatus = (status: Status) => run(() => call("PATCH", `/groups/${id}`, { status }));
  return (
    <>
      <div className="title">
        <div>
          <h1>{splitName(main.types[0] ?? "")[1]}</h1>
          <p>{main.message}</p>
          <p className="quiet">
            Bug {id}, {total.toLocaleString()} reports, {group.status}
            {group.regressed_at &&
              group.status === "open" &&
              `, came back ${ago(group.regressed_at)}`}
          </p>
        </div>
        <div className="actions">
          {group.status !== "open" && <button onClick={() => setStatus("open")}>Reopen</button>}
          {group.status === "open" && (
            <>
              <button onClick={() => setStatus("ignored")}>Ignore</button>
              <button className="primary" onClick={() => setStatus("resolved")}>
                Resolve
              </button>
            </>
          )}
        </div>
      </div>
      {problem && <Notice>{problem}</Notice>}

      <section>
        <h2>
          {group.signatures.length === 1 ? "1 variant" : `${group.signatures.length} variants`}
        </h2>
        {group.signatures.length > 1 && (
          <p className="quiet">
            Open a variant to see why it is here. If some belong to a different bug, select them and
            split them off.
          </p>
        )}
        <ul className="variants">
          {group.signatures.map((s) => (
            <li key={s.id}>
              <div className="variant">
                {group.signatures.length > 1 && (
                  <input
                    type="checkbox"
                    aria-label={`Select variant ${s.id}`}
                    checked={chosen.has(s.id)}
                    onChange={() => {
                      const next = new Set(chosen);
                      if (!next.delete(s.id)) next.add(s.id);
                      setChosen(next);
                    }}
                  />
                )}
                <button
                  className="expand"
                  aria-expanded={open === s.id}
                  onClick={() => setOpen(open === s.id ? null : s.id)}
                >
                  <span className="count">{s.event_count.toLocaleString()}</span>
                  <code>{splitName(s.frames[0] ?? s.message)[1]}</code>
                  <span className="quiet">{reason(s)}</span>
                </button>
                {s.decision_kind === "attach" && (
                  <button onClick={() => run(() => call("POST", `/decisions/${s.decision_id}/undo`))}>
                    Undo merge
                  </button>
                )}
              </div>
              {open === s.id &&
                (s.explanation && s.matched_frames ? (
                  <Comparison
                    left={s.frames}
                    right={s.matched_frames}
                    shared={s.explanation.shared_frames}
                    leftTitle="This variant"
                    rightTitle={`Matched variant ${s.explanation.matched_signature}`}
                  />
                ) : (
                  <pre>{s.example}</pre>
                ))}
            </li>
          ))}
        </ul>
        {chosen.size > 0 && (
          <button
            className="primary"
            disabled={chosen.size === group.signatures.length}
            onClick={() => run(() => call("POST", `/groups/${id}/split`, { signature_ids: [...chosen] }))}
          >
            Split {chosen.size} into a new bug
          </button>
        )}
      </section>

      <section>
        <h2>Latest reports</h2>
        <div className="scroll">
          <table className="events">
            <tbody>
              {group.recent_events.map((e) => (
                <tr key={e.event_id}>
                  <td>
                    <time dateTime={e.occurred_at}>{new Date(e.occurred_at).toLocaleString()}</time>
                  </td>
                  <td>{e.message}</td>
                  <td className="quiet">{[e.release, e.environment].filter(Boolean).join(", ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}
