import { ChangeEvent, useCallback, useEffect, useRef, useState } from "react";

import { api, Asset, ClipSource, ClipView, EditClip, EditImport, EditSettings, EditView, JobRequest, ProviderInfo, Scene } from "../api";
import NotesPanel from "./NotesPanel";
import SoundPanel from "./SoundPanel";

interface Props {
  projectId: string;
  scenes: Scene[];
  assets: Asset[];
  providers: ProviderInfo[];
  version: string; // changes when shots change in a way that moves the edit
  onSubmit: (req: JobRequest) => void;
  onAssetsChanged: () => void;
  onSelectShot: (id: string) => void;
  onError: (msg: string) => void;
}

const SOURCES: Record<ClipSource, string> = { take: "take", blockout: "blockout", keyframe: "keyframe", storyboard: "board", slate: "nothing yet" };
const EXPORTS = [
  { id: "otio", label: "OpenTimelineIO", hint: "DaVinci Resolve 18+, and comes back in below" },
  { id: "fcpxml", label: "Final Cut XML", hint: "Final Cut Pro, Resolve" },
  { id: "edl", label: "EDL", hint: "Premiere, Avid: picture only" },
  { id: "srt", label: "Subtitles", hint: "SRT" },
];
export const clock = (t: number) => `${Math.floor(t / 60)}:${(t % 60).toFixed(1).padStart(4, "0")}`;

