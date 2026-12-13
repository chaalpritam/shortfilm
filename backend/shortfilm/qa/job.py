"""Phase 3.5 jobs.

- ``qa.review``: review keyframes and video takes: named ones, a shot's, a scene's or the film's.
- ``keyframes.refine``: make, review and remake a keyframe with the critic's fixes until one
  passes, within a number of rounds and a budget per frame.
"""

from itertools import groupby
from typing import Any

from sqlmodel import Session, select

from shortfilm.assets import set_active
from shortfilm.jobs.context import JobContext
from shortfilm.jobs.registry import job_handler
from shortfilm.lookdev import job as lookdev
from shortfilm.lookdev.prompts import Target
from shortfilm.models import Asset, AssetKind, Project, QAReport, Scene, Shot, Stage
from shortfilm.providers import registry
from shortfilm.providers.base import ImageProvider, ProviderError
from shortfilm.providers.jobs import _secrets_for
from shortfilm.qa.critic import Critic
from shortfilm.qa.report import Check, corrections
from shortfilm.qa.review import (
    REVIEWABLE,
    Subject,
    effective_verdict,
    is_outdated,
    latest_reports,
    prepare,
    review,
)

MAX_ROUNDS = 5
DEFAULT_FRAME_BUDGET = 1.0  # USD per frame being refined


def _critic(provider_id: str | None, session: Session, project: Project) -> Critic:
    provider_id = provider_id or registry.resolve(session, Stage.qa, project, None)
    critic = registry.adapter(provider_id or "")
    if not isinstance(critic, Critic):
        raise ProviderError(f"{provider_id or 'No provider'} cannot review pictures")
    if problem := critic.problem():
        raise ProviderError(problem)
    return critic


def _is_current(session: Session, report: QAReport | None, critic: Critic) -> bool:
    """Reviewed already, by this critic or a better one, and nothing has changed since."""
    return (
        report is not None
        and (report.provider == critic.info.id or critic.info.id == "measured")
        and not is_outdated(session, report)
    )


def review_targets(
    session: Session, project_id: str, params: dict[str, Any], critic: Critic,
    scene_id: str | None = None, shot_id: str | None = None,
) -> list[Asset]:  # fmt: skip
    """Assets to review, in story order, variants of one frame together.

    A shot means all its variants (you are choosing); a scene or the film means the picks.
    """
    ids = params.get("asset_ids")
    scene_id, shot_id = params.get("scene_id") or scene_id, params.get("shot_id") or shot_id
    stmt = (
        select(Asset)
        .join(Shot, Shot.id == Asset.shot_id)
        .join(Scene, Scene.id == Shot.scene_id)
        .where(Asset.project_id == project_id, Asset.kind.in_(REVIEWABLE), Asset.path.is_not(None))
        .order_by(Scene.index, Shot.index, Asset.kind, Asset.slot, Asset.version)
    )
    if ids:
        return list(session.exec(stmt.where(Asset.id.in_(ids))))
    stmt = stmt.where(Asset.stale == False)
    if shot_id:
        stmt = stmt.where(Asset.shot_id == shot_id)
    elif scene_id:
        stmt = stmt.where(Asset.scene_id == scene_id)
    if not params.get("all_variants", bool(shot_id)):
        stmt = stmt.where(Asset.is_active)
    assets = list(session.exec(stmt))
    if params.get("only_missing", True):
        reports = latest_reports(session, project_id)
        assets = [a for a in assets if not _is_current(session, reports.get(a.id), critic)]
    return assets


def _estimate_review(params: dict, project: Project, session: Session) -> float:
    try:
        critic = _critic(params.get("provider"), session, project)
    except ProviderError:
        return 0.0
    assets = review_targets(session, project.id, params, critic)
    return sum(critic.estimate(prepare(session, None, project, a).request) for a in assets)


