import { useEffect, useState } from "react";

import { api, Job, JobRequest, money, RunStep, Scene } from "../api";

interface Props {
  projectId: string;
  scenes: Scene[];
  jobs: Job[];
  version: string;
  onSubmit: (req: JobRequest) => void;
  onError: (msg: string) => void;
}

// Every step that can run without you, in one go. Nothing gets approved on your behalf.
export default function RunPanel({ projectId, scenes, jobs, version, onSubmit, onError }: Props) {
  const [scene, setScene] = useState("");
  const [plan, setPlan] = useState<RunStep[]>([]);
  const [off, setOff] = useState<Set<string>>(new Set());
  const running = jobs.find((j) => j.kind === "pipeline.run" && (j.status === "running" || j.status === "queued"));
  const finished = jobs.filter((j) => j.status === "succeeded").length;

  useEffect(() => {
    let live = true;
    api
      .runPlan(projectId, scene || undefined)
      .then((p) => live && setPlan(p))
      .catch((e) => live && onError(e.message));
    return () => {
      live = false;
    };
  }, [projectId, scene, version, finished, onError]);

  if (scenes.length === 0) return null;
  const steps = plan.filter((s) => s.ready && !off.has(s.id));
  const cost = steps.reduce((t, s) => t + s.estimate_usd, 0);

  function toggle(id: string) {
    const next = new Set(off);
    if (!next.delete(id)) next.add(id);
    setOff(next);
  }

  return (
    <section className="card">
      <h2>Run everything</h2>
      <p className="muted small">Fills in what is missing or out of date, one step after another. You still pick and approve.</p>
      <div className="stack">
        <select value={scene} onChange={(e) => setScene(e.target.value)} aria-label="What to run">
          <option value="">The whole film</option>
          {scenes.map((s) => (
            <option key={s.id} value={s.id}>
              Scene {s.index + 1}: {s.heading}
            </option>
          ))}
        </select>
        <ul className="run-steps small">
          {plan.map((s) => (
            <li key={s.id}>
              <label className="check">
                <input type="checkbox" disabled={!s.ready} checked={s.ready && !off.has(s.id)} onChange={() => toggle(s.id)} />
                {s.title}
                {s.estimate_usd > 0 && <span className="muted">about {money(s.estimate_usd)}</span>}
              </label>
              {s.why_not && <span className="muted">{s.why_not}</span>}
            </li>
          ))}
        </ul>
        <button className="primary" disabled={!steps.length || Boolean(running)} onClick={() => onSubmit({ kind: "pipeline.run", scene_id: scene || undefined, params: { steps: steps.map((s) => s.id) } })}>
          {running ? `Running: ${running.message}` : `Run ${steps.length} step${steps.length === 1 ? "" : "s"}${cost > 0 ? ` (about ${money(cost)})` : ", free"}`}
        </button>
      </div>
    </section>
  );
}
