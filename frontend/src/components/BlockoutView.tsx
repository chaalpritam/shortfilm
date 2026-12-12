import { useState } from "react";

import { api, Asset, JobRequest, Shot } from "../api";

interface Props {
  projectId: string;
  shot: Shot;
  assets: Asset[];
  blender: { ready: boolean; problem: string | null };
  locked: boolean;
  onSubmit: (req: JobRequest) => void;
  onChanged: () => void;
  onError: (msg: string) => void;
}

const PASSES: { slot: string; label: string; hint: string }[] = [
  { slot: "beauty", label: "Shot", hint: "The blockout as the camera sees it" },
  { slot: "depth", label: "Depth", hint: "Near is white, far is black: guides composition and camera" },
  { slot: "normal", label: "Normals", hint: "Surface directions: guides shape and lighting" },
  { slot: "mask", label: "Masks", hint: "One flat colour per character: keeps identities apart" },
  { slot: "edges", label: "Edges", hint: "Outlines for edge (Canny) control" },
  { slot: "pose", label: "Pose", hint: "OpenPose skeletons for pose control" },
];

// The shot's blockout: the rendered passes, what the camera is doing, and the Blender round trip.
export default function BlockoutView({ projectId, shot, assets, blender, locked, onSubmit, onChanged, onError }: Props) {
  const [pass, setPass] = useState("beauty");
  const [opening, setOpening] = useState(false);
  const active = assets.filter((a) => a.shot_id === shot.id && a.is_active);
  const blend = active.find((a) => a.kind === "blockout_scene");
  const clips: Record<string, Asset | undefined> = { beauty: active.find((a) => a.kind === "blockout_video") };
  for (const a of active) if (a.kind === "control_pass") clips[a.slot] = a;
  const shown = clips[pass] ?? clips.beauty;
  const notes = (clips.beauty?.meta.notes as string[] | undefined) ?? [];
  const edited = Boolean(blend?.meta.edited_in_blender);
  const passesStale = Object.values(clips).some((c) => c?.stale);
  const specStale = Boolean(blend?.stale);

  async function openBlender() {
    setOpening(true);
    try {
      await api.openInBlender(projectId, shot.id);
      onChanged();
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setOpening(false);
    }
  }

  const render = () => onSubmit({ kind: "blockout.render", shot_id: shot.id, params: {} });
  const rerender = () => onSubmit({ kind: "blockout.rerender", shot_id: shot.id, params: {} });

  return (
    <div className="blockout" onClick={(e) => e.stopPropagation()}>
      <div className="blockout-head">
        <h4>Blockout</h4>
        {blend && (
          <span className="muted small">
            v{blend.version}
            {edited ? " · edited in Blender" : ""}
          </span>
        )}
        {specStale && <span className="tag stale" title="The shot changed since this blockout was built">out of date</span>}
        {!specStale && passesStale && <span className="tag stale" title="The .blend changed since these passes were rendered">needs re-render</span>}
        <span className="spacer" />
        {!blender.ready && <span className="bad small">{blender.problem ?? "Blender not available"}</span>}
      </div>

      {shown ? (
        <div className="blockout-body">
          <div className="pass-tabs" role="tablist">
            {PASSES.filter((p) => clips[p.slot]).map((p) => (
              <button key={p.slot} role="tab" aria-selected={pass === p.slot} className={`small ${pass === p.slot ? "on" : ""}`} title={p.hint} onClick={() => setPass(p.slot)}>
                {p.label}
              </button>
            ))}
          </div>
          <video key={shown.id} className="blockout-video" src={api.assetUrl(projectId, shown.id)} controls muted loop autoPlay playsInline />
          {notes.length > 0 && (
            <ul className="blockout-notes small">
              {notes.map((n, i) => (
                <li key={i}>{n}</li>
              ))}
            </ul>
          )}
        </div>
      ) : (
        <p className="muted small">No blockout yet. Rendering stages this shot in Blender from the shot list: free, and about half a minute per shot.</p>
      )}

      <div className="editor-actions">
        <button className={shown ? "small" : "small primary"} disabled={!blender.ready} onClick={render} title={edited ? "Rebuilds from the shot list; your Blender edit stays as an older version" : undefined}>
          {shown ? "Rebuild from shot list" : "Render blockout"}
        </button>
        {blend && (
          <>
            <button className="small" disabled={!blender.ready || opening || locked} onClick={openBlender} title="Opens a copy in Blender. Save there, then re-render.">
              {opening ? "Opening…" : "Open in Blender"}
            </button>
            <button className={`small ${passesStale && !specStale ? "primary" : ""}`} disabled={!blender.ready} onClick={rerender} title="Render the passes again from the .blend, including your edits">
              Re-render from .blend
            </button>
          </>
        )}
      </div>
    </div>
  );
}
