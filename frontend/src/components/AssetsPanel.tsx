import { FormEvent, useRef, useState } from "react";

import { api, Asset, money, Scene } from "../api";

interface Props {
  projectId: string;
  scenes: Scene[];
  assets: Asset[];
  selectedShot: string | null;
  onChanged: () => void;
  onError: (msg: string) => void;
}

const UPLOAD_KINDS = ["keyframe", "look_frame", "reference_character", "reference_location", "storyboard", "video_take"];

// Versions grouped by (shot, kind, slot): the active one is highlighted, the user can switch.
export default function AssetsPanel({ projectId, scenes, assets, selectedShot, onChanged, onError }: Props) {
  const visible = selectedShot ? assets.filter((a) => a.shot_id === selectedShot) : assets;
  const groups = new Map<string, Asset[]>();
  for (const a of visible) {
    const key = `${a.scene_id ?? "-"}/${a.shot_id ?? "-"}|${a.kind}|${a.slot}`;
    groups.set(key, [...(groups.get(key) ?? []), a]);
  }

  async function run(fn: () => Promise<unknown>) {
    try {
      await fn();
      onChanged();
    } catch (e) {
      onError((e as Error).message);
    }
  }

  return (
    <section className="card">
      <h2>Assets {selectedShot && <span className="muted small">for selected shot</span>}</h2>
      <UploadForm projectId={projectId} shotId={selectedShot} onDone={onChanged} onError={onError} />
      {groups.size === 0 && <p className="muted small">Nothing generated yet.</p>}
      {[...groups.entries()].map(([key, versions]) => {
        const [, kind, slot] = key.split("|");
        const owner = scenes.find((sc) => sc.id === versions[0].scene_id);
        return (
          <div key={key} className="asset-group">
            <h3>
              {kind.replace(/_/g, " ")} <span className="muted">· {owner ? `scene ${owner.index + 1}` : slot === "main" ? "project" : slot}{owner && slot !== "main" ? ` · ${slot}` : ""}</span>
            </h3>
            <div className="versions">
              {versions
                .sort((a, b) => b.version - a.version)
                .map((a) => (
                  <figure key={a.id} className={`version ${a.is_active ? "active" : ""}`}>
                    <Preview projectId={projectId} asset={a} />
                    <figcaption>
                      <span>
                        v{a.version}
                        {a.is_active && <span className="tag">active</span>}
                        {a.stale && <span className="tag stale">stale</span>}
                      </span>
                      <span className="muted small">
                        {a.provider ?? "—"}
                        {a.seed != null && ` · seed ${a.seed}`}
                        {a.cost_usd ? ` · ${money(a.cost_usd)}` : ""}
                      </span>
                      <span className="version-actions">
                        {!a.is_active && (
                          <button className="small" onClick={() => run(() => api.activateAsset(projectId, a.id))}>
                            Use this
                          </button>
                        )}
                        <button className="small subtle" onClick={() => run(() => api.deleteAsset(projectId, a.id))}>
                          Delete
                        </button>
                      </span>
                    </figcaption>
                  </figure>
                ))}
            </div>
          </div>
        );
      })}
    </section>
  );
}

function Preview({ projectId, asset }: { projectId: string; asset: Asset }) {
  const url = api.assetUrl(projectId, asset.id);
  if (asset.mime_type?.startsWith("image/")) return <img src={url} alt={`${asset.kind} v${asset.version}`} loading="lazy" />;
  if (asset.mime_type?.startsWith("video/")) return <video src={url} controls muted preload="metadata" />;
  return (
    <a href={url} target="_blank" rel="noreferrer" className="file-preview">
      {asset.mime_type ?? "file"}
    </a>
  );
}

function UploadForm({ projectId, shotId, onDone, onError }: { projectId: string; shotId: string | null; onDone: () => void; onError: (m: string) => void }) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [kind, setKind] = useState("keyframe");
  const [slot, setSlot] = useState("main");

  async function upload(e: FormEvent) {
    e.preventDefault();
    const file = fileRef.current?.files?.[0];
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    form.append("kind", kind);
    form.append("slot", slot || "main");
    if (shotId) form.append("shot_id", shotId);
    try {
      await api.uploadAsset(projectId, form);
      if (fileRef.current) fileRef.current.value = "";
      onDone();
    } catch (err) {
      onError((err as Error).message);
    }
  }

  return (
    <form className="inline-form upload" onSubmit={upload} title="Manual provider: e.g. images made in Midjourney">
      <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Asset kind">
        {UPLOAD_KINDS.map((k) => (
          <option key={k} value={k}>
            {k.replace(/_/g, " ")}
          </option>
        ))}
      </select>
      <input value={slot} onChange={(e) => setSlot(e.target.value)} placeholder="slot" aria-label="Slot" className="narrow" />
      <input type="file" ref={fileRef} accept="image/*,video/*,audio/*" aria-label="File" />
      <button type="submit">Upload</button>
    </form>
  );
}
