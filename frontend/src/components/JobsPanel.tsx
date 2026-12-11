import { api, Job, money } from "../api";

export default function JobsPanel({ projectId, jobs, onError }: { projectId: string; jobs: Job[]; onError: (m: string) => void }) {
  async function run(fn: () => Promise<unknown>) {
    try {
      await fn();
    } catch (e) {
      onError((e as Error).message);
    }
  }

  return (
    <section className="card">
      <h2>Jobs</h2>
      {jobs.length === 0 && <p className="muted small">No jobs yet.</p>}
      <ul className="jobs">
        {jobs.slice(0, 30).map((job) => (
          <li key={job.id} className={`job ${job.status}`}>
            <div className="job-head">
              <strong>{job.kind}</strong>
              <span className={`status ${job.status}`}>{job.status}</span>
            </div>
            {(job.status === "running" || job.status === "queued") && (
              <div className="meter">
                <div style={{ width: `${Math.round(job.progress * 100)}%` }} />
              </div>
            )}
            <div className="muted small">
              {job.error ?? job.message}
              {" · "}
              {job.actual_cost_usd ? money(job.actual_cost_usd) : `est. ${money(job.estimated_cost_usd)}`}
              {job.params.provider ? ` · ${String(job.params.provider)}` : ""}
            </div>
            <div className="job-actions">
              {(job.status === "running" || job.status === "queued") && (
                <button className="small" onClick={() => run(() => api.cancelJob(projectId, job.id))}>
                  Cancel
                </button>
              )}
              {(job.status === "failed" || job.status === "cancelled") && (
                <button className="small" onClick={() => run(() => api.retryJob(projectId, job.id))}>
                  Retry
                </button>
              )}
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
