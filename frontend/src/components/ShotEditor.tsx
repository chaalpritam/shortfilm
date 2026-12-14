import { useState } from "react";

import { ANGLES, api, Continuity, DIRECTIONS, Issue, label, MOVES, Scene, ScreenDirection, Shot, SHOT_SIZES, ShotSpec } from "../api";

interface Props {
  projectId: string;
  scene: Scene;
  shot: Shot;
  issues: Issue[];
  onSaved: () => void;
  onError: (msg: string) => void;
  onMoveUp?: () => void;
  onMoveDown?: () => void;
  onDuplicate: () => void;
  onMergeNext?: () => void;
  onDelete: () => void;
}

const EMPTY_CONTINUITY: Continuity = { time_of_day: "", weather: "", wardrobe: [], props_in_hand: [], physical_state: [], notes: "" };

function withDefaults(spec: Partial<ShotSpec>, duration: number): ShotSpec {
  return {
    description: "",
    size: "medium",
    angle: "eye_level",
    lens_mm: 35,
    camera_move: "static",
    camera_side: "A",
    subjects: [],
    dialogue: [],
    blocking: [],
    eyelines: [],
    movement_direction: "none",
    mood: "",
    lighting: "",
    ...spec,
    duration_s: duration,
    continuity: { ...EMPTY_CONTINUITY, ...(spec.continuity ?? {}) },
  };
}

