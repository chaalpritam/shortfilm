import { ChangeEvent } from "react";

import { api, Asset, JobRequest, ProviderInfo, Shot } from "../api";

interface Props {
  projectId: string;
  shot: Shot;
  assets: Asset[];
  onSubmit: (req: JobRequest) => void;
  providers: ProviderInfo[];
  onChanged: () => void;
  onError: (msg: string) => void;
}

interface Line {
  character: string;
  line: string;
  voice: string;
  start_s: number;
  end_s: number;
}

// The shot's storyboard and scratch dialogue: approve framing and timing before anything costs money.
export default function StoryboardView({ projectId, shot, assets, onSubmit, providers, onChanged, onError }: Props) {
  const active = assets.filter((a) => a.shot_id === shot.id && a.is_active);
  const board = active.find((a) => a.kind === "storyboard");
  const audio = active.find((a) => a.kind === "dialogue_audio" && a.slot === "main");
  const final = active.find((a) => a.kind === "dialogue_audio" && a.slot === "final");
  const studio = providers.find((p) => p.id === "elevenlabs");
  const lines = (audio?.meta.lines as Line[] | undefined) ?? [];
  const hasDialogue = (shot.spec.dialogue?.length ?? 0) > 0;
  const retimed = typeof audio?.meta.retimed_from_s === "number" ? (audio.meta.retimed_from_s as number) : null;

  async function uploadFinal(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    form.append("kind", "dialogue_audio");
    form.append("slot", "final");
    form.append("shot_id", shot.id);
    try {
      await api.uploadAsset(projectId, form);
      onChanged();
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    }
  }

  return (
    <div className="storyboard" onClick={(e) => e.stopPropagation()}>
      <div className="blockout-head">
        <strong className="small">STORYBOARD{board ? ` v${board.version}` : ""}</strong>
        {board?.stale && <span className="tag stale">out of date</span>}
        {board && <span className="muted small">{board.provider === "sketch" ? "sketch from staging" : board.model ?? board.provider}</span>}
      </div>
      {board ? (
        <img className="board" src={api.assetUrl(projectId, board.id)} alt={`Storyboard for shot ${shot.index + 1}`} />
      ) : (
        <p className="muted small">No board yet. A sketch is drawn from the blockout staging in a few seconds, free.</p>
      )}

      {hasDialogue && (
        <div className="dialogue-audio">
          {audio ? (
            <>
              <audio src={api.assetUrl(projectId, audio.id)} controls preload="metadata" />
              <ul className="blockout-notes">
                {lines.map((l, i) => (
                  <li key={i}>
                    <strong>{l.character}</strong> <span className="muted">({l.voice}, {l.start_s.toFixed(1)}–{l.end_s.toFixed(1)}s)</span> {l.line}
                  </li>
                ))}
              </ul>
              {retimed !== null && (
                <p className="muted small">
                  Shot retimed from {retimed.toFixed(1)}s to {shot.duration_s.toFixed(1)}s to fit the reading.
                </p>
              )}
              {audio.stale && <p className="muted small">The lines changed since this reading.</p>}
            </>
          ) : (
            <p className="muted small">No scratch reading yet.</p>
          )}
          {final && (
            <>
              <span className="small">
                Final recording v{final.version}, used in the film{final.stale ? ", but the lines have changed since" : ""}
              </span>
              <audio src={api.assetUrl(projectId, final.id)} controls preload="metadata" />
            </>
          )}
        </div>
      )}

      <div className="editor-actions">
        <button className="small" onClick={() => onSubmit({ kind: "storyboard.generate", shot_id: shot.id, params: {} })}>
          {board ? "Redraw board" : "Draw board"}
        </button>
        {hasDialogue && (
          <button className="small" onClick={() => onSubmit({ kind: "dialogue.generate", shot_id: shot.id, params: {} })}>
            {audio ? "Read lines again" : "Read lines"}
          </button>
        )}
        {hasDialogue && studio && !studio.problem && (
          <button className="small" title="Final voices with ElevenLabs (needs its key in Settings). Shot lengths stay as they are." onClick={() => onSubmit({ kind: "dialogue.generate", shot_id: shot.id, params: { provider: "elevenlabs", final: true } })}>
            {final ? "Record final again" : "Record final"}
          </button>
        )}
        {hasDialogue && (
          <label className="file-button small">
            Upload final recording
            <input type="file" accept="audio/*" onChange={uploadFinal} />
          </label>
        )}
      </div>
    </div>
  );
}
