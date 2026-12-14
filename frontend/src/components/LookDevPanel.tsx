import { useEffect, useState } from "react";

import { api, Asset, BibleEntry, JobRequest, Look, LookPreset, PackTarget, Project, ProviderInfo } from "../api";
import { BY_HAND, ByHand, imageProviders, ProviderPick, SlotGallery } from "./art";

interface Props {
  project: Project;
  bible: BibleEntry[];
  assets: Asset[];
  providers: ProviderInfo[];
  onSaveLook: (look: Look) => Promise<void>;
  onSubmit: (req: JobRequest) => void;
  onChanged: () => void;
  onError: (msg: string) => void;
}

const EMPTY: Look = { style: "", palette: [], palette_notes: "", contrast: "", film_stock: "", grain: "", lens: "", era: "", references: "", avoid: "" };
const FIELDS: { key: Exclude<keyof Look, "palette">; label: string; placeholder: string }[] = [
  { key: "style", label: "Style", placeholder: "grounded neo-noir, naturalistic" },
  { key: "palette_notes", label: "Colour", placeholder: "sodium orange against teal shadows" },
  { key: "contrast", label: "Contrast", placeholder: "low-key, deep blacks" },
  { key: "film_stock", label: "Film stock", placeholder: "Kodak Vision3 500T" },
  { key: "grain", label: "Grain", placeholder: "fine grain" },
  { key: "lens", label: "Lens character", placeholder: "vintage anamorphic, oval bokeh" },
  { key: "era", label: "Era and place", placeholder: "present day, small-town America" },
  { key: "references", label: "References", placeholder: "films, photographers, painters" },
  { key: "avoid", label: "Avoid", placeholder: "cartoon, 3D render, oversaturated" },
];
const LOOK_FRAMES = 3;
const CHARACTER_VIEWS = [
  { view: "sheet", label: "Turnaround" },
  { view: "face", label: "Face" },
];
const LOCATION_VIEWS = [
  { view: "establishing", label: "Establishing" },
  { view: "reverse", label: "Reverse" },
];

