import { api, Asset, BlenderStatus, JobRequest, Shot } from "../api";

interface Props {
  projectId: string;
  status: BlenderStatus | null;
  shots: Record<string, Shot[]>;
  assets: Asset[];
  onSubmit: (req: JobRequest) => void;
}

// Project-wide blockout controls: Blender status, render what's missing, the film animatic.
export default function BlockoutPanel({ projectId, status, shots, assets, onSubmit }: Props) {
  const all = Object.values(shots).flat();
  const current = (s: Shot) => assets.find((a) => a.shot_id === s.id && a.kind === "blockout_video" && a.is_active);
  const missing = all.filter((s) => !current(s) || current(s)?.stale).length;
  const film = assets.find((a) => a.kind === "animatic" && a.slot === "blockout" && !a.scene_id && a.is_active);
  const ready = Boolean(status?.found && !status.problem);

  return (
    <section className="card">
      <h2>Blockout</h2>
      {status === null ? (
        <p className="muted small">Checking for Blender…</p>
      ) : ready ? (
        <p className="muted small">Blender {status.version} · renders run on this Mac, free.</p>
      ) : (
        <p className="bad small">{status.problem ?? "Blender not found"}</p>
      )}
      {all.length === 0 ? (
        <p className="muted small">Break the script down into shots first.</p>
      ) : (
        <div className="stack">
          <button disabled={!ready || missing === 0} onClick={() => onSubmit({ kind: "blockout.render", params: {} })}>
            {missing === 0 ? "All shots blocked out" : `Render ${missing} missing or out-of-date`}
          </button>
          <button disabled={all.length === missing} onClick={() => onSubmit({ kind: "blockout.animatic", params: {} })}>
            {film ? "Re-cut film animatic" : "Cut film animatic"}
          </button>
        </div>
      )}
      {film && (
        <div className="animatic">
          <video src={api.assetUrl(projectId, film.id)} controls playsInline preload="metadata" />
          <div className="muted small">
            Film animatic v{film.version}
            {typeof film.meta.duration_s === "number" ? ` · ${film.meta.duration_s.toFixed(1)}s` : ""}
            {film.stale ? " · out of date" : ""}
          </div>
        </div>
      )}
    </section>
  );
}
