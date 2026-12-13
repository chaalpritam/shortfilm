import { useState } from "react";

import { Asset, JobRequest, ProviderInfo, Shot } from "../api";
import { BY_HAND, ByHand, imageProviders, ProviderPick, SlotGallery } from "./art";

interface Props {
  projectId: string;
  shot: Shot;
  assets: Asset[];
  providers: ProviderInfo[];
  onSubmit: (req: JobRequest) => void;
  onChanged: () => void;
  onError: (msg: string) => void;
}

const MOVING = new Set(["push_in", "pull_out", "dolly", "truck", "pan", "tilt", "crane", "steadicam", "zoom"]);

// The shot's keyframes: first frame, and a last frame when the camera moves. Pick the hero.
export default function KeyframesView({ projectId, shot, assets, providers, onSubmit, onChanged, onError }: Props) {
  const options = imageProviders(providers, "keyframes");
  const [provider, setProvider] = useState(options.find((p) => !p.problem && p.id !== "mock-image")?.id ?? BY_HAND);
  const [variants, setVariants] = useState(2);
  const frames: ("first" | "last")[] = MOVING.has(shot.spec.camera_move ?? "") ? ["first", "last"] : ["first"];
  const mine = assets.filter((a) => a.shot_id === shot.id && a.kind === "keyframe");
  const hasBlockout = assets.some((a) => a.shot_id === shot.id && a.kind === "blockout_video" && a.is_active);

  return (
    <div className="keyframes" onClick={(e) => e.stopPropagation()}>
      <div className="blockout-head">
        <strong className="small">KEYFRAMES</strong>
        {!hasBlockout && <span className="muted small">Render the blockout first to lock the composition.</span>}
      </div>
      <ProviderPick providers={options} value={provider} onChange={setProvider} variants={variants} onVariants={setVariants} />
      <div className="art-grid">
        {frames.map((frame) => {
          const versions = mine.filter((a) => a.slot === frame);
          return (
            <div className="art-cell" key={frame}>
              <SlotGallery projectId={projectId} versions={versions} label={frame === "first" ? "First frame" : "Last frame"} onChanged={onChanged} onError={onError} />
              {provider === BY_HAND ? (
                <ByHand projectId={projectId} target={{ target: "keyframe", shot_id: shot.id, frame }} onChanged={onChanged} onError={onError} />
              ) : (
                <button
                  className="small"
                  onClick={() =>
                    onSubmit({
                      kind: "keyframes.generate",
                      shot_id: shot.id,
                      params: { provider, variants, last_frames: frame === "last" || frames.length > 1, only_missing: false, frames: [frame] },
                    })
                  }
                >
                  {versions.length ? "More variants" : "Generate"}
                </button>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
