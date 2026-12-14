import { useState } from "react";

import { Asset, JobRequest, ProviderInfo, Shot } from "../api";
import { BY_HAND, ByHand, imageProviders, ProviderPick, SlotGallery } from "./art";
import { CriticPick, ReviewCard, Reviews, usePrice } from "./review";

interface Props {
  projectId: string;
  shot: Shot;
  assets: Asset[];
  providers: ProviderInfo[];
  onSubmit: (req: JobRequest) => void;
  onChanged: () => void;
  onError: (msg: string) => void;
  reviews: Reviews;
  critic: string;
  onCritic: (id: string) => void;
  onReviewed: () => void;
}

const MOVING = new Set(["push_in", "pull_out", "dolly", "truck", "pan", "tilt", "crane", "steadicam", "zoom"]);

// The shot's keyframes: first frame, and a last frame when the camera moves. Pick the hero.
export default function KeyframesView({ projectId, shot, assets, providers, onSubmit, onChanged, onError, reviews, critic, onCritic, onReviewed }: Props) {
  const options = imageProviders(providers, "keyframes");
  const [provider, setProvider] = useState(options.find((p) => !p.problem && p.id !== "mock-image")?.id ?? BY_HAND);
  const [variants, setVariants] = useState(2);
  const frames: ("first" | "last")[] = MOVING.has(shot.spec.camera_move ?? "") ? ["first", "last"] : ["first"];
  const mine = assets.filter((a) => a.shot_id === shot.id && a.kind === "keyframe");
  const checkable = assets.filter((a) => a.shot_id === shot.id && !a.stale && (a.kind === "keyframe" || a.kind === "video_take"));
  const unchecked = checkable.filter((a) => {
    const view = reviews[a.id];
    return !view || view.outdated || (critic !== "measured" && view.report.provider !== critic);
  });
  const check: JobRequest = { kind: "qa.review", shot_id: shot.id, params: { provider: critic } };
  const checkPrice = usePrice(projectId, unchecked.length ? check : null, unchecked.map((a) => a.id).join());
  const refine = (frame: "first" | "last"): JobRequest => ({
    kind: "keyframes.refine",
    shot_id: shot.id,
    params: { provider, critic, variants, frames: [frame] },
  });
  const refinePrice = usePrice(projectId, provider === BY_HAND ? null : refine(frames[0]));
  const canEdit = options.find((p) => p.id === provider)?.modes.includes("edit") && provider !== "mock-image";
  const hasBlockout = assets.some((a) => a.shot_id === shot.id && a.kind === "blockout_video" && a.is_active);

  return (
    <div className="keyframes" onClick={(e) => e.stopPropagation()}>
      <div className="blockout-head">
        <strong className="small">KEYFRAMES</strong>
        {!hasBlockout && <span className="muted small">Render the blockout first to lock the composition.</span>}
      </div>
      {checkable.length > 0 && (
        <div className="art-controls check-controls">
          <CriticPick providers={providers} value={critic} onChange={onCritic} />
          <button className="small" disabled={unchecked.length === 0} onClick={() => onSubmit(check)}>
            {unchecked.length === 0 ? "All checked" : `Check ${unchecked.length} version${unchecked.length === 1 ? "" : "s"}${checkPrice}`}
          </button>
        </div>
      )}
      <ProviderPick providers={options} value={provider} onChange={setProvider} variants={variants} onVariants={setVariants} />
      <div className="art-grid">
        {frames.map((frame) => {
          const versions = mine.filter((a) => a.slot === frame);
          const active = versions.find((a) => a.is_active);
          const review = active && reviews[active.id];
          const corrections = review && review.verdict !== "pass" && !review.outdated ? review.corrections.slice(0, 8) : [];
          return (
            <div className="art-cell" key={frame}>
              <SlotGallery projectId={projectId} versions={versions} label={frame === "first" ? "First frame" : "Last frame"} onChanged={onChanged} onError={onError} reviews={reviews} />
              {active && review && <ReviewCard projectId={projectId} asset={active} view={review} onChanged={onReviewed} onError={onError} />}
              {active && canEdit && <ChangeOne onChange={(change) => onSubmit({ kind: "image.edit", shot_id: shot.id, params: { provider, asset_id: active.id, change } })} />}
              {provider === BY_HAND ? (
                <ByHand
                  key={corrections.join()}
                  projectId={projectId}
                  target={{ target: "keyframe", shot_id: shot.id, frame, corrections }} onChanged={onChanged} onError={onError} />
              ) : (
                <div className="editor-actions">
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
                  <button className="small" title="Make, check and remake with the critic's fixes until one passes (2 rounds, $1 per frame at most)" onClick={() => onSubmit(refine(frame))}>
                    Refine until it passes{refinePrice}
                  </button>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

// "Make her coat red": a new version of the picked frame with one thing changed.
function ChangeOne({ onChange }: { onChange: (change: string) => void }) {
  const [text, setText] = useState("");
  return (
    <form
      className="inline-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (!text.trim()) return;
        onChange(text.trim());
        setText("");
      }}
    >
      <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Change one thing, e.g. red coat" aria-label="Change one thing in this frame" />
      <button className="small" type="submit" disabled={!text.trim()}>
        Change
      </button>
    </form>
  );
}