// Edits one shot's spec. Changing it marks anything generated from the old spec as stale.
export default function ShotEditor({ projectId, scene, shot, issues, onSaved, onError, onMoveUp, onMoveDown, onDuplicate, onMergeNext, onDelete }: Props) {
  const [spec, setSpec] = useState<ShotSpec>(() => withDefaults(shot.spec, shot.duration_s));
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);
  const locked = scene.locked;

  const set = <K extends keyof ShotSpec>(key: K, value: ShotSpec[K]) => {
    setSpec((s) => ({ ...s, [key]: value }));
    setDirty(true);
  };
  const setCont = <K extends keyof Continuity>(key: K, value: Continuity[K]) => set("continuity", { ...spec.continuity, [key]: value });

  const people = Array.from(new Set([...(scene.characters ?? []), ...spec.subjects]));

  async function save() {
    setSaving(true);
    try {
      await api.updateShot(projectId, shot.id, { spec, duration_s: spec.duration_s });
      setDirty(false);
      onSaved();
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const wardrobeOf = (c: string) => spec.continuity.wardrobe.find((w) => w.character === c)?.wardrobe ?? "";
  const setWardrobe = (c: string, value: string) =>
    setCont("wardrobe", [...spec.continuity.wardrobe.filter((w) => w.character !== c), ...(value ? [{ character: c, wardrobe: value }] : [])]);
  const lookOf = (c: string) => spec.eyelines.find((e) => e.character === c)?.looks ?? "none";
  const setLook = (c: string, looks: ScreenDirection) =>
    set("eyelines", [...spec.eyelines.filter((e) => e.character !== c), ...(looks !== "none" ? [{ character: c, looks }] : [])]);

  return (
    <div className="shot-editor" onClick={(e) => e.stopPropagation()}>
      {issues.length > 0 && (
        <ul className="issue-list compact">
          {issues.map((i, n) => (
            <li key={n} className={`sev-${i.severity}`}>
              {i.message}
            </li>
          ))}
        </ul>
      )}
      <fieldset disabled={locked}>
        <label className="full">
          What we see
          <textarea rows={2} value={spec.description} onChange={(e) => set("description", e.target.value)} />
        </label>
        <div className="grid4">
          <label>
            Size
            <select value={spec.size} onChange={(e) => set("size", e.target.value)}>
              {SHOT_SIZES.map((s) => (
                <option key={s} value={s}>
                  {label(s)}
                </option>
              ))}
            </select>
          </label>
          <label>
            Angle
            <select value={spec.angle} onChange={(e) => set("angle", e.target.value)}>
              {ANGLES.map((s) => (
                <option key={s} value={s}>
                  {label(s)}
                </option>
              ))}
            </select>
          </label>
          <label>
            Lens (mm)
            <input type="number" min={8} max={600} value={spec.lens_mm} onChange={(e) => set("lens_mm", Number(e.target.value))} />
          </label>
          <label>
            Camera move
            <select value={spec.camera_move} onChange={(e) => set("camera_move", e.target.value)}>
              {MOVES.map((s) => (
                <option key={s} value={s}>
                  {label(s)}
                </option>
              ))}
            </select>
          </label>
          <label title="Side of the line of action. Cross only after a neutral shot.">
            Side of the line
            <select value={spec.camera_side} onChange={(e) => set("camera_side", e.target.value as ShotSpec["camera_side"])}>
              <option value="A">A</option>
              <option value="B">B</option>
              <option value="neutral">neutral (on the line)</option>
            </select>
          </label>
          <label>
            Movement direction
            <select value={spec.movement_direction} onChange={(e) => set("movement_direction", e.target.value as ScreenDirection)}>
              {DIRECTIONS.map((s) => (
                <option key={s} value={s}>
                  {label(s)}
                </option>
              ))}
            </select>
          </label>
          <label>
            Duration (s)
            <input type="number" min={0.5} max={60} step={0.1} value={spec.duration_s} onChange={(e) => set("duration_s", Number(e.target.value))} />
          </label>
          <label>
            Subjects
            <input
              value={spec.subjects.join(", ")}
              onChange={(e) =>
                set(
                  "subjects",
                  e.target.value.split(",").map((x) => x.trim().toUpperCase()).filter(Boolean),
                )
              }
              placeholder="MAYA, OWEN"
            />
          </label>
        </div>
        <div className="grid2">
          <label>
            Mood
            <input value={spec.mood} onChange={(e) => set("mood", e.target.value)} />
          </label>
          <label>
            Lighting
            <input value={spec.lighting} onChange={(e) => set("lighting", e.target.value)} />
          </label>
        </div>

        {spec.dialogue.length > 0 && (
          <div className="sub">
            <h4>Dialogue</h4>
            {spec.dialogue.map((d, i) => (
              <div key={i} className="small">
                <strong>{d.character}</strong> “{d.line}”
              </div>
            ))}
          </div>
        )}

        {spec.blocking.length > 0 && (
          <div className="sub">
            <h4>Blocking</h4>
            {spec.blocking.map((b, i) => (
              <div key={i} className="small">
                <strong>{b.character}</strong> {b.action}
                {b.position && <span className="muted"> · {b.position}</span>}
              </div>
            ))}
          </div>
        )}

        <div className="sub">
          <h4>Eyelines &amp; continuity</h4>
          <table className="table compact">
            <thead>
              <tr>
                <th>Character</th>
                <th>Looks</th>
                <th>Wardrobe</th>
              </tr>
            </thead>
            <tbody>
              {people.map((c) => (
                <tr key={c}>
                  <td>{c}</td>
                  <td>
                    <select value={lookOf(c)} onChange={(e) => setLook(c, e.target.value as ScreenDirection)} aria-label={`${c} eyeline`}>
                      {DIRECTIONS.map((d) => (
                        <option key={d} value={d}>
                          {label(d)}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td>
                    <input value={wardrobeOf(c)} onChange={(e) => setWardrobe(c, e.target.value)} aria-label={`${c} wardrobe`} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="grid2">
            <label>
              Time of day
              <input value={spec.continuity.time_of_day} onChange={(e) => setCont("time_of_day", e.target.value)} />
            </label>
            <label>
              Weather
              <input value={spec.continuity.weather} onChange={(e) => setCont("weather", e.target.value)} />
            </label>
            <label>
              Props in hand
              <input
                value={spec.continuity.props_in_hand.map((p) => `${p.character}: ${p.prop}`).join("; ")}
                onChange={(e) =>
                  setCont(
                    "props_in_hand",
                    e.target.value
                      .split(";")
                      .map((x) => x.split(":"))
                      .filter((x) => x.length === 2 && x[0].trim() && x[1].trim())
                      .map(([c, p]) => ({ character: c.trim().toUpperCase(), prop: p.trim() })),
                  )
                }
                placeholder="MAYA: folded napkin"
              />
            </label>
            <label>
              Physical state
              <input
                value={spec.continuity.physical_state.map((p) => `${p.character}: ${p.state}`).join("; ")}
                onChange={(e) =>
                  setCont(
                    "physical_state",
                    e.target.value
                      .split(";")
                      .map((x) => x.split(":"))
                      .filter((x) => x.length === 2 && x[0].trim() && x[1].trim())
                      .map(([c, s]) => ({ character: c.trim().toUpperCase(), state: s.trim() })),
                  )
                }
                placeholder="MAYA: hair wet from rain"
              />
            </label>
          </div>
          <label className="full">
            Continuity notes
            <input value={spec.continuity.notes} onChange={(e) => setCont("notes", e.target.value)} />
          </label>
        </div>
      </fieldset>

      <div className="editor-actions">
        <button className="primary" disabled={!dirty || saving || locked} onClick={save}>
          {saving ? "Saving…" : dirty ? "Save shot" : "Saved"}
        </button>
        <span className="spacer" />
        <button className="small" disabled={locked || !onMoveUp} onClick={onMoveUp}>
          Move up
        </button>
        <button className="small" disabled={locked || !onMoveDown} onClick={onMoveDown}>
          Move down
        </button>
        <button className="small" disabled={locked} onClick={onDuplicate} title="Insert a copy after this shot, e.g. to split it">
          Duplicate
        </button>
        {onMergeNext && (
          <button className="small" disabled={locked || dirty} onClick={onMergeNext} title={dirty ? "Save your changes first" : "Join the next shot onto this one: its action, lines and time are added here"}>
            Merge with next
          </button>
        )}
        <button className="small subtle" disabled={locked} onClick={onDelete}>
          Delete
        </button>
      </div>
    </div>
  );
}