// The film: every shot at its best so far, in order, with the finish and the sound.
export default function EditPanel({ projectId, scenes, assets, providers, version, onSubmit, onAssetsChanged, onSelectShot, onError }: Props) {
  const [edit, setEdit] = useState<EditView | null>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const [quality, setQuality] = useState("draft");
  const [scope, setScope] = useState("");
  const [dragging, setDragging] = useState<string | null>(null);
  const player = useRef<HTMLVideoElement>(null);
  const current = assets.filter((a) => a.is_active).map((a) => a.id + a.stale + String(a.meta.approved ?? "")).join();

  const load = useCallback(() => api.edit(projectId).then(setEdit).catch((e) => onError(e.message)), [projectId, onError]);
  useEffect(() => {
    load();
  }, [load, version, current]);

  async function run(fn: () => Promise<EditView>) {
    try {
      setEdit(await fn());
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
      load(); // put the controls back to what is stored
    }
  }

  if (!edit || (edit.clips.length === 0 && edit.hidden.length === 0)) return null;

  const all = [...edit.clips, ...edit.hidden];
  const saved = edit.clips.map((c) => c.clip).concat(edit.hidden.map((c) => c.clip));
  const save = (clips: EditClip[]) => run(() => api.saveClips(projectId, clips));
  const change = (id: string, patch: Partial<EditClip>) => save(saved.map((c) => (c.id === id ? { ...c, ...patch } : c)));
  const settings = (patch: Partial<EditSettings>) => run(() => api.saveEditSettings(projectId, patch));

  function moveTo(id: string, before: string) {
    if (id === before) return;
    const moving = saved.find((c) => c.id === id)!;
    const rest = saved.filter((c) => c.id !== id);
    const from = saved.findIndex((c) => c.id === id);
    const to = saved.findIndex((c) => c.id === before);
    rest.splice(rest.findIndex((c) => c.id === before) + (from < to ? 1 : 0), 0, moving);
    save(rest);
  }

  const clip = edit.clips.find((c) => c.clip.id === picked);
  const at = clip ? edit.clips.indexOf(clip) : -1;
  const cuts = assets.filter((a) => a.kind === "final_cut" && (a.scene_id ?? "") === scope && a.slot === "main").sort((a, b) => b.version - a.version);
  const cut = cuts.find((a) => a.is_active) ?? cuts[0];
  // A scene's cut is stamped for that scene only, so freshness is only known for the film.
  const behind = cut && !scope && cut.meta.fingerprint !== edit.fingerprint;
  const finished = edit.clips.filter((c) => c.source.kind === "take").length;
  const loudness = cut?.meta.loudness as { lufs: number } | null | undefined;

  function jump(c: ClipView) {
    setPicked(c.clip.id === picked ? null : c.clip.id);
    const stamp = (cut?.meta.cut as { shot_id: string; start_s: number }[] | undefined)?.find((x) => x.shot_id === c.shot_id);
    if (player.current && stamp) player.current.currentTime = stamp.start_s + 0.02;
  }

  return (
    <section className="card edit">
      <h2>The film</h2>
      <p className="muted small">
        {clock(edit.duration_s)} · {finished} of {edit.clips.length} shots have a take. The rest play as blockouts, keyframes or boards.
      </p>

      {cut && (
        <>
          <video key={cut.id} ref={player} className="film" src={api.assetUrl(projectId, cut.id)} controls playsInline preload="metadata" />
          <p className="muted small">
            Cut v{cut.version} · {String(cut.meta.quality)}
            {loudness ? ` · ${loudness.lufs.toFixed(0)} LUFS` : " · silent"}
            {behind ? " · the edit has changed since: render again" : ""}
            {cuts.length > 1 && (
              <>
                {" · "}
                <select className="slim" value={cut.id} aria-label="Cut version" onChange={(e) => api.activateAsset(projectId, e.target.value).then(onAssetsChanged).catch((err) => onError(err.message))}>
                  {cuts.map((c) => (
                    <option key={c.id} value={c.id}>
                      v{c.version} ({String(c.meta.quality)})
                    </option>
                  ))}
                </select>
              </>
            )}
          </p>
        </>
      )}

      <div className="strip" role="list" aria-label="Shots in the film">
        {edit.clips.map((c) => (
          <button
            key={c.clip.id}
            role="listitem"
            className={`strip-clip s-${c.source.kind}${c.clip.id === picked ? " on" : ""}${c.clip.id === dragging ? " dragging" : ""}`}
            style={{ flexGrow: c.duration_s }}
            draggable
            onDragStart={() => setDragging(c.clip.id)}
            onDragEnd={() => setDragging(null)}
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              if (dragging) moveTo(dragging, c.clip.id);
              setDragging(null);
            }}
            onClick={() => jump(c)}
            title={`${c.label} · ${c.duration_s.toFixed(1)}s · ${SOURCES[c.source.kind]}\n${c.name}`}
            aria-label={`Shot ${c.label}, ${c.duration_s.toFixed(1)} seconds, ${SOURCES[c.source.kind]}`}
            aria-pressed={c.clip.id === picked}
          >
            <span>{c.label}</span>
            {c.clip.transition !== "cut" && <i aria-hidden="true">{c.clip.transition === "dissolve" ? "⤫" : "◐"}</i>}
          </button>
        ))}
      </div>
      <ul className="legend small muted">
        {(Object.keys(SOURCES) as ClipSource[])
          .filter((k) => edit.clips.some((c) => c.source.kind === k))
          .map((k) => (
            <li key={k}>
              <span className={`key s-${k}`} /> {SOURCES[k]}
            </li>
          ))}
        {edit.custom_order && (
          <li>
            <button className="link" onClick={() => run(() => api.resetEdit(projectId))}>
              Back to script order and full lengths
            </button>
          </li>
        )}
      </ul>
      {edit.problems.map((p) => (
        <p key={p} className="warn small">
          {p}
        </p>
      ))}

      {clip && (
        <ClipForm
          key={clip.clip.id}
          view={clip}
          last={at === edit.clips.length - 1}
          onChange={(patch) => change(clip.clip.id, patch)}
          onEarlier={at > 0 ? () => moveTo(clip.clip.id, edit.clips[at - 1].clip.id) : undefined}
          onLater={at < edit.clips.length - 1 ? () => moveTo(clip.clip.id, edit.clips[at + 1].clip.id) : undefined}
          onOpen={() => onSelectShot(clip.shot_id)}
        />
      )}
      {edit.hidden.length > 0 && (
        <p className="small muted">
          Left out:{" "}
          {edit.hidden.map((c) => (
            <button key={c.clip.id} className="small" onClick={() => change(c.clip.id, { hidden: false })} title={c.name}>
              Put {c.label} back
            </button>
          ))}
        </p>
      )}

      <div className="editor-actions render-row">
        <select value={scope} onChange={(e) => setScope(e.target.value)} aria-label="What to render">
          <option value="">Whole film</option>
          {scenes.map((s) => (
            <option key={s.id} value={s.id}>
              Scene {s.index + 1}
            </option>
          ))}
        </select>
        <select value={quality} onChange={(e) => setQuality(e.target.value)} aria-label="Quality">
          <option value="draft">Draft, 1280 wide</option>
          <option value="final">Final, 1920 wide</option>
          <option value="4k">4K, enlarged</option>
        </select>
        <button className="primary" onClick={() => onSubmit({ kind: "edit.render", scene_id: scope || undefined, params: { quality } })}>
          {cut ? "Render again" : "Render"}
        </button>
        {cut && (
          <a className="button" href={api.assetUrl(projectId, cut.id)} download={`film_v${cut.version}.mp4`}>
            Download
          </a>
        )}
      </div>

      <details>
        <summary>Picture finish</summary>
        <PictureFinish projectId={projectId} settings={edit.settings} assets={assets} onChange={settings} onAssetsChanged={onAssetsChanged} onError={onError} />
      </details>
      <details>
        <summary>Sound</summary>
        <SoundPanel projectId={projectId} edit={edit} clips={all} assets={assets} providers={providers} onSettings={settings} onSubmit={onSubmit} onChanged={() => { load(); onAssetsChanged(); }} onError={onError} />
      </details>
      <details>
        <summary>Review notes</summary>
        <NotesPanel projectId={projectId} cut={cut} player={player} clips={all} onSelectShot={onSelectShot} onError={onError} />
      </details>
      <details>
        <summary>Other editing apps</summary>
        <Exchange projectId={projectId} onApplied={load} onError={onError} />
      </details>
    </section>
  );
}

