import type { SharedFrame } from "./api";
import { sideBySide, splitName } from "./frames";

function Frame({ name }: { name: string | null }) {
  if (name === null) return null;
  const [path, rest] = splitName(name);
  return (
    <>
      <i>{path}</i>
      {rest}
    </>
  );
}

/** Two traces side by side. Rows both have are marked, with their share of the score. */
export function Comparison(props: {
  left: string[];
  right: string[];
  shared: SharedFrame[];
  leftTitle: string;
  rightTitle: string;
}) {
  const rows = sideBySide(props.left, props.right, props.shared);
  return (
    <div className="scroll">
      <table className="comparison">
        <thead>
          <tr>
            <th scope="col">{props.leftTitle}</th>
            <th scope="col" className="share">
              Share
            </th>
            <th scope="col">{props.rightTitle}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i} className={row.weight === null ? undefined : "shared"}>
              <td>
                <Frame name={row.left} />
              </td>
              <td className="share">
                {row.weight !== null && `${Math.max(1, Math.round(row.weight * 100))}%`}
              </td>
              <td>
                <Frame name={row.right} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
