import { FormEvent, useEffect, useState } from "react";

import { api, money, Project } from "../api";

export default function ProjectsPage() {
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [aspect, setAspect] = useState("16:9");
  const [budget, setBudget] = useState("");

  const load = () => api.projects().then(setProjects).catch((e) => setError(String(e.message)));
  useEffect(() => {
    load();
  }, []);

  async function create(e: FormEvent) {
    e.preventDefault();
    if (!name.trim()) return;
    try {
      const p = await api.createProject({
        name: name.trim(),
        aspect_ratio: aspect,
        budget_usd: budget ? Number(budget) : null,
      });
      window.location.hash = `#/projects/${p.id}`;
    } catch (err) {
      setError((err as Error).message);
    }
  }

  return (
    <div className="page">
      <h1>Projects</h1>
      {error && <p className="error">{error}</p>}

      <form className="card row" onSubmit={create}>
        <label>
          Film title
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Untitled short" />
        </label>
        <label>
          Aspect ratio
          <select value={aspect} onChange={(e) => setAspect(e.target.value)}>
            <option>16:9</option>
            <option>2.39:1</option>
            <option>1.85:1</option>
            <option>4:3</option>
            <option>9:16</option>
          </select>
        </label>
        <label>
          Budget (USD)
          <input
            type="number"
            min="0"
            step="1"
            value={budget}
            onChange={(e) => setBudget(e.target.value)}
            placeholder="No limit"
          />
        </label>
        <button type="submit" className="primary" disabled={!name.trim()}>
          New project
        </button>
      </form>

      {projects === null ? (
        <p className="muted">Loading…</p>
      ) : projects.length === 0 ? (
        <p className="muted">No projects yet. Create one above to start.</p>
      ) : (
        <ul className="list">
          {projects.map((p) => (
            <li key={p.id}>
              <a href={`#/projects/${p.id}`} className="card link">
                <strong>{p.name}</strong>
                <span className="muted">
                  {p.aspect_ratio} · {p.fps} fps · {p.quality_mode} · budget {money(p.budget_usd)}
                </span>
              </a>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