// A number that is saved when you leave it or press Enter, not on every keystroke.
export function NumberField({ label, value, min, max, step = 0.1, unit = "s", onSave }: { label: string; value: number; min: number; max: number; step?: number; unit?: string; onSave: (v: number) => void }) {
  const [draft, setDraft] = useState(String(value));
  useEffect(() => setDraft(String(value)), [value]);
  function commit() {
    const next = Number(draft);
    if (draft.trim() === "" || Number.isNaN(next)) return setDraft(String(value));
    const safe = Math.min(Math.max(next, min), max);
    setDraft(String(safe));
    if (safe !== value) onSave(safe);
  }
  return (
    <label>
      {label}
      <span className="with-unit">
        <input type="number" value={draft} min={min} max={max} step={step} onChange={(e) => setDraft(e.target.value)} onBlur={commit} onKeyDown={(e) => e.key === "Enter" && commit()} />
        {unit}
      </span>
    </label>
  );
}

export function Slider({ label, value, min, max, step, format, onSave }: { label: string; value: number; min: number; max: number; step: number; format: (v: number) => string; onSave: (v: number) => void }) {
  const [draft, setDraft] = useState(value);
  useEffect(() => setDraft(value), [value]);
  const commit = () => draft !== value && onSave(draft);
  return (
    <label>
      <span>
        {label} <span className="num">{format(draft)}</span>
      </span>
      <input type="range" min={min} max={max} step={step} value={draft} onChange={(e) => setDraft(Number(e.target.value))} onPointerUp={commit} onKeyUp={commit} onBlur={commit} />
    </label>
  );
}

const percent = (v: number) => `${Math.round(v * 100)}%`;
const decibels = (v: number) => `${v > 0 ? "+" : ""}${v} dB`;