async def _review_all(ctx: JobContext, critic: Critic, asset_ids: list[str],
                      secrets: dict[str, str], base: float = 0.0, span: float = 1.0
                      ) -> list[QAReport]:  # fmt: skip
    with ctx.session() as s:
        project = s.get(Project, ctx.project_id)
        subjects: list[tuple[Subject, tuple]] = []
        for asset_id in asset_ids:
            asset = s.get(Asset, asset_id)
            subjects.append((prepare(s, ctx.storage, project, asset),
                             (asset.shot_id, asset.kind, asset.slot)))  # fmt: skip
    reports = []
    for _, group in groupby(subjects, key=lambda pair: pair[1]):
        same = [subject for subject, _ in group]
        for subject in same:
            ctx.progress(base + span * len(reports) / len(subjects),
                         f"Checking {subject.request.title} ({len(reports) + 1} of {len(subjects)})")  # fmt: skip
            reports.append(
                await review(ctx, critic, subject, secrets, reuse_references=len(same) > 1)
            )
    return reports


@job_handler(
    "qa.review",
    title="Quality check",
    description="Review keyframes and takes: technical, composition, identity, continuity…",
    estimate=_estimate_review,
    stage=Stage.qa,
)
async def review_assets(ctx: JobContext, params: dict) -> dict:
    with ctx.session() as s:
        critic = _critic(params.get("provider"), s, s.get(Project, ctx.project_id))
        ids = [a.id for a in review_targets(s, ctx.project_id, params, critic,
                                            ctx.scene_id, ctx.shot_id)]  # fmt: skip
    if not ids:
        ctx.progress(1.0, "Nothing new to check")
        return {"reviewed": 0}
    reports = await _review_all(ctx, critic, ids, _secrets_for(ctx, critic))
    counts = {v: sum(r.verdict == v for r in reports) for v in ("pass", "warn", "fail")}
    ctx.progress(1.0, f"{counts['pass']} passed, {counts['warn']} to look at, "
                      f"{counts['fail']} to remake")  # fmt: skip
    return {"reviewed": len(reports), **counts}


# ---------- make it again until it passes ----------


def _limits(params: dict[str, Any]) -> tuple[int, int, float]:
    rounds = min(max(int(params.get("max_rounds", 2)), 1), MAX_ROUNDS)
    variants = min(max(int(params.get("variants", 2)), 1), 4)
    budget = params.get("frame_budget_usd")
    return rounds, variants, max(float(DEFAULT_FRAME_BUDGET if budget is None else budget), 0.0)


def _refine_targets(session: Session, project_id: str, params: dict, scene_id: str | None,
                    shot_id: str | None) -> list[Target]:  # fmt: skip
    return lookdev.keyframe_targets(
        session, scene_id, shot_id, project_id, {**params, "only_missing": False}
    )


def _round_cost(session: Session, project: Project, maker: ImageProvider, critic: Critic,
                target: Target, variants: int) -> float:  # fmt: skip
    """What one more attempt at this frame would cost."""
    make = lookdev._estimate({"provider": maker.info.id, "variants": variants}, project, session,
                             Stage.keyframes, 1)  # fmt: skip
    shot = session.get(Shot, target.shot_id)
    stand_in = Asset(project_id=project.id, shot_id=shot.id, scene_id=shot.scene_id,
                     kind=AssetKind.keyframe, slot=target.frame, path="not-made-yet")  # fmt: skip
    return make + variants * critic.estimate(prepare(session, None, project, stand_in).request)


def _estimate_refine(params: dict, project: Project, session: Session) -> float:
    """The most it can spend: every frame using all its rounds, or its budget if that is less."""
    try:
        maker = lookdev._provider(params, session, project, Stage.keyframes)
        critic = _critic(params.get("critic"), session, project)
    except ProviderError:
        return 0.0
    rounds, variants, budget = _limits(params)
    targets = _refine_targets(
        session, project.id, params, params.get("scene_id"), params.get("shot_id")
    )
    return sum(
        min(budget, rounds * _round_cost(session, project, maker, critic, t, variants))
        for t in targets
    )


def _best(reports: list[QAReport]) -> QAReport | None:
    order = {"pass": 2, "warn": 1, "fail": 0}
    usable = [r for r in reports if r.decision != "rejected"]
    return max(usable, key=lambda r: (order[effective_verdict(r)], r.score), default=None)


