export interface Project {
  id: number;
  name: string;
  events: number;
  signatures: number;
  groups: number;
}

export type Status = "open" | "resolved" | "ignored";

export interface GroupRow {
  id: number;
  status: Status;
  regressed_at: string | null;
  events: number;
  signatures: number;
  first_seen: string;
  last_seen: string;
  type: string;
  message: string;
  top_frame: string | null;
}

export interface SharedFrame {
  frame: string;
  new_position: number;
  known_position: number;
  weight: number;
}

export interface Explanation {
  scorer: string;
  threshold: number;
  matched_signature: number;
  shared_frames: SharedFrame[];
}

export interface SignatureRow {
  id: number;
  types: string[];
  frames: string[];
  message: string;
  example: string;
  event_count: number;
  first_seen: string;
  last_seen: string;
  decision_id: number | null;
  decision_kind: "attach" | "merge" | "split" | "undo" | null;
  score: number | null;
  explanation: Explanation | null;
  matched_frames: string[] | null;
}

export interface GroupDetail {
  id: number;
  project_id: number;
  status: Status;
  regressed_at: string | null;
  moved_to: number | null;
  signatures: SignatureRow[];
  recent_events: {
    event_id: string;
    occurred_at: string;
    message: string;
    release: string | null;
    environment: string | null;
  }[];
}

export interface Suggestion {
  id: number;
  score: number;
  explanation: Explanation;
  group_id: number;
  type: string;
  message: string;
  frames: string[];
  event_count: number;
  candidate_group_id: number;
  candidate_type: string;
  candidate_message: string;
  candidate_frames: string[];
  candidate_event_count: number;
}

export interface Decision {
  id: number;
  kind: "attach" | "merge" | "split" | "undo";
  actor: string;
  score: number | null;
  undoes: number | null;
  undone_by: number | null;
  created_at: string;
  moves: { signature_id: number; from_group: number | null; to_group: number }[];
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

const TOKEN = "crash-dedupe-token";

// Session storage, so the token is gone when the tab closes.
export const token = {
  get: () => sessionStorage.getItem(TOKEN),
  set: (value: string) => sessionStorage.setItem(TOKEN, value),
  clear: () => sessionStorage.removeItem(TOKEN),
};

export async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const response = await fetch(`/api/v1${path}`, {
    method,
    headers: {
      Authorization: `Bearer ${token.get() ?? ""}`,
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = (data as { detail?: unknown } | null)?.detail;
    throw new ApiError(
      response.status,
      typeof detail === "string" ? detail : `The server answered ${response.status}.`,
    );
  }
  return data as T;
}