function ClipForm({ view, last, onChange, onEarlier, onLater, onOpen }: { view: ClipView; last: boolean; onChange: (patch: Partial<EditClip>) => void; onEarlier?: () => void; onLater?: () => void; onOpen: () => void }) {
  const { clip } = view;
  const round = (v: number) => Math.round(v * 100) / 100;
  // Cut points are in the shot's time; the clip may start part-way through it.
  const ends = view.cut_points.filter((p) => p.at_s - clip.trim_s > 0.4).slice(0, 4);
  return (
    <div className="clip-form">
      <div className="blockout-head">
        <strong>Shot {view.label}</strong>
        <span className="muted small">
          {SOURCES[view.source.kind]}
          {view.source.version ? ` v${view.source.version}` : ""}
          {view.source.stale ? ", out of date" : ""} · {view.name}
        </span>
      </div>
      <div className="fields">
        <NumberField label="Start later by" value={round(clip.trim_s)} min={-5} max={120} onSave={(v) => onChange({ trim_s: v })} />
        <NumberField label="Lasts" value={round(view.duration_s)} min={0.2} max={120} onSave={(v) => onChange({ duration_s: v })} />
        <label>
          Into the next shot
          <select disabled={last} value={clip.transition} onChange={(e) => onChange({ transition: e.target.value as EditClip["transition"] })}>
            <option value="cut">Cut</option>
            <option value="dissolve">Dissolve</option>
            <option value="fade">Through black</option>
          </select>
        </label>
        {clip.transition !== "cut" && !last && <NumberField label="Over" value={clip.transition_s} min={0.1} max={3} onSave={(v) => onChange({ transition_s: v })} />}
        {view.voice && <NumberField label="Dialogue level" value={clip.dialogue_db} min={-60} max={12} step={1} unit="dB" onSave={(v) => onChange({ dialogue_db: v })} />}
      </div>
      {ends.length > 0 && (
        <p className="small muted cut-points">
          Cut on the action:{" "}
          {ends.map((p) => (
            <button key={p.at_s} className="small" title={p.why} onClick={() => onChange({ duration_s: round(p.at_s - clip.trim_s) })}>
              {(p.at_s - clip.trim_s).toFixed(1)}s, {p.why}
            </button>
          ))}
        </p>
      )}
      <div className="editor-actions">
        <button className="small" disabled={!onEarlier} onClick={onEarlier}>
          Earlier
        </button>
        <button className="small" disabled={!onLater} onClick={onLater}>
          Later
        </button>
        {clip.duration_s !== null && (
          <button className="small" onClick={() => onChange({ duration_s: null, trim_s: 0 })}>
            Full length
          </button>
        )}
        <button className="small" onClick={() => onChange({ hidden: true })}>
          Leave out
        </button>
        {view.source.kind === "take" && (
          <label className="check small">
            <input type="checkbox" checked={clip.take_audio} onChange={(e) => onChange({ take_audio: e.target.checked })} />
            Use the take's own sound
          </label>
        )}
        <span className="spacer" />
        <button className="small" onClick={onOpen}>
          Open the shot
        </button>
      </div>
    </div>
  );
}

