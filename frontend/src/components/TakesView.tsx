import { ChangeEvent, useEffect, useState } from "react";

import { api, Asset, JobRequest, label, money, Shot, TakePack } from "../api";
import { ReviewCard, Reviews, VerdictTag } from "./review";
import SyncCompare, { Clip } from "./SyncCompare";

interface Props {
  projectId: string;
  shot: Shot;
  assets: Asset[];
  onSubmit: (req: JobRequest) => void;
  onChanged: () => void;
  onError: (msg: string) => void;
  reviews: Reviews;
  onReviewed: () => void;
}

const KINDS: Record<string, string> = {
  dialogue: "dialogue close-up", controlled_move: "controlled camera move", action: "action shot",
  landscape: "landscape", insert: "insert or detail", general: "general shot",
};
const ROLES: Record<string, string> = {
  first_frame: "as the start frame", last_frame: "as the end frame", blockout: "to copy its movement and timing",
  depth: "for tools with depth control", character: "as a character reference",
};
const BY_HAND = "by-hand";

// The shot's video takes: make them, compare them with the blockout, approve one.
export default function TakesView({ projectId, shot, assets, onSubmit, onChanged, onError, reviews, onReviewed }: Props) {
  const mine = assets.filter((a) => a.shot_id === shot.id);
  const takes = mine.filter((a) => a.kind === "video_take").sort((a, b) => b.version - a.version);
  const active = takes.find((a) => a.is_active) ?? takes[0];
  const blockout = mine.find((a) => a.kind === "blockout_video" && a.is_active);
  const review = active && reviews[active.id];
  const corrections = review && review.verdict !== "pass" && !review.outdated ? review.corrections.slice(0, 8) : [];
  const [pack, setPack] = useState<TakePack | null>(null);
  const [choice, setChoice] = useState<string | null>(null);
  const [count, setCount] = useState(1);
  const [other, setOther] = useState<string | null>(null);
  // Anything that can change the prompt, the references or which models can run.
  const inputs = mine.filter((a) => a.is_active && a.kind !== "video_take").map((a) => a.id + a.stale).join();
  const fixes = corrections.join("|");

  useEffect(() => {
    let live = true;
    api
      .takePack(projectId, shot.id, corrections)
      .then((p) => live && setPack(p))
      .catch((e) => live && onError(e.message));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId, shot.id, JSON.stringify(shot.spec), shot.duration_s, inputs, fixes]);

  const suggestions = pack?.suggestions ?? [];
  const best = suggestions.find((s) => s.ready && s.provider !== "mock-video");
  const provider = choice ?? best?.provider ?? BY_HAND;
  const picked = suggestions.find((s) => s.provider === provider);
  const clipOf = (a: Asset, name: string): Clip => ({ id: a.id, label: name, url: api.assetUrl(projectId, a.id), offset: Number(a.meta.head_s ?? 0) });
  const against = takes.find((t) => t.id === other) ?? (blockout && other !== "none" ? blockout : undefined);

  async function run(fn: () => Promise<unknown>) {
    try {
      await fn();
      onChanged();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <div className="keyframes takes" onClick={(e) => e.stopPropagation()}>
      <div className="blockout-head">
        <strong className="small">VIDEO TAKES</strong>
        {pack && <span className="muted small">{KINDS[pack.shot_kind] ?? pack.shot_kind}</span>}
      </div>

      {active && (
        <>
          {against && against.id !== active.id ? (
            <SyncCompare left={clipOf(against, against.kind === "video_take" ? `Take v${against.version}` : "Blockout")} right={clipOf(active, `Take v${active.version}`)} length={shot.duration_s} />
          ) : (
            <video key={active.id} className="blockout-video" src={api.assetUrl(projectId, active.id)} controls playsInline />
          )}
          <div className="take-facts small">
            <strong>v{active.version}</strong>
            {Boolean(active.meta.approved) && <span className="tag">approved</span>}
            {active.stale && <span className="tag stale">out of date</span>}
            <VerdictTag view={review} />
            <span className="muted">
              {active.model ?? active.provider}
              {active.meta.duration_s ? ` · ${Number(active.meta.duration_s).toFixed(1)}s` : ""}
              {Number(active.meta.tail_s) > 0.05 ? ` with ${Number(active.meta.tail_s).toFixed(1)}s to trim` : ""}
              {active.cost_usd ? ` · ${money(active.cost_usd)}` : ""}
              {active.meta.after_refusal ? ` · the first try was refused, so it used ${active.meta.after_refusal === "another model" ? "another model" : "a plainer prompt"}` : ""}
            </span>
          </div>
          <div className="editor-actions">
            <button className={active.meta.approved ? "small" : "small primary"} onClick={() => run(() => api.approveTake(projectId, active.id, !active.meta.approved))}>
              {active.meta.approved ? "Approved · undo" : "Approve this take"}
            </button>
            <label className="small muted inline-label">
              Compare with
              <select value={against?.id ?? "none"} onChange={(e) => setOther(e.target.value)}>
                <option value="none">Nothing</option>
                {blockout && <option value={blockout.id}>Blockout</option>}
                {takes.filter((t) => t.id !== active.id).map((t) => (
                  <option key={t.id} value={t.id}>
                    Take v{t.version}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {(shot.spec.dialogue?.length ?? 0) > 0 && <LipSync projectId={projectId} take={active} assets={mine} onSubmit={onSubmit} onChanged={onChanged} onError={onError} />}
          {takes.length > 1 && (
            <div className="take-strip" role="list" aria-label="Takes">
              {takes.map((t) => (
                <button key={t.id} role="listitem" className={t.id === active.id ? "on" : ""} title={t.id === active.id ? "In use" : `Use take ${t.version}`} onClick={() => t.id !== active.id && run(() => api.activateAsset(projectId, t.id))}>
                  <video src={`${api.assetUrl(projectId, t.id)}#t=0.1`} muted playsInline preload="metadata" />
                  <span>
                    v{t.version}
                    {t.meta.approved ? " ✓" : ""}
                  </span>
                </button>
              ))}
            </div>
          )}
          {review && <ReviewCard projectId={projectId} asset={active} view={review} onChanged={onReviewed} onError={onError} />}
        </>
      )}

      {pack && (
        <>
          <div className="art-controls">
            <label>
              Make a take with
              <select value={provider} onChange={(e) => setChoice(e.target.value)}>
                <option value={BY_HAND}>Any app, by hand (copy prompt, upload)</option>
                {suggestions.map((s) => (
                  <option key={s.provider} value={s.provider} disabled={!s.ready}>
                    {s.name}
                    {s.estimate_usd ? ` · ${money(s.estimate_usd)}` : ""}
                    {s.problem ? ` (${s.problem})` : ""}
                  </option>
                ))}
              </select>
            </label>
            {provider !== BY_HAND && (
              <label>
                Takes
                <select value={count} onChange={(e) => setCount(Number(e.target.value))}>
                  {[1, 2, 3, 4].map((n) => (
                    <option key={n}>{n}</option>
                  ))}
                </select>
              </label>
            )}
          </div>
          <p className="muted small">
            Suggested for this shot: {suggestions.filter((s) => s.mode && s.provider !== "mock-video").slice(0, 2).map((s) => `${s.name.replace(" (fal.ai)", "")} (${s.reason})`).join(", then ") || "add a keyframe first"}.
          </p>
          {pack.hints.length > 0 && (
            <ul className="hints">
              {pack.hints.map((h) => (
                <li key={h}>{h}</li>
              ))}
            </ul>
          )}
          {provider === BY_HAND ? (
            <TakeByHand projectId={projectId} pack={pack} corrections={corrections} onChanged={onChanged} onError={onError} />
          ) : (
            <div className="editor-actions">
              <button className="small" disabled={!picked?.ready} onClick={() => onSubmit({ kind: "takes.generate", shot_id: shot.id, params: { provider, takes: count, corrections } })}>
                Make {count === 1 ? "a take" : `${count} takes`}
                {picked?.estimate_usd ? ` (about ${money(picked.estimate_usd * count)})` : ""}
              </button>
              {picked?.mode && <span className="muted small">{label(picked.mode)}</span>}
            </div>
          )}
        </>
      )}
    </div>
  );
}

// Copy the motion prompt, download the frames, make the clip anywhere, upload it.
function TakeByHand({ projectId, pack, corrections, onChanged, onError }: { projectId: string; pack: TakePack; corrections: string[]; onChanged: () => void; onError: (msg: string) => void }) {
  const [copied, setCopied] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [tool, setTool] = useState("");
  const hasFrame = pack.refs.some((r) => r.role === "first_frame");
  const prompt = hasFrame ? pack.prompt : pack.full_prompt;

  async function copy() {
    try {
      await navigator.clipboard.writeText(prompt);
    } catch {
      return onError("The browser blocked copying: select the prompt and copy it by hand.");
    }
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  }

  async function upload(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    form.append("kind", "video_take");
    form.append("shot_id", pack.shot_id);
    form.append("inputs", pack.refs.filter((r) => r.role === "first_frame" || r.role === "last_frame").map((r) => r.asset_id).join(","));
    form.append("prompt", prompt);
    if (tool.trim()) form.append("model", tool.trim());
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
      {corrections.length > 0 && <p className="muted small">The prompt now asks for: {corrections.join("; ")}.</p>}
      <textarea readOnly rows={4} value={prompt} onFocus={(e) => e.target.select()} aria-label="Motion prompt" />
      <p className="muted small">
        Make at least {pack.make_s.toFixed(0)} seconds: the shot runs {pack.shot_s.toFixed(1)}s and the rest is room to trim.
      </p>
      <div className="editor-actions">
        <button className="small primary" onClick={copy}>
          {copied ? "Copied" : "Copy prompt"}
        </button>
        <input className="tool" value={tool} onChange={(e) => setTool(e.target.value)} placeholder="Made with…" aria-label="What you made the take with" />
        <label className="file-button small">
          {uploading ? "Uploading…" : "Upload the take"}
          <input type="file" accept="video/*" onChange={upload} disabled={uploading} />
        </label>
      </div>
      {pack.refs.length > 0 && (
        <ul className="take-refs small">
          {pack.refs.map((r) => (
            <li key={r.asset_id}>
              <a href={api.assetUrl(projectId, r.asset_id)} download>
                {r.label}
              </a>
              <span className="muted"> {ROLES[r.role]}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// Match the mouth to the line: with a model, or by hand in another app.
function LipSync({ projectId, take, assets, onSubmit, onChanged, onError }: { projectId: string; take: Asset; assets: Asset[]; onSubmit: (req: JobRequest) => void; onChanged: () => void; onError: (msg: string) => void }) {
  const voice = assets.find((a) => a.kind === "dialogue_audio" && a.slot === "final" && a.is_active);
  const any = voice ?? assets.find((a) => a.kind === "dialogue_audio" && a.is_active);

  async function upload(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    form.append("kind", "video_take");
    form.append("from_take", take.id);
    if (voice) form.append("inputs", voice.id);
    try {
      await api.uploadAsset(projectId, form);
      onChanged();
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    }
  }

  return (
    <details className="lipsync small">
      <summary>Lip-sync{take.meta.lipsync_of ? ": this take is synced" : ""}</summary>
      {!any ? (
        <p className="muted">Read or upload this shot's lines first.</p>
      ) : (
        <>
          <p className="muted">
            By hand: download the take and its sound, sync them in any app, and upload the result. {voice ? "" : "Only the scratch reading exists so far; a final recording gives a better result."}
          </p>
          <div className="editor-actions">
            <a className="button small" href={api.assetUrl(projectId, take.id)} download={`take_v${take.version}.mp4`}>
              Take
            </a>
            <a className="button small" href={api.takeSoundUrl(projectId, take.id)} download>
              Its sound
            </a>
            <label className="file-button small">
              Upload synced take
              <input type="file" accept="video/*" onChange={upload} />
            </label>
            <button className="small" disabled={!voice} title={voice ? "Sync Lipsync 2 on fal.ai (needs its key in Settings)" : "Needs a final recording"} onClick={() => onSubmit({ kind: "takes.lipsync", shot_id: take.shot_id ?? undefined, params: { asset_id: take.id } })}>
              Sync it for me
            </button>
          </div>
        </>
      )}
    </details>
  );
}
