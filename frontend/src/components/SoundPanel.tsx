import { ChangeEvent, useState } from "react";

import { api, Asset, ClipView, EditSettings, EditView, JobRequest, ProviderInfo, SoundCue } from "../api";
import { Check, clock, decibels, NumberField, Slider } from "./EditPanel";
import { usePrice } from "./review";

interface Props {
  projectId: string;
  edit: EditView;
  clips: ClipView[];
  assets: Asset[];
  providers: ProviderInfo[];
  onSettings: (p: Partial<EditSettings>) => void;
  onSubmit: (req: JobRequest) => void;
  onChanged: () => void;
  onError: (msg: string) => void;
}

const nameOf = (a: Asset) => String(a.meta.name ?? `${a.kind} v${a.version}`);

// The mix, what plays where, and making or adding sounds.
export default function SoundPanel({ projectId, edit, clips, assets, providers, onSettings, onSubmit, onChanged, onError }: Props) {
  const { settings } = edit;
  const library = assets.filter((a) => (a.kind === "music" || a.kind === "sfx") && a.is_active);
  const shown = clips.filter((c) => !c.clip.hidden);
  const [kind, setKind] = useState<"sfx" | "music">("sfx");
  const [prompt, setPrompt] = useState("");
  const [seconds, setSeconds] = useState(8);
  const [loop, setLoop] = useState(true);
  const makers = providers.filter((p) => p.type === "sound" && p.implemented && !p.upload_only);
  const [maker, setMaker] = useState("ambience");
  const request: JobRequest = { kind: "sound.generate", params: { provider: maker, kind, prompt: prompt.trim(), duration_s: seconds, loop } };
  const price = usePrice(projectId, prompt.trim() && maker !== "ambience" ? request : null);

  async function run(fn: () => Promise<unknown>) {
    try {
      await fn();
      onChanged();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    }
  }

  function upload(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    form.append("kind", kind);
    form.append("slot", `upload-${Date.now()}`);
    run(() => api.uploadAsset(projectId, form));
  }

  return (
    <div className="finish">
      <div className="fields">
        <Slider label="Dialogue" value={settings.dialogue_db} min={-40} max={12} step={1} format={decibels} onSave={(v) => onSettings({ dialogue_db: v })} />
        <Slider label="Music" value={settings.music_db} min={-40} max={12} step={1} format={decibels} onSave={(v) => onSettings({ music_db: v })} />
        <Slider label="Effects" value={settings.effects_db} min={-40} max={12} step={1} format={decibels} onSave={(v) => onSettings({ effects_db: v })} />
        <label>
          Loudness
          <select value={settings.loudness_lufs} onChange={(e) => onSettings({ loudness_lufs: Number(e.target.value) })}>
            <option value={-14}>Online (−14 LUFS)</option>
            <option value={-16}>Podcast apps (−16 LUFS)</option>
            <option value={-23}>European TV (−23 LUFS)</option>
            <option value={-24}>US TV (−24 LUFS)</option>
            {![-14, -16, -23, -24].includes(settings.loudness_lufs) && <option value={settings.loudness_lufs}>{settings.loudness_lufs} LUFS</option>}
          </select>
        </label>
      </div>
      <div className="checks-row small">
        <Check label="Dialogue" on={settings.dialogue} set={(v) => onSettings({ dialogue: v })} />
        <Check label="Music" on={settings.music} set={(v) => onSettings({ music: v })} />
        <Check label="Effects" on={settings.effects} set={(v) => onSettings({ effects: v })} />
        <Check label="Lower the music under speech" on={settings.duck_music} set={(v) => onSettings({ duck_music: v })} />
      </div>

      <h3>In the film</h3>
      {edit.cues.length === 0 && <p className="muted small">No music or effects placed yet.</p>}
      <ul className="cues">
        {edit.cues.map((c) =>
          c.cue.id === "music-bed" ? (
            <li key="bed" className="small">
              <strong>{c.name}</strong> <span className="muted">plays under the whole film, because no other music is placed</span>
            </li>
          ) : (
            <CueRow key={c.cue.id} cue={c.cue} name={c.name} start={c.start_s} length={c.duration_s} shots={shown} onSave={(next) => run(() => api.updateCue(projectId, c.cue.id, next))} onDelete={() => run(() => api.deleteCue(projectId, c.cue.id))} />
          ),
        )}
      </ul>

      <h3>Library</h3>
      {library.length === 0 && <p className="muted small">Make a sound below, or add a file.</p>}
      <ul className="cues">
        {library.map((a) => (
          <li key={a.id} className="sound small">
            <strong title={a.prompt ?? undefined}>{nameOf(a)}</strong>
            <span className="muted">{a.kind === "music" ? "music" : "effect"}</span>
            <audio src={api.assetUrl(projectId, a.id)} controls preload="none" />
            <button className="small" onClick={() => run(() => api.addCue(projectId, { asset_id: a.id, shot_id: a.kind === "music" ? null : (shown[0]?.shot_id ?? null), loop: Boolean(a.meta.loop), fade_s: a.meta.loop || a.kind === "music" ? 0.5 : 0 }))}>
              Place in film
            </button>
            <button className="small subtle" onClick={() => run(() => api.deleteAsset(projectId, a.id))}>
              Delete
            </button>
          </li>
        ))}
      </ul>

      <h3>Make or add a sound</h3>
      <form
        className="fields"
        onSubmit={(e) => {
          e.preventDefault();
          if (prompt.trim()) onSubmit(request);
        }}
      >
        <label>
          Kind
          <select value={kind} onChange={(e) => setKind(e.target.value as "sfx" | "music")}>
            <option value="sfx">Effect or background</option>
            <option value="music">Music</option>
          </select>
        </label>
        <label>
          With
          <select value={maker} onChange={(e) => setMaker(e.target.value)}>
            {makers.map((p) => (
              <option key={p.id} value={p.id} disabled={Boolean(p.problem)}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
        <NumberField label="Length" value={seconds} min={0.5} max={600} step={1} onSave={setSeconds} />
        <label className="wide">
          Describe it
          <input value={prompt} onChange={(e) => setPrompt(e.target.value)} placeholder={kind === "music" ? "slow tense strings" : "rain on a diner window"} />
        </label>
        <div className="editor-actions wide">
          <button className="small primary" disabled={!prompt.trim()}>
            Make it{price}
          </button>
          <Check label="Loops" on={loop} set={setLoop} />
          <label className="file-button small">
            Add a file as {kind === "music" ? "music" : "an effect"}
            <input type="file" accept="audio/*" onChange={upload} />
          </label>
        </div>
      </form>
      {maker === "ambience" && (
        <p className="muted small">
          {kind === "music"
            ? "Offline, the only music is a low drone. For a score, add a file or use ElevenLabs."
            : "Offline backgrounds: rain, wind, sea, city, machine hum, night drone or room tone, picked from your words. For one-off sounds like a door, add a file or use ElevenLabs."}
        </p>
      )}
    </div>
  );
}

function CueRow({ cue, name, start, length, shots, onSave, onDelete }: { cue: SoundCue; name: string; start: number; length: number; shots: ClipView[]; onSave: (c: Partial<SoundCue>) => void; onDelete: () => void }) {
  const save = (patch: Partial<SoundCue>) => {
    const { asset_id, shot_id, at_s, duration_s, loop, gain_db, fade_s } = { ...cue, ...patch };
    onSave({ asset_id, shot_id, at_s, duration_s, loop, gain_db, fade_s });
  };
  return (
    <li className="cue-row">
      <div className="small">
        <strong>{name}</strong>{" "}
        <span className="muted num">
          {clock(start)} for {length.toFixed(1)}s
        </span>
      </div>
      <div className="fields tight">
        <label>
          From
          <select value={cue.shot_id ?? ""} onChange={(e) => save({ shot_id: e.target.value || null })}>
            <option value="">The film's start</option>
            {shots.map((s) => (
              <option key={s.clip.id} value={s.shot_id}>
                Shot {s.label}
              </option>
            ))}
          </select>
        </label>
        <NumberField label="Plus" value={cue.at_s} min={-60} max={7200} onSave={(v) => save({ at_s: v })} />
        <NumberField label="Level" value={cue.gain_db} min={-60} max={12} step={1} unit="dB" onSave={(v) => save({ gain_db: v })} />
        <NumberField label="Fades" value={cue.fade_s} min={0} max={10} onSave={(v) => save({ fade_s: v })} />
        <NumberField label="Lasts" value={Math.round(length * 100) / 100} min={0.1} max={7200} onSave={(v) => save({ duration_s: v })} />
      </div>
      <div className="editor-actions small">
        <Check label={cue.shot_id ? "Loop to the end of the shot" : "Loop to the end of the film"} on={cue.loop} set={(v) => save({ loop: v, duration_s: null })} />
        <button className="small subtle" onClick={onDelete}>
          Take out
        </button>
      </div>
    </li>
  );
}
