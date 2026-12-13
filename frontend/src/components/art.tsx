import { ChangeEvent, useState } from "react";

import { api, Asset, PackTarget, PromptPack, ProviderInfo } from "../api";
import { Reviews, VerdictTag } from "./review";

// Shared Phase 3 pieces: pick a hero among versions, make an image by hand, choose a provider.

export const BY_HAND = "by-hand";

export function imageProviders(providers: ProviderInfo[], stage: "lookdev" | "keyframes"): ProviderInfo[] {
  return providers.filter((p) => p.type === "image" && p.implemented && !p.upload_only && p.stages.includes(stage) && p.id !== "sketch");
}

interface ProviderPickProps {
  providers: ProviderInfo[];
  value: string;
  onChange: (id: string) => void;
  variants: number;
  onVariants: (n: number) => void;
}

// Which model makes the images; "by hand" means Midjourney (or any app) plus an upload.
export function ProviderPick({ providers, value, onChange, variants, onVariants }: ProviderPickProps) {
  return (
    <div className="art-controls">
      <label>
        Make images with
        <select value={value} onChange={(e) => onChange(e.target.value)}>
          <option value={BY_HAND}>Midjourney or any app (copy prompt, upload)</option>
          {providers.map((p) => (
            <option key={p.id} value={p.id} disabled={Boolean(p.problem)}>
              {p.name}
              {p.problem ? ` (${p.problem})` : ""}
            </option>
          ))}
        </select>
      </label>
      {value !== BY_HAND && (
        <label>
          Variants
          <select value={variants} onChange={(e) => onVariants(Number(e.target.value))}>
            {[1, 2, 3, 4].map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </select>
        </label>
      )}
    </div>
  );
}

interface GalleryProps {
  projectId: string;
  versions: Asset[]; // every version of one slot
  label: string;
  onChanged: () => void;
  onError: (msg: string) => void;
  reviews?: Reviews;
}

// The active version large, the others small: click one to make it the hero.
export function SlotGallery({ projectId, versions, label, onChanged, onError, reviews = {} }: GalleryProps) {
  const sorted = [...versions].sort((a, b) => b.version - a.version);
  const active = sorted.find((a) => a.is_active) ?? sorted[0];
  if (!active) return <div className="art-empty">{label}: nothing yet</div>;

  async function pick(a: Asset) {
    try {
      await api.activateAsset(projectId, a.id);
      onChanged();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <figure className="art-slot">
      <a href={api.assetUrl(projectId, active.id)} target="_blank" rel="noreferrer">
        <img src={api.assetUrl(projectId, active.id)} alt={`${label}, version ${active.version}`} />
      </a>
      <figcaption>
        <span>
          {label} · v{active.version}
          {active.is_active ? "" : " (none picked)"}
        </span>
        <VerdictTag view={reviews[active.id]} />
        {active.stale && <span className="tag stale">out of date</span>}
        <span className="muted">{active.provider === "midjourney" ? "Midjourney" : active.model ?? active.provider}</span>
      </figcaption>
      {sorted.length > 1 && (
        <div className="art-versions" role="list" aria-label={`Other versions of ${label}`}>
          {sorted.map((a) => (
            <button
              key={a.id}
              role="listitem"
              className={a.id === active.id ? "on" : ""}
              title={a.id === active.id ? "In use" : `Use version ${a.version}`}
              onClick={() => a.id !== active.id && pick(a)}
            >
              <img src={api.assetUrl(projectId, a.id)} alt={`Version ${a.version}`} />
              {reviews[a.id] && !reviews[a.id].outdated && (
                <span className={`score v-${reviews[a.id].verdict}`} title={reviews[a.id].report.summary}>
                  {reviews[a.id].report.score}
                </span>
              )}
            </button>
          ))}
        </div>
      )}
    </figure>
  );
}

interface ByHandProps {
  projectId: string;
  target: PackTarget;
  onChanged: () => void;
  onError: (msg: string) => void;
}

// Copy a ready prompt into Midjourney (or anything), attach the references, upload the result.
export function ByHand({ projectId, target, onChanged, onError }: ByHandProps) {
  const [pack, setPack] = useState<PromptPack | null>(null);
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const [uploading, setUploading] = useState(false);

  async function toggle() {
    if (open) return setOpen(false);
    try {
      setPack(await api.promptPack(projectId, target));
      setOpen(true);
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    }
  }

  async function copy() {
    if (!pack) return;
    try {
      await navigator.clipboard.writeText(pack.midjourney);
    } catch {
      onError("The browser blocked copying: select the prompt and copy it by hand.");
      return;
    }
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  }

  async function upload(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file || !pack) return;
    const form = new FormData();
    form.append("file", file);
    form.append("kind", pack.kind);
    form.append("slot", pack.slot);
    if (pack.scene_id) form.append("scene_id", pack.scene_id);
    if (pack.shot_id) form.append("shot_id", pack.shot_id);
    form.append("inputs", pack.refs.map((r) => r.asset_id).join(","));
    form.append("prompt", pack.midjourney);
    form.append("provider", "midjourney");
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
    <div className="by-hand">
      <button className="small" onClick={toggle} aria-expanded={open}>
        {open ? "Hide prompt" : target.corrections?.length ? "Corrected prompt for Midjourney" : "Prompt for Midjourney"}
      </button>
      {open && pack && (
        <div className="by-hand-body">
          {target.corrections && target.corrections.length > 0 && (
            <p className="muted small">The prompt now asks for: {target.corrections.join("; ")}.</p>
          )}
          {pack.hints.length > 0 && (
            <ul className="hints">
              {pack.hints.map((h) => (
                <li key={h}>{h}</li>
              ))}
            </ul>
          )}
          <textarea readOnly rows={4} value={pack.midjourney} onFocus={(e) => e.target.select()} aria-label="Midjourney prompt" />
          <div className="editor-actions">
            <button className="small primary" onClick={copy}>
              {copied ? "Copied" : "Copy prompt"}
            </button>
            <label className="file-button small">
              {uploading ? "Uploading…" : "Upload the result"}
              <input type="file" accept="image/*" onChange={upload} disabled={uploading} />
            </label>
          </div>
          {pack.refs.length > 0 && (
            <>
              <p className="muted small">Attach these in Midjourney (download, then drag into the prompt bar):</p>
              <ul className="refs">
                {pack.refs.map((r) => (
                  <li key={r.asset_id}>
                    <a href={api.assetUrl(projectId, r.asset_id)} download>
                      <img src={api.assetUrl(projectId, r.asset_id)} alt={r.label} />
                    </a>
                    <span>
                      <strong>{ROLE_HELP[r.role].label}</strong>
                      <span className="muted"> {r.label}</span>
                      <span className="muted small">{ROLE_HELP[r.role].hint}</span>
                    </span>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}
    </div>
  );
}

const ROLE_HELP: Record<string, { label: string; hint: string }> = {
  composition: { label: "Composition", hint: "as the image prompt: keeps the framing and staging" },
  character: { label: "Character", hint: "as an omni / character reference: keeps the face" },
  location: { label: "Location", hint: "as an image prompt: keeps the set" },
  style: { label: "Style", hint: "as a style reference: keeps the look" },
};