// Phase 3 look development: the look bible, look frames, and character and location kits.
export default function LookDevPanel({ project, bible, assets, providers, onSaveLook, onSubmit, onChanged, onError }: Props) {
  const [look, setLook] = useState<Look>({ ...EMPTY, ...project.look });
  const [saving, setSaving] = useState(false);
  const options = imageProviders(providers, "lookdev");
  const [provider, setProvider] = useState(options.find((p) => !p.problem && p.id !== "mock-image")?.id ?? BY_HAND);
  const [variants, setVariants] = useState(2);
  const dirty = JSON.stringify({ ...EMPTY, ...project.look }) !== JSON.stringify(look);
  const characters = bible.filter((e) => e.kind === "character");
  const locations = bible.filter((e) => e.kind === "location");
  const versions = (kind: string, slot: string) => assets.filter((a) => a.kind === kind && a.slot === slot && !a.shot_id);

  async function save() {
    setSaving(true);
    try {
      await onSaveLook(look);
    } finally {
      setSaving(false);
    }
  }

  function generate(params: Record<string, unknown>) {
    onSubmit({ kind: "lookdev.generate", params: { provider, variants, ...params } });
  }

  const slot = (kind: string, slotName: string, label: string, target: PackTarget) => (
    <div className="art-cell" key={slotName}>
      <SlotGallery projectId={project.id} versions={versions(kind, slotName)} label={label} onChanged={onChanged} onError={onError} />
      {provider === BY_HAND ? (
        <ByHand projectId={project.id} target={target} onChanged={onChanged} onError={onError} />
      ) : (
        <button className="small" onClick={() => generate({ targets: [target] })}>
          {versions(kind, slotName).length ? "More variants" : "Generate"}
        </button>
      )}
    </div>
  );

  return (
    <section className="card lookdev">
      <h2>Look development</h2>
      <p className="muted small">
        One look for the whole film, then reference images that keep faces and sets the same from shot to shot. Every keyframe prompt uses them.
      </p>

      <h3>Look bible</h3>
      <Presets projectId={project.id} dirty={dirty} canSave={Object.values(look).some((v) => v.length > 0)} onError={onError} onPick={(next) => setLook({ ...EMPTY, ...next })} onSaveLook={onSaveLook} />
      <div className="look-form">
        {FIELDS.map((f) => (
          <label key={f.key}>
            {f.label}
            <input value={look[f.key]} placeholder={f.placeholder} onChange={(e) => setLook({ ...look, [f.key]: e.target.value })} />
          </label>
        ))}
        <div className="palette">
          <span className="palette-label">Palette</span>
          {look.palette.map((c, i) => (
            <span key={i} className="swatch">
              <input type="color" value={c} aria-label={`Palette colour ${i + 1}`} onChange={(e) => setLook({ ...look, palette: look.palette.map((x, j) => (j === i ? e.target.value : x)) })} />
              <button className="link small" aria-label={`Remove colour ${i + 1}`} onClick={() => setLook({ ...look, palette: look.palette.filter((_, j) => j !== i) })}>
                ×
              </button>
            </span>
          ))}
          {look.palette.length < 8 && (
            <button className="small" onClick={() => setLook({ ...look, palette: [...look.palette, "#808080"] })}>
              + Colour
            </button>
          )}
        </div>
      </div>
      <div className="editor-actions">
        <button className="primary small" disabled={!dirty || saving} onClick={save}>
          {saving ? "Saving…" : dirty ? "Save look" : "Look saved"}
        </button>
      </div>

      <ProviderPick providers={options} value={provider} onChange={setProvider} variants={variants} onVariants={setVariants} />
      {provider !== BY_HAND && (
        <div className="editor-actions">
          <button className="small" onClick={() => generate({ kit: "all" })}>
            Generate everything below
          </button>
        </div>
      )}

      <h3>Look frames</h3>
      <div className="art-grid">
        {Array.from({ length: LOOK_FRAMES }, (_, i) => slot("look_frame", `frame-${i + 1}`, `Frame ${i + 1}`, { target: "look", index: i }))}
      </div>

      <h3>Characters</h3>
      {characters.length === 0 && <p className="muted small">No characters in the Bible yet.</p>}
      {characters.map((c) => (
        <div key={c.id} className="kit">
          <div className="kit-head">
            <strong>{c.name}</strong>
            <span className="muted small">{c.description || "Add a description in the Bible: age, build, face, hair."}</span>
          </div>
          <div className="art-grid">{CHARACTER_VIEWS.map((v) => slot("reference_character", `${c.name.toUpperCase()}:${v.view}`, v.label, { target: "character", entry_id: c.id, view: v.view }))}</div>
        </div>
      ))}

      <h3>Locations</h3>
      {locations.length === 0 && <p className="muted small">No locations in the Bible yet.</p>}
      {locations.map((l) => (
        <div key={l.id} className="kit">
          <div className="kit-head">
            <strong>{l.name}</strong>
            {l.description && <span className="muted small">{l.description}</span>}
          </div>
          <div className="art-grid">{LOCATION_VIEWS.map((v) => slot("reference_location", `${l.name.toUpperCase()}:${v.view}`, v.label, { target: "location", entry_id: l.id, view: v.view }))}</div>
        </div>
      ))}
    </section>
  );
}

// Start from a saved look (or one of the built-in ones), or keep this one for other films.
function Presets({ projectId, dirty, canSave, onPick, onSaveLook, onError }: { projectId: string; dirty: boolean; canSave: boolean; onPick: (look: Look) => void; onSaveLook: (look: Look) => Promise<void>; onError: (msg: string) => void }) {
  const [list, setList] = useState<LookPreset[]>([]);
  const [picked, setPicked] = useState("");
  const [name, setName] = useState("");
  const load = () => api.lookPresets().then(setList).catch((e) => onError(e.message));
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const preset = list.find((p) => p.name === picked);

  async function run(fn: () => Promise<unknown>) {
    try {
      await fn();
      load();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <div className="inline-form presets">
      <select value={picked} onChange={(e) => setPicked(e.target.value)} aria-label="Saved looks">
        <option value="">Start from a look…</option>
        {list.map((p) => (
          <option key={p.name} value={p.name}>
            {p.name}
            {p.builtin ? "" : " (yours)"}
          </option>
        ))}
      </select>
      <button
        className="small"
        disabled={!preset}
        title="Replaces the look below, and sets the grain and fades that go with it"
        onClick={() =>
          run(async () => {
            const project = await api.applyLookPreset(projectId, picked);
            onPick(project.look as Look);
            await onSaveLook({ ...EMPTY, ...project.look });
          })
        }
      >
        Use it
      </button>
      {preset && !preset.builtin && (
        <button className="small subtle" onClick={() => run(() => api.deleteLookPreset(picked)).then(() => setPicked(""))}>
          Delete
        </button>
      )}
      <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Name this look" aria-label="Name for this look" maxLength={60} />
      <button className="small" disabled={!name.trim() || dirty || !canSave} title={dirty ? "Save the look first" : "Keep this look for other films"} onClick={() => run(() => api.saveLookPreset(projectId, name.trim())).then(() => setName(""))}>
        Keep
      </button>
    </div>
  );
}
