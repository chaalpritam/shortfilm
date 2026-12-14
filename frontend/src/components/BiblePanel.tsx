import { FormEvent, useEffect, useState } from "react";

import { api, BibleEntry, VoiceList } from "../api";

interface Props {
  projectId: string;
  entries: BibleEntry[];
  onChanged: () => void;
  onError: (msg: string) => void;
}

const KINDS: BibleEntry["kind"][] = ["character", "location", "prop"];
const TITLES = { character: "Characters", location: "Locations", prop: "Props" };

// What must look the same in every shot. Phase 3 attaches locked reference images.
export default function BiblePanel({ projectId, entries, onChanged, onError }: Props) {
  const [editing, setEditing] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [kind, setKind] = useState<BibleEntry["kind"]>("prop");

  async function run(fn: () => Promise<unknown>) {
    try {
      await fn();
      onChanged();
    } catch (e) {
      onError((e as Error).message);
    }
  }

  function add(e: FormEvent) {
    e.preventDefault();
    if (!name.trim()) return;
    run(() => api.createBible(projectId, { kind, name: name.trim() }));
    setName("");
  }

  return (
    <section className="card">
      <h2>Bible</h2>
      {entries.length === 0 && <p className="muted small">Filled from the script on import and enriched by the breakdown.</p>}
      {KINDS.map((k) => {
        const list = entries.filter((e) => e.kind === k);
        if (!list.length) return null;
        return (
          <div key={k} className="bible-group">
            <h3>{TITLES[k]}</h3>
            <ul className="bible-list">
              {list.map((e) =>
                editing === e.id ? (
                  <BibleForm key={e.id} entry={e} onCancel={() => setEditing(null)} onSave={(patch) => run(() => api.updateBible(projectId, e.id, patch)).then(() => setEditing(null))} onDelete={() => run(() => api.deleteBible(projectId, e.id))} />
                ) : (
                  <li key={e.id}>
                    <button className="bible-item" onClick={() => setEditing(e.id)}>
                      <strong>{e.name}</strong>
                      {e.description ? <span className="small"> {e.description}</span> : <span className="muted small"> add a description</span>}
                      {typeof e.attributes.wardrobe === "string" && e.attributes.wardrobe && <div className="muted small">Wardrobe: {e.attributes.wardrobe}</div>}
                      {typeof e.attributes.voice === "string" && e.attributes.voice && <div className="muted small">Voice: {e.attributes.voice}</div>}
                    </button>
                  </li>
                ),
              )}
            </ul>
          </div>
        );
      })}
      <form className="inline-form" onSubmit={add}>
        <select value={kind} onChange={(e) => setKind(e.target.value as BibleEntry["kind"])} aria-label="Entry type">
          {KINDS.map((k) => (
            <option key={k} value={k}>
              {k}
            </option>
          ))}
        </select>
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Name" aria-label="Entry name" />
        <button type="submit">Add</button>
      </form>
    </section>
  );
}

function BibleForm({ entry, onSave, onCancel, onDelete }: { entry: BibleEntry; onSave: (p: Partial<BibleEntry>) => void; onCancel: () => void; onDelete: () => void }) {
  const [description, setDescription] = useState(entry.description);
  const [wardrobe, setWardrobe] = useState(String(entry.attributes.wardrobe ?? ""));
  const [voice, setVoice] = useState(String(entry.attributes.voice ?? ""));
  const [voices, setVoices] = useState<VoiceList["voices"]>([]);
  const [finalVoice, setFinalVoice] = useState(String(entry.attributes.final_voice ?? ""));
  const [finals, setFinals] = useState<VoiceList["voices"]>([]);
  useEffect(() => {
    if (entry.kind !== "character") return;
    api.voices("elevenlabs").then((v) => setFinals(v.voices)).catch(() => setFinals([]));
    api.voices().then((v) => setVoices(v.voices)).catch(() => setVoices([]));
  }, [entry.kind]);
  return (
    <li className="bible-form">
      <strong>{entry.name}</strong>
      <label>
        Description
        <textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
      </label>
      {entry.kind === "character" && (
        <label>
          Default wardrobe
          <input value={wardrobe} onChange={(e) => setWardrobe(e.target.value)} />
        </label>
      )}
      {entry.kind === "character" && voices.length > 0 && (
        <label>
          Scratch voice
          <select value={voice} onChange={(e) => setVoice(e.target.value)}>
            <option value="">Cast automatically</option>
            {voices.map((v) => (
              <option key={v.id} value={v.id}>
                {v.name} ({v.locale.replace("_", "-")})
              </option>
            ))}
          </select>
        </label>
      )}
      {entry.kind === "character" && finals.length > 0 && (
        <label>
          Final voice
          <select value={finalVoice} onChange={(e) => setFinalVoice(e.target.value)}>
            <option value="">Cast automatically</option>
            {finals.map((v) => (
              <option key={v.id} value={v.id}>
                {v.name} ({v.locale})
              </option>
            ))}
          </select>
        </label>
      )}
      <div className="editor-actions">
        <button className="primary small" onClick={() => onSave({ description, attributes: { ...entry.attributes, wardrobe: wardrobe || undefined, voice: voice || undefined, final_voice: finalVoice || undefined } })}>
          Save
        </button>
        <button className="small" onClick={onCancel}>
          Cancel
        </button>
        <span className="spacer" />
        <button className="small subtle" onClick={onDelete}>
          Delete
        </button>
      </div>
    </li>
  );
}