function PictureFinish({ projectId, settings, assets, onChange, onAssetsChanged, onError }: { projectId: string; settings: EditSettings; assets: Asset[]; onChange: (p: Partial<EditSettings>) => void; onAssetsChanged: () => void; onError: (msg: string) => void }) {
  const luts = assets.filter((a) => a.kind === "other" && a.slot === "lut");
  const looks = assets.filter((a) => a.kind === "look_frame" && a.is_active);
  async function upload(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".cube")) return onError("Colour looks (LUTs) need to be .cube files.");
    const form = new FormData();
    form.append("file", file);
    form.append("kind", "other");
    form.append("slot", "lut");
    form.append("notes", file.name);
    try {
      const asset = await api.uploadAsset(projectId, form);
      onChange({ lut_asset_id: asset.id });
      onAssetsChanged();
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    }
  }
  return (
    <div className="finish">
      <div className="fields">
        <Slider label="Match colour between shots" value={settings.match_colour} min={0} max={1} step={0.05} format={percent} onSave={(v) => onChange({ match_colour: v })} />
        <label>
          Match to
          <select value={settings.match_asset_id ?? ""} onChange={(e) => onChange({ match_asset_id: e.target.value || null })}>
            <option value="">Each scene's first finished shot</option>
            {looks.map((a) => (
              <option key={a.id} value={a.id}>
                Look {a.slot.replace("-", " ")}
              </option>
            ))}
          </select>
        </label>
        <Slider label="Film grain" value={settings.grain} min={0} max={1} step={0.05} format={percent} onSave={(v) => onChange({ grain: v })} />
        <label>
          LUT
          <select value={settings.lut_asset_id ?? ""} onChange={(e) => onChange({ lut_asset_id: e.target.value || null })}>
            <option value="">None</option>
            {luts.map((a) => (
              <option key={a.id} value={a.id}>
                {a.notes || `LUT v${a.version}`}
              </option>
            ))}
          </select>
        </label>
        {settings.lut_asset_id && <Slider label="LUT strength" value={settings.lut_strength} min={0} max={1} step={0.05} format={percent} onSave={(v) => onChange({ lut_strength: v })} />}
        <NumberField label="Fade in" value={settings.fade_in_s} min={0} max={5} onSave={(v) => onChange({ fade_in_s: v })} />
        <NumberField label="Fade out" value={settings.fade_out_s} min={0} max={5} onSave={(v) => onChange({ fade_out_s: v })} />
        <label>
          Shape
          <select value={settings.aspect_ratio ?? ""} onChange={(e) => onChange({ aspect_ratio: e.target.value || null })}>
            <option value="">As filmed</option>
            {["16:9", "1.85:1", "2.39:1", "4:3", "1:1", "9:16"].map((r) => (
              <option key={r}>{r}</option>
            ))}
          </select>
        </label>
      </div>
      <div className="checks-row small">
        <Check label="Even out flicker in takes" on={settings.deflicker} set={(v) => onChange({ deflicker: v })} />
        <Check label="Smooth takes made at a lower frame rate (slow)" on={settings.smooth_motion} set={(v) => onChange({ smooth_motion: v })} />
        <Check label="Label unfinished shots" on={settings.label_unfinished} set={(v) => onChange({ label_unfinished: v })} />
        <label className="file-button small">
          Add a LUT (.cube)
          <input type="file" accept=".cube" onChange={upload} />
        </label>
      </div>
    </div>
  );
}

export function Check({ label, on, set }: { label: string; on: boolean; set: (v: boolean) => void }) {
  return (
    <label className="check">
      <input type="checkbox" checked={on} onChange={(e) => set(e.target.checked)} />
      {label}
    </label>
  );
}

// Take the edit to Resolve, Final Cut or Premiere, and bring an OpenTimelineIO edit back.
function Exchange({ projectId, onApplied, onError }: { projectId: string; onApplied: () => void; onError: (msg: string) => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<EditImport | null>(null);

  async function send(chosen: File, apply: boolean) {
    const form = new FormData();
    form.append("file", chosen);
    try {
      const result = await api.importEdit(projectId, form, apply);
      setPreview(result);
      if (apply) onApplied();
    } catch (e) {
      setPreview(null);
      onError(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <div className="finish small">
      <p className="muted">These files point at the footage in this project's folder, so open them on this Mac. Colour, grain and loudness are not carried over.</p>
      <div className="editor-actions">
        {EXPORTS.map((x) => (
          <a key={x.id} className="button small" href={api.exportUrl(projectId, x.id)} title={x.hint} download>
            {x.label}
          </a>
        ))}
        <label className="file-button small">
          Bring an .otio edit back
          <input
            type="file"
            accept=".otio"
            onChange={(e) => {
              const chosen = e.target.files?.[0];
              e.target.value = "";
              if (!chosen) return;
              setFile(chosen);
              send(chosen, false);
            }}
          />
        </label>
      </div>
      {preview && file && (
        <div className="review">
          <strong>{preview.applied ? "Done: the edit now matches" : "This would change"} {file.name}</strong>
          {preview.changes.length === 0 && <p>{preview.applied ? "" : "Nothing: it is the same edit."}</p>}
          <ul>
            {preview.changes.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
          {preview.unmatched.length > 0 && <p className="warn">Not from this film, so left out: {preview.unmatched.join(", ")}</p>}
          <div className="editor-actions">
            {!preview.applied && preview.changes.length > 0 && (
              <button className="small primary" onClick={() => send(file, true)}>
                Use this edit
              </button>
            )}
            <button className="small" onClick={() => setPreview(null)}>
              {preview.applied ? "Close" : "Cancel"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export { decibels };
