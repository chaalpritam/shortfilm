import { useEffect, useRef, useState } from "react";

import { api, JobRequest, money, ProviderInfo, Scene, ScriptView } from "../api";

interface Props {
  projectId: string;
  scenes: Scene[];
  providers: ProviderInfo[];
  defaultProvider: string | undefined;
  onImported: () => void;
  onSubmit: (req: JobRequest) => Promise<void>;
  onError: (msg: string) => void;
}

// Phase 1: upload the bound script, import its scenes, run the breakdown.
export default function ScriptPanel({ projectId, scenes, providers, defaultProvider, onImported, onSubmit, onError }: Props) {
  const [script, setScript] = useState<ScriptView | null | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const breakdownProviders = providers.filter((p) => p.stages.includes("breakdown") && p.implemented && !p.upload_only);
  const [provider, setProvider] = useState<string>("");
  const [style, setStyle] = useState("");
  const [replace, setReplace] = useState(false);
  const [estimate, setEstimate] = useState<{ usd: number; over: string | null } | null>(null);

  useEffect(() => {
    api.script(projectId).then(setScript).catch((e) => onError(e.message));
  }, [projectId, onError]);

  useEffect(() => {
    // Without a configured default, start on the free offline provider (same as the backend).
    const free = breakdownProviders.find((p) => p.id === "rules-breakdown");
    if (!provider && breakdownProviders.length) setProvider(defaultProvider ?? free?.id ?? breakdownProviders[0].id);
  }, [provider, breakdownProviders, defaultProvider]);

  const request: JobRequest = { kind: "script.breakdown", params: { provider, style_notes: style, replace_shots: replace } };

  // Price the breakdown whenever its inputs change.
  useEffect(() => {
    if (!provider || !scenes.length) return setEstimate(null);
    let live = true;
    api
      .estimateJob(projectId, request)
      .then((r) => live && setEstimate({ usd: r.estimate_usd, over: r.over_budget?.message ?? null }))
      .catch(() => live && setEstimate(null));
    return () => {
      live = false;
    };
  }, [projectId, provider, replace, scenes.length]);

  async function upload() {
    const file = fileRef.current?.files?.[0];
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    setBusy(true);
    try {
      setScript(await api.uploadScript(projectId, form));
      if (fileRef.current) fileRef.current.value = "";
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function importScenes(replaceScenes: boolean) {
    setBusy(true);
    try {
      await api.importScript(projectId, replaceScenes);
      onImported();
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const s = script?.summary;
  const importedFrom = scenes[0] && script ? scenes.every((sc) => sc.script_asset_id === script.asset.id) : false;

  return (
    <section className="card">
      <h2>Script</h2>
      {script === undefined ? (
        <p className="muted small">Loading…</p>
      ) : script === null ? (
        <p className="muted small">Upload your locked script: Fountain (.fountain), Final Draft (.fdx) or PDF.</p>
      ) : (
        <div className="script-summary">
          <div>
            <strong>{s!.title || "Untitled"}</strong>
            {s!.authors.length > 0 && <span className="muted"> by {s!.authors.join(", ")}</span>}
            <div className="muted small">
              v{script.asset.version} · {s!.format.toUpperCase()} · {s!.scene_count} scenes · {s!.characters.length} characters
            </div>
            {s!.characters.length > 0 && <div className="small chips">{s!.characters.map((c) => <span key={c} className="chip">{c}</span>)}</div>}
          </div>
          <div className="stack-row">
            {scenes.length === 0 ? (
              <button className="primary" disabled={busy} onClick={() => importScenes(false)}>
                Import {s!.scene_count} scenes
              </button>
            ) : !importedFrom ? (
              <button disabled={busy} onClick={() => importScenes(true)} title="Replaces scenes that are unlocked and have no generated assets">
                Re-import from v{script.asset.version}
              </button>
            ) : null}
          </div>
        </div>
      )}

      <div className="inline-form">
        <input type="file" ref={fileRef} accept=".fountain,.spmd,.txt,.fdx,.pdf" aria-label="Script file" />
        <button onClick={upload} disabled={busy}>
          {script ? "Upload new version" : "Upload script"}
        </button>
      </div>

      {scenes.length > 0 && (
        <div className="breakdown-controls">
          <h3>Breakdown</h3>
          <div className="row tight">
            <label>
              Breakdown by
              <select value={provider} onChange={(e) => setProvider(e.target.value)}>
                {breakdownProviders.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="grow">
              Style notes (optional)
              <input value={style} onChange={(e) => setStyle(e.target.value)} placeholder="e.g. restrained, long takes, handheld in the parking lot" />
            </label>
          </div>
          <label className="check">
            <input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} /> Redo scenes that already have shots
            <span className="muted small"> (locked scenes and shots with generated assets are always kept)</span>
          </label>
          <div className="stack-row">
            <button className="primary" disabled={!provider || busy} onClick={() => onSubmit(request)}>
              Break down {scenes.length} scene{scenes.length === 1 ? "" : "s"}
            </button>
            {estimate && (
              <span className={`small ${estimate.over ? "error" : "muted"}`}>
                Estimated {money(estimate.usd)}
                {estimate.over ? ": over budget" : ""}
              </span>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
