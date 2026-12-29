import type { SharedFrame } from "./api";

export interface Row {
  left: string | null;
  right: string | null;
  /** Share of the score, for frames that both traces have. */
  weight: number | null;
}

/** Lay two traces side by side with their shared frames on the same row. */
export function sideBySide(left: string[], right: string[], shared: SharedFrame[]): Row[] {
  const rows: Row[] = [];
  let i = 0;
  let j = 0;
  const fill = (toLeft: number, toRight: number) => {
    while (i < toLeft || j < toRight) {
      rows.push({
        left: i < toLeft ? (left[i++] ?? null) : null,
        right: j < toRight ? (right[j++] ?? null) : null,
        weight: null,
      });
    }
  };
  for (const match of [...shared].sort((a, b) => a.new_position - b.new_position)) {
    fill(match.new_position, match.known_position);
    rows.push({ left: left[i++] ?? null, right: right[j++] ?? null, weight: match.weight });
  }
  fill(left.length, right.length);
  return rows;
}

/** "a.b.C.m" becomes ["a.b.", "C.m"], so that the part people look for can stand out. */
export function splitName(frame: string): [string, string] {
  const colon = frame.lastIndexOf(":");
  if (colon >= 0) return [frame.slice(0, colon + 1), frame.slice(colon + 1)];
  const parts = frame.split(".");
  if (parts.length < 3) return ["", frame];
  return [parts.slice(0, -2).join(".") + ".", parts.slice(-2).join(".")];
}

export function ago(iso: string, now = Date.now()): string {
  const seconds = Math.max(0, (now - Date.parse(iso)) / 1000);
  const units: [number, string][] = [
    [86400, "d"],
    [3600, "h"],
    [60, "min"],
  ];
  for (const [size, name] of units) {
    if (seconds >= size) return `${Math.floor(seconds / size)} ${name} ago`;
  }
  return "just now";
}