@job_handler(
    "keyframes.refine",
    title="Refine keyframes",
    description="Make, check and remake each keyframe with the critic's fixes until one passes.",
    estimate=_estimate_refine,
    stage=Stage.keyframes,
)
async def refine_keyframes(ctx: JobContext, params: dict) -> dict:
    rounds, variants, budget = _limits(params)
    with ctx.session() as s:
        project = s.get(Project, ctx.project_id)
        maker = lookdev._provider(params, s, project, Stage.keyframes)
        critic = _critic(params.get("critic"), s, project)
        targets = _refine_targets(s, ctx.project_id, params, ctx.scene_id, ctx.shot_id)
    maker_keys, critic_keys = _secrets_for(ctx, maker), _secrets_for(ctx, critic)
    if not targets:
        ctx.progress(1.0, "No shots to refine")
        return {"frames": []}

    frames = []
    for n, target in enumerate(targets):
        frames.append(
            await _refine_one(ctx, target, maker, critic, maker_keys, critic_keys, rounds, variants,
                              budget, n / len(targets))
        )  # fmt: skip
    passed = sum(f["outcome"] == "passed" for f in frames)
    ctx.progress(1.0, f"{passed} of {len(frames)} passed" + (
        "" if passed == len(frames) else "; the rest need your eye"
    ))  # fmt: skip
    return {"frames": frames, "passed": passed}


async def _refine_one(ctx: JobContext, target: Target, maker: ImageProvider, critic: Critic,
                      maker_keys: dict, critic_keys: dict, rounds: int, variants: int,
                      budget: float, base: float) -> dict:  # fmt: skip
    """Start from the variants there already are, then remake with fixes while it's affordable."""
    with ctx.session() as s:
        existing = list(s.exec(select(Asset).where(
            Asset.shot_id == target.shot_id, Asset.kind == AssetKind.keyframe,
            Asset.slot == target.frame, Asset.stale == False, Asset.path.is_not(None),
        ).order_by(Asset.version.desc()).limit(4)))  # fmt: skip
        had_pick = any(a.is_active for a in existing)
        reports = latest_reports(s, ctx.project_id)
        known = [reports[a.id] for a in existing if _is_current(s, reports.get(a.id), critic)]
        unseen = [a.id for a in existing if a.id not in {r.asset_id for r in known}]
        project = s.get(Project, ctx.project_id)
        round_cost = _round_cost(s, project, maker, critic, target, variants)
        check_cost = sum(critic.estimate(prepare(s, None, project, s.get(Asset, i)).request)
                         for i in unseen)  # fmt: skip

    spent, made, outcome = 0.0, 0, "rounds"
    if unseen and check_cost <= budget:
        fresh = await _review_all(ctx, critic, unseen, critic_keys, base, 0)
        spent += sum(r.cost_usd for r in fresh)
        known += fresh
    while True:
        best = _best(known)
        if best and effective_verdict(best) == "pass":
            outcome = "passed"
            break
        if made >= rounds:
            break
        if spent + round_cost > budget:
            outcome = "budget"
            break
        fixes = corrections([Check.model_validate(c) for c in best.checks]) if best else []
        attempt = target.model_copy(update={"corrections": [f[:400] for f in fixes[:8]]})
        ids = await lookdev._generate(ctx, maker, [attempt], variants, maker_keys)
        made += 1
        with ctx.session() as s:
            spent += sum(s.get(Asset, i).cost_usd for i in ids)
        fresh = await _review_all(ctx, critic, ids, critic_keys, base, 0)
        spent += sum(r.cost_usd for r in fresh)
        known += fresh

    # A pass becomes the pick. Otherwise only fill an empty slot: never swap out the user's
    # choice for another picture that isn't right either.
    if best and (outcome == "passed" or not had_pick):
        with ctx.session() as s:
            asset = s.get(Asset, best.asset_id)
            if not asset.is_active:
                asset = set_active(s, asset)
                ctx.bus.publish({"type": "asset", "project_id": ctx.project_id,
                                 "asset": asset.model_dump(mode="json")})  # fmt: skip
    return {
        "shot_id": target.shot_id, "frame": target.frame, "outcome": outcome, "rounds": made,
        "asset_id": best.asset_id if best else None, "score": best.score if best else None,
        "spent_usd": round(spent, 4),
    }  # fmt: skip
