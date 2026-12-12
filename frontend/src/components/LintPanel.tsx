import { Issue, Scene, Shot } from "../api";

interface Props {
  issues: Issue[];
  scenes: Scene[];
  shots: Record<string, Shot[]>;
  onSelectShot: (id: string) => void;
}

// Film-grammar and continuity advice. Advice, not rules: a planned jump cut is fine.
export default function LintPanel({ issues, scenes, shots, onSelectShot }: Props) {
  const hasShots = Object.values(shots).some((l) => l.length > 0);
  const shotLabel = (i: Issue) => {
    const scene = scenes.find((s) => s.id === i.scene_id);
    const shot = i.shot_id ? shots[i.scene_id]?.find((s) => s.id === i.shot_id) : undefined;
    return scene ? (shot ? `${scene.index + 1}.${shot.index + 1}` : `Sc ${scene.index + 1}`) : "";
  };
  const errors = issues.filter((i) => i.severity === "error").length;
  const warnings = issues.filter((i) => i.severity === "warning").length;

  return (
    <section className="card">
      <h2>Film grammar &amp; continuity</h2>
      {!hasShots ? (
        <p className="muted small">Checks run once scenes have shots.</p>
      ) : issues.length === 0 ? (
        <p className="ok small">No problems found: the line, eyelines, coverage and continuity all hold.</p>
      ) : (
        <>
          <p className="muted small">
            {errors} error{errors === 1 ? "" : "s"}, {warnings} warning{warnings === 1 ? "" : "s"}. Click one to open the shot.
          </p>
          <ul className="issue-list">
            {issues.map((i, n) => (
              <li key={n} className={`sev-${i.severity}`}>
                <button className="issue" onClick={() => i.shot_id && onSelectShot(i.shot_id)} disabled={!i.shot_id}>
                  <span className="issue-where">{shotLabel(i)}</span>
                  <span>{i.message}</span>
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
