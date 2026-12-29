import { useState } from "react";
import { call, type Decision, type Project } from "./api";
import { Notice, useLoad } from "./App";
import { ago } from "./frames";

function Description({ d, base }: { d: Decision; base: string }) {
  const move = d.moves[0];
  if (!move) return null;
  const bug = (id: number) => <a href={`${base}/groups/${id}`}>bug {id}</a>;
  const what = d.moves.length === 1 ? "1 variant" : `${d.moves.length} variants`;
  switch (d.kind) {
    case "attach":
      return (
        <>
          Added {what} to {bug(move.to_group)}, score {d.score?.toFixed(2)}
        </>
      );
    case "merge":
      return (
        <>
          Merged bug {move.from_group} into {bug(move.to_group)}
        </>
      );
    case "split":
      return (
        <>
          Split {what} of {bug(move.from_group!)} off as {bug(move.to_group)}
        </>
      );
    case "undo":
      return (
        <>
          Undid change {d.undoes}, {what} moved to {bug(move.to_group)}
        </>
      );
  }
}

export function HistoryPage({ project, base }: { project: Project; base: string }) {
  const { data, error, reload } = useLoad<Decision[]>(`/projects/${project.id}/decisions?limit=200`);
  const [problem, setProblem] = useState<string | null>(null);

  async function undo(id: number) {
    setProblem(null);
    try {
      await call("POST", `/decisions/${id}/undo`);
    } catch (e) {
      setProblem((e as Error).message);
    }
    reload();
  }

  return (
    <>
      <div className="title">
        <h1>History</h1>
      </div>
      {(error ?? problem) && <Notice>{error ?? problem}</Notice>}
      {data?.length === 0 && <p className="quiet pad">Nothing was merged or split yet.</p>}
      <div className="scroll">
        <table className="events">
          <tbody>
            {data?.map((d) => (
              <tr key={d.id} className={d.undone_by ? "undone" : undefined}>
                <td className="quiet">{d.id}</td>
                <td>
                  <Description d={d} base={base} />
                </td>
                <td className="quiet">{d.actor === "worker" ? "automatic" : "by a person"}</td>
                <td className="quiet">
                  <time dateTime={d.created_at}>{ago(d.created_at)}</time>
                </td>
                <td className="end">
                  {d.kind !== "undo" &&
                    (d.undone_by ? "undone" : <button onClick={() => undo(d.id)}>Undo</button>)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
