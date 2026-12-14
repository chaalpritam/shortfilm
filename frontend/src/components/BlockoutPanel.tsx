import { ChangeEvent, useState } from "react";

import { api, Asset, BlenderStatus, JobRequest, Shot } from "../api";

interface Props {
  projectId: string;
  status: BlenderStatus | null;
  shots: Record<string, Shot[]>;
  assets: Asset[];
  onSubmit: (req: JobRequest) => void;
  onChanged: () => void;
  onError: (msg: string) => void;
}

// Project-wide previs: boards, scratch dialogue, blockouts, temp music and the film animatic.
export default function BlockoutPanel({ projectId, status, shots, assets, onSubmit, onChanged, onError }: Props) {
  const [uploading, setUploading] = useState(false);
  const all = Object.values(shots).flat();
  const activeOf = (s: Shot, kind: string) => assets.find((a) => a.shot_id === s.id && a.kind === kind && a.is_active && a.slot === "main");
  const needs = (kind: string, list: Shot[] = all) => list.filter((s) => !activeOf(s, kind) || activeOf(s, kind)?.stale).length;
  const talking = all.filter((s) => (s.spec.dialogue?.length ?? 0) > 0);
  const boards = needs("storyboard");
  const lines = needs("dialogue_audio", talking);
  const blockouts = needs("blockout_video");
  const music = assets.find((a) => a.kind === "music" && a.slot === "main" && a.is_active);
  const film = assets.find((a) => a.kind === "animatic" && a.slot === "main" && !a.scene_id && a.is_active);
  const ready = Boolean(status?.found && !status.problem);

  async function uploadMusic(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    form.append("kind", "music");
    setUploading(true);
    try {
      await api.uploadAsset(projectId, form);
      onChanged();
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      setUploading(false);
    }
  }

  return (
    <section className="card">
      <h2>Previs</h2>
      {status === null ? (
        <p className="muted small">Checking for Blender…</p>
      ) : ready ? (
        <p className="muted small">Blender {status.version} · boards, voices and blockouts run on this Mac, free.</p>
      ) : (
        <p className="bad small">{status.problem ?? "Blender not found"}</p>
      )}
      {all.length === 0 ? (
        <p className="muted small">Break the script down into shots first.</p>
      ) : (
        <div className="stack">
          <button disabled={boards === 0} onClick={() => onSubmit({ kind: "storyboard.generate", params: {} })}>
            {boards === 0 ? "Every shot has a board" : `Draw ${boards} board${boards === 1 ? "" : "s"}`}
          </button>
          {talking.length > 0 && (
            <button disabled={lines === 0} onClick={() => onSubmit({ kind: "dialogue.generate", params: {} })}>
              {lines === 0 ? "All lines read" : `Read lines for ${lines} shot${lines === 1 ? "" : "s"}`}
            </button>
          )}
          <button disabled={!ready || blockouts === 0} onClick={() => onSubmit({ kind: "blockout.render", params: {} })}>
            {blockouts === 0 ? "All shots blocked out" : `Render ${blockouts} missing or out-of-date blockout${blockouts === 1 ? "" : "s"}`}
          </button>
          <label className="file-button">
            {uploading ? "Uploading…" : music ? `Temp music v${music.version} · replace` : "Add temp music"}
            <input type="file" accept="audio/*" onChange={uploadMusic} disabled={uploading} />
          </label>
          <button className="primary" onClick={() => onSubmit({ kind: "animatic.cut", params: {} })}>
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
            {film.meta.music ? " · with temp music" : ""}
            {film.stale ? " · out of date" : ""}
          </div>
        </div>
      )}
    </section>
  );
}
