import { api, Asset, JobRequest, Shot } from "../api";

interface Props {
  projectId: string;
  shot: Shot;
  assets: Asset[];
  onSubmit: (req: JobRequest) => void;
}

interface Line {
  character: string;
  line: string;
  voice: string;
  start_s: number;
  end_s: number;
}

// The shot's storyboard and scratch dialogue: approve framing and timing before anything costs money.
export default function StoryboardView({ projectId, shot, assets, onSubmit }: Props) {
  const active = assets.filter((a) => a.shot_id === shot.id && a.is_active);
  const board = active.find((a) => a.kind === "storyboard");
  const audio = active.find((a) => a.kind === "dialogue_audio");
  const lines = (audio?.meta.lines as Line[] | undefined) ?? [];
  const hasDialogue = (shot.spec.dialogue?.length ?? 0) > 0;
  const retimed = typeof audio?.meta.retimed_from_s === "number" ? (audio.meta.retimed_from_s as number) : null;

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
      </div>
    </div>
  );
}
