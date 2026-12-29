import { useState } from "react";
import { call, type Project, type Suggestion } from "./api";
import { Notice, useLoad } from "./App";
import { Comparison } from "./Comparison";
import { splitName } from "./frames";

export function SuggestionsPage({ project, base }: { project: Project; base: string }) {
  const { data, error, reload } = useLoad<Suggestion[]>(`/projects/${project.id}/suggestions`);
  const [problem, setProblem] = useState<string | null>(null);

  async function answer(id: number, word: "accept" | "reject") {
    setProblem(null);
    try {
      await call("POST", `/suggestions/${id}/${word}`);
    } catch (e) {
      setProblem((e as Error).message);
    }
    reload();
  }

  return (
    <>
      <div className="title">
        <div>
          <h1>Suggested merges</h1>
          <p className="quiet">
            These look alike, but not enough to merge without asking. Saying they are different is
            remembered.
          </p>
        </div>
      </div>
      {(error ?? problem) && <Notice>{error ?? problem}</Notice>}
      {data?.length === 0 && <p className="quiet pad">Nothing to review.</p>}
      {data?.map((s) => (
        <article key={s.id}>
          <div className="title">
            <div>
              <h2>{splitName(s.type)[1]}</h2>
              <p className="quiet">
                Score {s.score.toFixed(2)}, merges on its own from{" "}
                {s.explanation.threshold.toFixed(2)}.{" "}
                <a href={`${base}/groups/${s.group_id}`}>Bug {s.group_id}</a> and{" "}
                <a href={`${base}/groups/${s.candidate_group_id}`}>bug {s.candidate_group_id}</a>
              </p>
            </div>
            <div className="actions">
              <button onClick={() => answer(s.id, "reject")}>Different bugs</button>
              <button className="primary" onClick={() => answer(s.id, "accept")}>
                Same bug
              </button>
            </div>
          </div>
          <Comparison
            left={s.frames}
            right={s.candidate_frames}
            shared={s.explanation.shared_frames}
            leftTitle={`Bug ${s.group_id}: ${s.message || splitName(s.type)[1]}`}
            rightTitle={`Bug ${s.candidate_group_id}: ${s.candidate_message || splitName(s.candidate_type)[1]}`}
          />
        </article>
      ))}
    </>
  );
}
