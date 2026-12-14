import { ChangeEvent, FormEvent, RefObject, useCallback, useEffect, useState } from "react";

import { api, Asset, ClipView, ReviewNote } from "../api";
import { Check, clock } from "./EditPanel";

interface Props {
  projectId: string;
  cut: Asset | undefined;
  player: RefObject<HTMLVideoElement | null>;
  clips: ClipView[];
  onSelectShot: (id: string) => void;
  onError: (msg: string) => void;
}

// Notes against the cut: yours, and the ones a reviewer sends back.
export default function NotesPanel({ projectId, cut, player, clips, onSelectShot, onError }: Props) {
  const [notes, setNotes] = useState<ReviewNote[]>([]);
  const [text, setText] = useState("");
  const [withNotes, setWithNotes] = useState(false);
  const [all, setAll] = useState(false);
  const [added, setAdded] = useState<string | null>(null);
  const load = useCallback(() => api.notes(projectId).then(setNotes).catch((e) => onError(e.message)), [projectId, onError]);
  useEffect(() => {
    load();
  }, [load]);

  const labels = new Map(clips.map((c) => [c.shot_id, c.label]));
  const open = notes.filter((n) => !n.resolved);
  const shown = all ? notes : open;

  async function run(fn: () => Promise<unknown>) {
    try {
      await fn();
      await load();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    }
  }

  function add(e: FormEvent) {
    e.preventDefault();
    if (!text.trim() || !cut) return;
    const at_s = Math.round((player.current?.currentTime ?? 0) * 100) / 100;
    run(() => api.addNote(projectId, { asset_id: cut.id, at_s, text: text.trim() })).then(() => setText(""));
  }

  function bringIn(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    run(async () => {
      const list = await api.importNotes(projectId, form);
      setAdded(list.length ? `Added ${list.length} note${list.length === 1 ? "" : "s"}` : "Those notes are already here");
    });
  }

  return (
    <div className="finish small">
      {!cut ? (
        <p className="muted">Render the film first, then pause it where something needs a note.</p>
      ) : (
        <form className="inline-form" onSubmit={add}>
          <input value={text} onChange={(e) => setText(e.target.value)} onFocus={() => player.current?.pause()} placeholder="A note about the moment the film is paused on" aria-label="New note" />
          <button className="small primary" disabled={!text.trim()}>
            Add note
          </button>
        </form>
      )}
      <ul className="cues notes">
        {shown.map((n) => (
          <li key={n.id} className={n.resolved ? "done" : ""}>
            <div className="editor-actions">
              {n.at_s !== null && (
                <button
                  className="small num"
                  title={n.asset_id === cut?.id ? "Go there in the film" : "From another version"}
                  onClick={() => {
                    if (player.current) {
                      player.current.currentTime = n.at_s!;
                      player.current.pause();
                    }
                  }}
                >
                  {clock(n.at_s)}
                </button>
              )}
              {n.shot_id && labels.has(n.shot_id) && (
                <button className="link" onClick={() => onSelectShot(n.shot_id!)}>
                  Shot {labels.get(n.shot_id)}
                </button>
              )}
              {n.author && <span className="muted">{n.author}</span>}
              <span className="spacer" />
              <Check label="Done" on={n.resolved} set={(v) => run(() => api.updateNote(projectId, n.id, { resolved: v }))} />
              <button className="small subtle" onClick={() => run(() => api.deleteNote(projectId, n.id))}>
                Delete
              </button>
            </div>
            <p>{n.text}</p>
          </li>
        ))}
      </ul>
      {notes.length > open.length && (
        <button className="link" onClick={() => setAll(!all)}>
          {all ? "Hide finished notes" : `Show ${notes.length - open.length} finished`}
        </button>
      )}
      <h3>Send it to someone</h3>
      <p className="muted">
        Downloads a zip with the video and a page that opens in any browser, with no account. They write notes there and send you back a small file. Nothing is uploaded.
      </p>
      <div className="editor-actions">
        {cut && (
          <a className="button small" href={api.reviewPackageUrl(projectId, cut.id, withNotes)} download>
            Download review package
          </a>
        )}
        {cut && notes.some((n) => n.asset_id === cut.id) && <Check label="Include the notes so far" on={withNotes} set={setWithNotes} />}
        <label className="file-button small">
          Add notes sent back
          <input type="file" accept=".json,application/json" onChange={bringIn} />
        </label>
        {added && <span className="ok">{added}</span>}
      </div>
    </div>
  );
}
