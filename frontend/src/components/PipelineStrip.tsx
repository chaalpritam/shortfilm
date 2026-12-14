import { Asset } from "../api";

// The pipeline at a glance: how much there is at each stage, and what is out of date.
const STAGES: { label: string; phase: string; kinds: string[] }[] = [
  { label: "Script & breakdown", phase: "1", kinds: ["script", "shot_list"] },
  { label: "Storyboard & audio", phase: "1.5", kinds: ["storyboard", "dialogue_audio", "animatic"] },
  { label: "Blockout", phase: "2", kinds: ["blockout_video", "control_pass"] },
  { label: "Look & keyframes", phase: "3", kinds: ["reference_character", "reference_location", "look_frame", "keyframe"] },
  { label: "Video takes", phase: "4", kinds: ["video_take"] },
  { label: "Sound", phase: "6", kinds: ["music", "sfx"] },
  { label: "Film", phase: "5", kinds: ["final_cut"] },
];

export default function PipelineStrip({ assets }: { assets: Asset[] }) {
  return (
    <ol className="pipeline">
      {STAGES.map((s) => {
        const items = assets.filter((a) => s.kinds.includes(a.kind));
        const stale = items.filter((a) => a.stale && a.is_active).length;
        return (
          <li key={s.label} className={items.length ? "has" : ""}>
            <span className="phase">Phase {s.phase}</span>
            <strong>{s.label}</strong>
            <span className="muted small">
              {items.length ? `${items.length} version${items.length === 1 ? "" : "s"}` : "Nothing yet"}
              {stale ? <span className="stale-tag"> · {stale} stale</span> : null}
            </span>
          </li>
        );
      })}
    </ol>
  );
}
