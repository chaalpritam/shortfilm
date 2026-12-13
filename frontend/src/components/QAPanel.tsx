import { Asset, JobRequest, ProviderInfo, Scene, Shot } from "../api";
import { CriticPick, Reviews, usePrice, VerdictTag } from "./review";

interface Props {
  projectId: string;
  scenes: Scene[];
  shots: Record<string, Shot[]>;
  assets: Asset[];
  reviews: Reviews;
  providers: ProviderInfo[];
  critic: string;
  onCritic: (id: string) => void;
  onSubmit: (req: JobRequest) => void;
  onSelectShot: (id: string) => void;
}

// The film's picked keyframes and takes: how many pass, and which need work.
export default function QAPanel({ projectId, scenes, shots, assets, reviews, providers, critic, onCritic, onSubmit, onSelectShot }: Props) {
  const order = new Map(scenes.flatMap((sc) => (shots[sc.id] ?? []).map((s) => [s.id, { label: `${sc.index + 1}.${s.index + 1}`, at: sc.index * 1000 + s.index }] as const)));
  const picks = assets
    .filter((a) => a.is_active && !a.stale && a.shot_id && order.has(a.shot_id) && (a.kind === "keyframe" || a.kind === "video_take"))
    .sort((a, b) => order.get(a.shot_id!)!.at - order.get(b.shot_id!)!.at);
  const current = (a: Asset) => {
    const view = reviews[a.id];
    return view && !view.outdated ? view : undefined;
  };
  const unchecked = picks.filter((a) => {
    const view = current(a);
    return !view || (critic !== "measured" && view.report.provider !== critic);
  });
  const passed = picks.filter((a) => current(a)?.verdict === "pass").length;
  const open = picks.filter((a) => current(a) && current(a)!.verdict !== "pass");
  const request: JobRequest = { kind: "qa.review", params: { provider: critic } };
  const price = usePrice(projectId, unchecked.length ? request : null, unchecked.map((a) => a.id).join());

  return (
    <section className="card">
      <h2>Quality check</h2>
      {picks.length === 0 ? (
        <p className="muted small">Pick keyframes for your shots, then check them here.</p>
      ) : (
        <>
          <p className="muted small">
            {passed} of {picks.length} picked picture{picks.length === 1 ? "" : "s"} passed.
          </p>
          <div className="stack">
            <div className="art-controls">
              <CriticPick providers={providers} value={critic} onChange={onCritic} />
            </div>
            <button disabled={unchecked.length === 0} onClick={() => onSubmit(request)}>
              {unchecked.length === 0 ? "Everything is checked" : `Check ${unchecked.length} picture${unchecked.length === 1 ? "" : "s"}${price}`}
            </button>
          </div>
          {open.length > 0 && (
            <ul className="issue-list qa-open">
              {open.map((a) => (
                <li key={a.id} className={current(a)!.verdict === "fail" ? "sev-error" : "sev-warning"}>
                  <button className="issue" onClick={() => onSelectShot(a.shot_id!)}>
                    <span className="issue-where">{order.get(a.shot_id!)!.label}</span>
                    <span>
                      {a.kind === "video_take" ? "Take" : a.slot === "last" ? "Last frame" : "First frame"} <VerdictTag view={current(a)} />
                      <br />
                      {current(a)!.report.summary}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}
