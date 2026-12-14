import { useCallback, useEffect, useState } from "react";

import { ApiError, api, Asset, BibleEntry, BlenderStatus, CostSummary, Issue, Job, JobRequest, money, Project, ProviderInfo, QAView, Scene, SettingsView, Shot } from "../api";
import AssetsPanel from "../components/AssetsPanel";
import BiblePanel from "../components/BiblePanel";
import BlockoutPanel from "../components/BlockoutPanel";
import EditPanel from "../components/EditPanel";
import LookDevPanel from "../components/LookDevPanel";
import JobsPanel from "../components/JobsPanel";
import LintPanel from "../components/LintPanel";
import PipelineStrip from "../components/PipelineStrip";
import QAPanel from "../components/QAPanel";
import RunPanel from "../components/RunPanel";
import ScriptPanel from "../components/ScriptPanel";
import ShotListPanel from "../components/ShotListPanel";

export default function ProjectPage({ projectId }: { projectId: string }) {
  const [project, setProject] = useState<Project | null>(null);
  const [scenes, setScenes] = useState<Scene[]>([]);
  const [shots, setShots] = useState<Record<string, Shot[]>>({});
  const [assets, setAssets] = useState<Asset[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [costs, setCosts] = useState<CostSummary | null>(null);
  const [selectedShot, setSelectedShot] = useState<string | null>(null);
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [issues, setIssues] = useState<Issue[]>([]);
  const [bible, setBible] = useState<BibleEntry[]>([]);
  const [settings, setSettings] = useState<SettingsView | null>(null);
  const [blender, setBlender] = useState<BlenderStatus | null>(null);
  const [reviews, setReviews] = useState<Record<string, QAView>>({});
  const [pickedCritic, setCritic] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [overBudget, setOverBudget] = useState<{ req: JobRequest; message: string } | null>(null);

  const loadScenes = useCallback(async () => {
    const list = await api.scenes(projectId);
    setScenes(list);
    const entries = await Promise.all(list.map(async (s) => [s.id, await api.shots(projectId, s.id)] as const));
    setShots(Object.fromEntries(entries));
  }, [projectId]);
  const loadReviews = useCallback(() => api.reviews(projectId).then((list) => setReviews(Object.fromEntries(list.map((v) => [v.report.asset_id, v])))), [projectId]);
  // Any asset change can put a review out of date, so the two load together.
  const loadAssets = useCallback(() => Promise.all([api.assets(projectId).then(setAssets), loadReviews()]), [projectId, loadReviews]);
  const loadLint = useCallback(() => api.lint(projectId).then(setIssues), [projectId]);
  const loadBible = useCallback(() => api.bible(projectId).then(setBible), [projectId]);
  const refreshShots = useCallback(() => {
    loadScenes();
    loadLint();
    loadAssets(); // shot edits can make assets stale
  }, [loadScenes, loadLint, loadAssets]);
  const reportError = useCallback((msg: string) => setError(msg), []);
  const loadCosts = useCallback(() => api.costs(projectId).then(setCosts), [projectId]);

  useEffect(() => {
    api.project(projectId).then(setProject).catch((e) => setError(e.message));
    api.settings().then((s) => setProviders(s.providers)).catch(() => setProviders([]));
    loadScenes();
    loadAssets();
    loadCosts();
    loadLint();
    loadBible();
    api.settings().then(setSettings);
    api.blenderStatus().then(setBlender).catch(() => setBlender({ found: false, path: null, version: null, problem: "Could not check for Blender" }));
    api.jobs(projectId).then(setJobs);
  }, [projectId, loadScenes, loadAssets, loadCosts, loadLint, loadBible]);

  // Live updates from the backend.
  useEffect(() => {
    let source: EventSource;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let delay = 1000;
    let opened = false;
    let lastSeen = Date.now();
    const connect = () => {
      lastSeen = Date.now();
      source = new EventSource(api.eventsUrl(projectId));
      source.addEventListener("ping", () => (lastSeen = Date.now()));
      // After a dropped connection, catch up on whatever happened while we were away.
      source.addEventListener("open", () => {
        lastSeen = Date.now();
        delay = 1000;
        if (opened) {
          loadScenes();
          loadAssets();
          loadCosts();
          loadLint();
          loadBible();
          api.jobs(projectId).then(setJobs).catch(() => {});
        }
        opened = true;
      });
      // The browser retries by itself, except after an error response (e.g. the backend
      // restarting behind the dev proxy): then it gives up, so reconnect with backoff.
      source.addEventListener("error", () => {
        if (source.readyState !== EventSource.CLOSED) return;
        retry = setTimeout(connect, delay);
        delay = Math.min(delay * 2, 15000);
      });
      listen(source);
    };
    const listen = (source: EventSource) => {
      source.addEventListener("job", (e) => {
        lastSeen = Date.now();
        const job: Job = JSON.parse((e as MessageEvent).data).job;
        setJobs((prev) => [job, ...prev.filter((j) => j.id !== job.id)].sort((a, b) => b.created_at.localeCompare(a.created_at)));
        if (job.status !== "queued" && job.status !== "running") {
          loadCosts();
          if (job.kind === "script.breakdown") {
            loadScenes();
            loadLint();
            loadBible();
          }
          if (job.kind === "qa.review" || job.kind === "keyframes.refine") loadReviews();
          if (job.kind === "dialogue.generate" || job.kind === "pipeline.run") {
            loadScenes(); // shots are retimed to the reading
            loadLint();
          }
        }
      });
      source.addEventListener("asset", () => {
        lastSeen = Date.now();
        loadAssets();
        loadCosts();
      });
    };
    connect();
    // The server pings every 15s. Silence means a dead stream the browser hasn't noticed
    // (a proxy can keep it open after the backend restarts), so start a fresh one.
    const watchdog = setInterval(() => {
      if (Date.now() - lastSeen > 40000 && source.readyState !== EventSource.CLOSED) {
        source.close();
        clearTimeout(retry);
        connect();
      }
    }, 10000);
    return () => {
      clearInterval(watchdog);
      clearTimeout(retry);
      source.close();
    };
  }, [projectId, loadAssets, loadReviews, loadCosts, loadScenes, loadLint, loadBible]);

  async function submit(req: JobRequest) {
    setError(null);
    setOverBudget(null);
    try {
      await api.submitJob(projectId, req);
      loadCosts();
    } catch (e) {
      if (e instanceof ApiError && e.status === 402) setOverBudget({ req, message: e.message });
      else setError((e as Error).message);
    }
  }

  async function update(patch: Partial<Project>) {
    try {
      setProject(await api.updateProject(projectId, patch));
      loadCosts();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  if (!project) return <div className="page">{error ? <p className="error">{error}</p> : <p className="muted">Loading…</p>}</div>;

  const critic = pickedCritic ?? project.provider_overrides.qa ?? settings?.stage_defaults.qa ?? "measured";
  const shotsVersion = scenes.flatMap((sc) => (shots[sc.id] ?? []).map((s) => `${s.id}:${s.index}:${s.duration_s}`)).join();
  const budgetPct = costs?.budget_usd ? Math.min(100, ((costs.spent_usd + costs.reserved_usd) / costs.budget_usd) * 100) : 0;

  return (
    <div className="page wide">
      <div className="page-head">
        <div>
          <h1>{project.name}</h1>
          <p className="muted">
            {project.aspect_ratio} · {project.fps} fps
          </p>
        </div>
        <div className="head-controls">
          <div className="segmented" role="group" aria-label="Quality mode">
            {(["draft", "final"] as const).map((m) => (
              <button key={m} className={project.quality_mode === m ? "on" : ""} onClick={() => update({ quality_mode: m })}>
                {m === "draft" ? "Draft" : "Final"}
              </button>
            ))}
          </div>
          <div className="budget" title="Spent + reserved for running jobs">
            <div className="budget-text">
              <span>{money(costs?.spent_usd)} spent</span>
              {costs?.reserved_usd ? <span className="muted"> + {money(costs.reserved_usd)} reserved</span> : null}
              <span className="muted"> / {costs?.budget_usd != null ? money(costs.budget_usd) : "no limit"}</span>
            </div>
            {costs?.budget_usd != null && (
              <div className="meter">
                <div style={{ width: `${budgetPct}%` }} className={budgetPct > 90 ? "hot" : ""} />
              </div>
            )}
            <BudgetEditor value={project.budget_usd} onSave={(v) => update({ budget_usd: v })} />
          </div>
        </div>
      </div>

      <PipelineStrip assets={assets} />

      {error && <p className="error">{error}</p>}
      {overBudget && (
        <div className="warning">
          <span>{overBudget.message}</span>
          <button onClick={() => submit({ ...overBudget.req, allow_over_budget: true })}>Run anyway</button>
          <button onClick={() => setOverBudget(null)}>Cancel</button>
        </div>
      )}

      <div className="columns">
        <div className="col-main">
          <ScriptPanel
            projectId={projectId}
            scenes={scenes}
            providers={settings?.providers ?? []}
            defaultProvider={project.provider_overrides.breakdown ?? settings?.stage_defaults.breakdown}
            onImported={() => {
              refreshShots();
              loadBible();
            }}
            onSubmit={submit}
            onError={reportError}
          />
          <ShotListPanel
            projectId={projectId}
            scenes={scenes}
            shots={shots}
            issues={issues}
            selectedShot={selectedShot}
            onSelectShot={setSelectedShot}
            onChanged={refreshShots}
            onError={setError}
            assets={assets}
            blender={{ ready: Boolean(blender?.found && !blender.problem), problem: blender?.problem ?? null }}
            onSubmit={submit}
            providers={providers}
            onAssetsChanged={loadAssets}
            reviews={reviews}
            critic={critic}
            onCritic={setCritic}
            onReviewed={loadReviews}
          />
          <EditPanel
            projectId={projectId}
            scenes={scenes}
            assets={assets}
            providers={providers}
            version={shotsVersion}
            onSubmit={submit}
            onAssetsChanged={loadAssets}
            onSelectShot={setSelectedShot}
            onError={reportError}
          />
          <LookDevPanel
            key={project.id}
            project={project}
            bible={bible}
            assets={assets}
            providers={providers}
            onSaveLook={(look) => update({ look })}
            onSubmit={submit}
            onChanged={loadAssets}
            onError={setError}
          />
          <AssetsPanel
            projectId={projectId}
            scenes={scenes}
            assets={assets}
            selectedShot={selectedShot}
            onChanged={loadAssets}
            onError={setError}
          />
        </div>
        <aside className="col-side">
          <RunPanel projectId={projectId} scenes={scenes} jobs={jobs} version={shotsVersion + JSON.stringify(project.provider_overrides)} onSubmit={submit} onError={reportError} />
          <LintPanel issues={issues} scenes={scenes} shots={shots} onSelectShot={setSelectedShot} />
          <BlockoutPanel projectId={projectId} status={blender} shots={shots} assets={assets} onSubmit={submit} onChanged={loadAssets} onError={setError} />
          <QAPanel
            projectId={projectId}
            scenes={scenes}
            shots={shots}
            assets={assets}
            reviews={reviews}
            providers={providers}
            critic={critic}
            onCritic={setCritic}
            onSubmit={submit}
            onSelectShot={setSelectedShot}
          />
          <BiblePanel projectId={projectId} entries={bible} onChanged={loadBible} onError={setError} />
          <section className="card">
            <h2>Test the pipeline</h2>
            <p className="muted small">
              Uses the offline mock providers: free, no API keys.
              {selectedShot ? " Output goes to the selected shot." : " Select a shot to attach output to it."}
            </p>
            <div className="stack">
              <button onClick={() => submit({ kind: "demo.countdown", params: { steps: 8, delay_s: 0.4, simulated_cost_usd: 0.05 } })}>
                Run demo job ($0.05 simulated)
              </button>
              <button
                onClick={() =>
                  submit({
                    kind: "image.generate",
                    shot_id: selectedShot ?? undefined,
                    params: { prompt: "test keyframe", count: 3, slot: "first", kind: selectedShot ? "keyframe" : "look_frame" },
                  })
                }
              >
                Generate 3 test {selectedShot ? "keyframes" : "look frames"}
              </button>
              <button
                disabled={!selectedShot}
                onClick={() => {
                  const first = assets.find((a) => a.shot_id === selectedShot && a.kind === "keyframe" && a.is_active);
                  submit({
                    kind: "video.generate",
                    shot_id: selectedShot!,
                    params: { prompt: "test take", first_frame_asset_id: first?.id, mode: first ? "image_to_video" : "text_to_video" },
                  });
                }}
              >
                Generate test video take
              </button>
            </div>
          </section>
          <JobsPanel projectId={projectId} jobs={jobs} onError={setError} />
        </aside>
      </div>
    </div>
  );
}

function BudgetEditor({ value, onSave }: { value: number | null; onSave: (v: number | null) => void }) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(value?.toString() ?? "");
  if (!editing)
    return (
      <button className="link-button" onClick={() => setEditing(true)}>
        Edit budget
      </button>
    );
  return (
    <form
      className="inline-form"
      onSubmit={(e) => {
        e.preventDefault();
        onSave(draft === "" ? null : Number(draft));
        setEditing(false);
      }}
    >
      <input type="number" min="0" step="1" value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="No limit" autoFocus />
      <button type="submit">Save</button>
    </form>
  );
}
