import { useEffect, useState } from "react";

import { api, Asset, JobRequest, money, ProviderInfo, QAView } from "../api";

// Shared Phase 3.5 pieces: the verdict badge, one review in full, the critic picker, live prices.

export type Reviews = Record<string, QAView>; // asset id → newest review

const VERDICT: Record<QAView["verdict"], { text: string; tag: string }> = {
  pass: { text: "passed", tag: "" },
  warn: { text: "look again", tag: "stale" },
  fail: { text: "remake", tag: "bad" },
};

const CHECKS: Record<string, string> = {
  technical: "Technical", composition: "Composition", identity: "Same person", continuity: "Continuity",
  story: "Plays the shot", artifacts: "Artifacts", style: "Look",
};

export const critics = (providers: ProviderInfo[]) => providers.filter((p) => p.type === "vision" && p.implemented);

export function VerdictTag({ view }: { view: QAView | undefined }) {
  if (!view) return null;
  const { text, tag } = VERDICT[view.verdict];
  const decided = view.report.decision ? `you ${view.report.decision} it` : `${view.report.score}/100`;
  return (
    <span className={`tag ${view.outdated ? "muted-tag" : tag}`} title={view.outdated ? "Something it was compared with has changed" : undefined}>
      {text} · {decided}
      {view.outdated ? " · out of date" : ""}
    </span>
  );
}

export function CriticPick({ providers, value, onChange }: { providers: ProviderInfo[]; value: string; onChange: (id: string) => void }) {
  return (
    <label>
      Check with
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {critics(providers).map((p) => (
          <option key={p.id} value={p.id} disabled={Boolean(p.problem)}>
            {p.name}
          </option>
        ))}
      </select>
    </label>
  );
}

// What a job would cost, refreshed whenever the request (or `version`) changes. Null = don't ask.
export function usePrice(projectId: string, req: JobRequest | null, version: unknown = 0): string {
  const [usd, setUsd] = useState(0);
  const key = req ? JSON.stringify(req) : "";
  useEffect(() => {
    if (!key) return setUsd(0);
    let live = true;
    api
      .estimateJob(projectId, JSON.parse(key))
      .then((r) => live && setUsd(r.estimate_usd))
      .catch(() => live && setUsd(0));
    return () => {
      live = false;
    };
  }, [projectId, key, version]);
  return usd > 0 ? ` (up to ${money(Math.max(usd, 0.01))})` : "";
}

interface CardProps {
  projectId: string;
  asset: Asset;
  view: QAView;
  onChanged: () => void;
  onError: (msg: string) => void;
}

// One review: the verdict, what is wrong, and the user's own call.
export function ReviewCard({ projectId, asset, view, onChanged, onError }: CardProps) {
  const { report } = view;

  async function decide(decision: "accepted" | "rejected") {
    try {
      await api.decideReview(projectId, report.id, report.decision === decision ? null : decision);
      onChanged();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <div className="review">
      <div className="review-head">
        <VerdictTag view={view} />
        <span className="muted small">
          v{asset.version} · {report.provider === "measured" ? "measured only, faces not judged" : (report.model ?? report.provider)}
        </span>
      </div>
      {report.summary && <p className="small">{report.summary}</p>}
      <ul className="checks">
        {report.checks.map((c) => (
          <li key={c.name} className={`v-${c.verdict}`}>
            <span className="check-name">{CHECKS[c.name] ?? c.name}</span>
            <span className="check-score">{c.score}</span>
            {c.problem && c.problem !== report.summary && <span className="check-problem">{c.problem}</span>}
          </li>
        ))}
      </ul>
      <div className="editor-actions">
        <button className="small" aria-pressed={report.decision === "accepted"} onClick={() => decide("accepted")}>
          {report.decision === "accepted" ? "Accepted · undo" : "Accept"}
        </button>
        <button className="small" aria-pressed={report.decision === "rejected"} onClick={() => decide("rejected")}>
          {report.decision === "rejected" ? "Rejected · undo" : "Reject"}
        </button>
      </div>
    </div>
  );
}
