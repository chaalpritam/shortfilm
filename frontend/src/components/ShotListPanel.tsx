import { useEffect, useState } from "react";

import { api, Issue, label, Scene, Shot } from "../api";
import ShotEditor from "./ShotEditor";

interface Props {
  projectId: string;
  scenes: Scene[];
  shots: Record<string, Shot[]>;
  issues: Issue[];
  selectedShot: string | null;
  onSelectShot: (id: string | null) => void;
  onChanged: () => void;
  onError: (msg: string) => void;
}

const SIZE_SHORT: Record<string, string> = {
  extreme_wide: "EWS", wide: "WS", full: "FS", medium_wide: "MWS", medium: "MS", medium_close: "MCU",
  close: "CU", extreme_close: "ECU", insert: "INS", over_the_shoulder: "OTS", two_shot: "2S",
};

export default function ShotListPanel({ projectId, scenes, shots, issues, selectedShot, onSelectShot, onChanged, onError }: Props) {
  const [openScript, setOpenScript] = useState<string | null>(null);
  const [heading, setHeading] = useState("");

  // Bring the selected shot into view (e.g. when picked from the issue list).
  useEffect(() => {
    if (selectedShot) document.getElementById(`shot-${selectedShot}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [selectedShot]);

  async function run(fn: () => Promise<unknown>) {
    try {
      await fn();
      onChanged();
    } catch (e) {
      onError((e as Error).message);
    }
  }

  function move(scene: Scene, list: Shot[], i: number, delta: number) {
    const ids = list.map((s) => s.id);
    const j = i + delta;
    if (j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    run(() => api.reorderShots(projectId, scene.id, ids));
  }

  return (
    <section className="card">
      <h2>Scenes &amp; shots</h2>
      {scenes.length === 0 && <p className="muted small">No scenes yet. Upload and import a script above, or add a scene by hand.</p>}
      <ol className="scene-list">
        {scenes.map((scene) => {
          const list = shots[scene.id] ?? [];
          const sceneIssues = issues.filter((i) => i.scene_id === scene.id);
          const total = list.reduce((t, s) => t + s.duration_s, 0);
          return (
            <li key={scene.id} className="scene-block">
              <div className="scene-head">
                <div>
                  <strong>
                    {scene.index + 1}. {scene.heading || "Untitled scene"}
                  </strong>
                  {scene.locked && <span className="tag">locked</span>}
                  <IssueBadge issues={sceneIssues} />
                  {scene.synopsis && <div className="muted small">{scene.synopsis}</div>}
                  <div className="muted small">
                    {list.length} shots · {total.toFixed(1)}s{scene.characters?.length ? ` · ${scene.characters.join(", ")}` : ""}
                  </div>
                </div>
                <span className="scene-actions">
                  {scene.elements?.length > 0 && (
                    <button className="small" onClick={() => setOpenScript(openScript === scene.id ? null : scene.id)}>
                      {openScript === scene.id ? "Hide script" : "Script"}
                    </button>
                  )}
                  <button className="small" disabled={scene.locked} onClick={() => run(() => api.createShot(projectId, scene.id, { spec: {} }))}>
                    + Shot
                  </button>
                  <button className="small" onClick={() => run(() => api.updateScene(projectId, scene.id, { locked: !scene.locked }))}>
                    {scene.locked ? "Unlock" : "Lock"}
                  </button>
                </span>
              </div>

              {openScript === scene.id && <ScriptExcerpt scene={scene} />}

              {list.length > 0 && (
                <table className="shot-table">
                  <tbody>
                    {list.map((shot, i) => {
                      const spec = shot.spec;
                      const shotIssues = issues.filter((x) => x.shot_id === shot.id);
                      const selected = selectedShot === shot.id;
                      return [
                        <tr key={shot.id} id={`shot-${shot.id}`} className={selected ? "selected" : ""} onClick={() => onSelectShot(selected ? null : shot.id)}>
                          <td className="num">
                            {scene.index + 1}.{shot.index + 1}
                          </td>
                          <td className="size" title={label(spec.size ?? "")}>
                            {SIZE_SHORT[spec.size ?? ""] ?? "—"}
                          </td>
                          <td className="muted small">{spec.lens_mm ? `${spec.lens_mm}mm` : ""}</td>
                          <td className="muted small">{spec.camera_move && spec.camera_move !== "static" ? label(spec.camera_move) : ""}</td>
                          <td className="desc">
                            {spec.description || <span className="muted">No description</span>}
                            {spec.dialogue?.length ? (
                              <div className="muted small">
                                {spec.dialogue.map((d) => `${d.character}: “${d.line}”`).join(" ")}
                              </div>
                            ) : null}
                          </td>
                          <td className="small">{shot.duration_s.toFixed(1)}s</td>
                          <td>
                            <IssueBadge issues={shotIssues} />
                          </td>
                        </tr>,
                        selected && (
                          <tr key={`${shot.id}-edit`} className="editor-row">
                            <td colSpan={7}>
                              <ShotEditor
                                projectId={projectId}
                                scene={scene}
                                shot={shot}
                                issues={shotIssues}
                                onSaved={onChanged}
                                onError={onError}
                                onMoveUp={i > 0 ? () => move(scene, list, i, -1) : undefined}
                                onMoveDown={i < list.length - 1 ? () => move(scene, list, i, 1) : undefined}
                                onDuplicate={() => run(() => api.duplicateShot(projectId, shot.id))}
                                onDelete={() => {
                                  onSelectShot(null);
                                  run(() => api.deleteShot(projectId, shot.id));
                                }}
                              />
                            </td>
                          </tr>
                        ),
                      ];
                    })}
                  </tbody>
                </table>
              )}
            </li>
          );
        })}
      </ol>
      <form
        className="inline-form"
        onSubmit={(e) => {
          e.preventDefault();
          run(() => api.createScene(projectId, { heading: heading.trim() || `Scene ${scenes.length + 1}` }));
          setHeading("");
        }}
      >
        <input value={heading} onChange={(e) => setHeading(e.target.value)} placeholder="INT. KITCHEN - NIGHT" aria-label="New scene heading" />
        <button type="submit">Add scene</button>
      </form>
    </section>
  );
}

function IssueBadge({ issues }: { issues: Issue[] }) {
  const errors = issues.filter((i) => i.severity === "error").length;
  const warnings = issues.filter((i) => i.severity === "warning").length;
  if (!errors && !warnings) return null;
  return (
    <span className="issue-badges" title={issues.map((i) => i.message).join("\n")}>
      {errors > 0 && <span className="tag bad">{errors} error{errors > 1 ? "s" : ""}</span>}
      {warnings > 0 && <span className="tag stale">{warnings} warning{warnings > 1 ? "s" : ""}</span>}
    </span>
  );
}

function ScriptExcerpt({ scene }: { scene: Scene }) {
  return (
    <div className="script-excerpt">
      {scene.elements.map((el, i) =>
        el.type === "dialogue" ? (
          <div key={i} className="dlg">
            <div className="cue">
              {el.character}
              {el.extension ? ` (${el.extension})` : ""}
            </div>
            {el.parenthetical && <div className="paren">{el.parenthetical}</div>}
            <div className="line">{el.text}</div>
          </div>
        ) : (
          <p key={i} className={el.type}>
            {el.text}
          </p>
        ),
      )}
    </div>
  );
}
