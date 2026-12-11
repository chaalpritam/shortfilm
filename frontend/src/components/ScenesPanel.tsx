import { FormEvent, useState } from "react";

import { api, Scene, Shot } from "../api";

interface Props {
  projectId: string;
  scenes: Scene[];
  shots: Record<string, Shot[]>;
  selectedShot: string | null;
  onSelectShot: (id: string | null) => void;
  onChanged: () => void;
  onError: (msg: string) => void;
}

// Phase 0: add scenes and shots by hand. Phase 1 fills these from the script.
export default function ScenesPanel({ projectId, scenes, shots, selectedShot, onSelectShot, onChanged, onError }: Props) {
  const [heading, setHeading] = useState("");

  async function run(fn: () => Promise<unknown>) {
    try {
      await fn();
      onChanged();
    } catch (e) {
      onError((e as Error).message);
    }
  }

  function addScene(e: FormEvent) {
    e.preventDefault();
    run(() => api.createScene(projectId, { heading: heading.trim() || `Scene ${scenes.length + 1}` }));
    setHeading("");
  }

  return (
    <section className="card">
      <h2>Scenes &amp; shots</h2>
      {scenes.length === 0 && <p className="muted small">No scenes yet. Phase 1 will create them from your script; for now, add them by hand.</p>}
      <ol className="scenes">
        {scenes.map((scene) => (
          <li key={scene.id}>
            <div className="scene-head">
              <span>
                <span className="muted">{scene.index + 1}.</span> {scene.heading || "Untitled scene"}
              </span>
              <span className="scene-actions">
                <button
                  className="small"
                  disabled={scene.locked}
                  onClick={() => run(() => api.createShot(projectId, scene.id, { spec: {} }))}
                >
                  + Shot
                </button>
                <button className="small" onClick={() => run(() => api.updateScene(projectId, scene.id, { locked: !scene.locked }))}>
                  {scene.locked ? "Unlock" : "Lock"}
                </button>
              </span>
            </div>
            <div className="shots">
              {(shots[scene.id] ?? []).map((shot) => (
                <button
                  key={shot.id}
                  className={`shot ${selectedShot === shot.id ? "selected" : ""}`}
                  onClick={() => onSelectShot(selectedShot === shot.id ? null : shot.id)}
                  aria-pressed={selectedShot === shot.id}
                >
                  {scene.index + 1}.{shot.index + 1}
                  <span className="muted small"> {shot.duration_s}s</span>
                </button>
              ))}
            </div>
          </li>
        ))}
      </ol>
      <form className="inline-form" onSubmit={addScene}>
        <input value={heading} onChange={(e) => setHeading(e.target.value)} placeholder="INT. KITCHEN - NIGHT" />
        <button type="submit">Add scene</button>
      </form>
    </section>
  );
}
