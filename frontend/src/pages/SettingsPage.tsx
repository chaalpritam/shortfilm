import { useEffect, useState } from "react";

import { api, SettingsView, Stage } from "../api";

const STAGE_LABELS: Partial<Record<Stage, string>> = { qa: "QA", lookdev: "Look dev" };

export default function SettingsPage() {
  const [view, setView] = useState<SettingsView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

  const load = () => api.settings().then(setView).catch((e) => setError(e.message));
  useEffect(() => {
    load();
  }, []);

  async function run(fn: () => Promise<unknown>, msg: string) {
    setError(null);
    try {
      await fn();
      setSaved(msg);
      setTimeout(() => setSaved(null), 2500);
      load();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  if (!view) return <div className="page">{error ? <p className="error">{error}</p> : <p className="muted">Loading…</p>}</div>;

  return (
    <div className="page">
      <h1>Settings</h1>
      {error && <p className="error">{error}</p>}
      {saved && <p className="ok">{saved}</p>}

      <section className="card">
        <h2>Default provider per stage</h2>
        <p className="muted small">Projects and individual shots can override these.</p>
        <table className="table">
          <tbody>
            {view.stages.map((stage) => {
              const options = view.providers.filter((p) => p.stages.includes(stage) && !p.upload_only);
              return (
                <tr key={stage}>
                  <th>{STAGE_LABELS[stage] ?? stage}</th>
                  <td>
                    <select
                      value={view.stage_defaults[stage] ?? ""}
                      onChange={(e) => run(() => api.setStageDefaults({ ...view.stage_defaults, [stage]: e.target.value }), "Default saved")}
                    >
                      <option value="">Automatic</option>
                      {options.map((p) => (
                        <option key={p.id} value={p.id} disabled={!p.implemented}>
                          {p.name}
                          {!p.implemented ? " (coming)" : ""}
                        </option>
                      ))}
                    </select>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </section>

      <section className="card">
        <h2>API keys</h2>
        <p className="muted small">Stored on this Mac in a file only you can read. Never shown again after saving.</p>
        <table className="table">
          <tbody>
            {view.secrets.map((s) => (
              <SecretRow key={s.name} name={s.name} source={s.source} usedBy={s.used_by} onRun={run} />
            ))}
          </tbody>
        </table>
      </section>

      <section className="card">
        <h2>Providers</h2>
        <table className="table providers">
          <thead>
            <tr>
              <th>Provider</th>
              <th>Stages</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {view.providers.map((p) => (
              <tr key={p.id}>
                <td>
                  <strong>{p.name}</strong>
                  {p.notes && <div className="muted small">{p.notes}</div>}
                  {p.problem && <div className="bad small">{p.problem}</div>}
                </td>
                <td className="small">{p.stages.join(", ")}</td>
                <td>
                  <span className={`tag ${p.implemented ? "" : "muted-tag"}`}>{p.upload_only ? "upload" : p.implemented ? "ready" : "planned"}</span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  );
}

function SecretRow({
  name,
  source,
  usedBy,
  onRun,
}: {
  name: string;
  source: string | null;
  usedBy: string[];
  onRun: (fn: () => Promise<unknown>, msg: string) => void;
}) {
  const [value, setValue] = useState("");
  return (
    <tr>
      <th>
        <code>{name}</code>
        <div className="muted small">{usedBy.join(", ")}</div>
      </th>
      <td>
        {source === "app" && <span className="tag">saved</span>}
        {source === "env" && <span className="tag">from environment</span>}
        {!source && <span className="tag muted-tag">not set</span>}
      </td>
      <td>
        <form
          className="inline-form"
          onSubmit={(e) => {
            e.preventDefault();
            if (!value.trim()) return;
            onRun(() => api.setSecret(name, value), `${name} saved`);
            setValue("");
          }}
        >
          <input type="password" value={value} onChange={(e) => setValue(e.target.value)} placeholder="Paste key" autoComplete="off" aria-label={`${name} value`} />
          <button type="submit" disabled={!value.trim()}>
            Save
          </button>
          {source === "app" && (
            <button type="button" className="subtle" onClick={() => onRun(() => api.deleteSecret(name), `${name} removed`)}>
              Remove
            </button>
          )}
        </form>
      </td>
    </tr>
  );
}
