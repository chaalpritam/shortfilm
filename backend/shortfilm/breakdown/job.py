"""``script.breakdown``: scenes → shot lists, continuity and Bible notes.

Scenes are processed in script order so each one starts from the previous scene's end
continuity (wardrobe, props, injuries carry across cuts). Locked scenes, and scenes whose shots
already have generated assets, are never overwritten.
"""

import json
from typing import Any

from sqlmodel import Session, select

from shortfilm.breakdown.base import (
    BibleNote,
    BreakdownProvider,
    BreakdownRequest,
    scene_to_screenplay,
)
from shortfilm.breakdown.spec import Continuity, SceneBreakdown, ShotSpec, normalize_spec
from shortfilm.jobs.context import JobContext
from shortfilm.jobs.registry import job_handler
from shortfilm.models import (
    Asset,
    AssetKind,
    BibleEntry,
    BibleKind,
    Project,
    Scene,
    Shot,
    Stage,
)
from shortfilm.providers import registry
from shortfilm.providers.base import ProviderError
from shortfilm.script.importer import upsert_bible


def _scenes(session: Session, project_id: str) -> list[Scene]:
    return list(
        session.exec(select(Scene).where(Scene.project_id == project_id).order_by(Scene.index))
    )


def _bible(session: Session, project_id: str) -> list[BibleNote]:
    entries = session.exec(select(BibleEntry).where(BibleEntry.project_id == project_id))
    return [
        BibleNote(kind=e.kind, name=e.name, description=e.description, attributes=e.attributes)
        for e in entries
    ]


def _request(
    scene: Scene,
    count: int,
    bible: list[BibleNote],
    project: Project,
    prev: Continuity | None,
    prev_heading: str,
    style_notes: str,
) -> BreakdownRequest:
    return BreakdownRequest(
        heading=scene.heading,
        int_ext=scene.int_ext,
        location=scene.location,
        time_of_day=scene.time_of_day,
        scene_index=scene.index,
        scene_count=count,
        scene_text=scene_to_screenplay(scene.heading, scene.elements or []),
        elements=scene.elements or [],
        characters=scene.characters or [],
        bible=bible,
        previous_continuity=prev,
        previous_heading=prev_heading,
        aspect_ratio=project.aspect_ratio,
        style_notes=style_notes,
    )


def _end_continuity(session: Session, scene: Scene) -> Continuity | None:
    last = session.exec(
        select(Shot).where(Shot.scene_id == scene.id).order_by(Shot.index.desc())
    ).first()
    if last and isinstance(last.spec.get("continuity"), dict):
        return Continuity.model_validate(last.spec["continuity"])
    return None


def _targets(params: dict[str, Any], scenes: list[Scene]) -> set[str]:
    wanted = params.get("scene_ids")
    return set(wanted) if wanted else {s.id for s in scenes}


def _provider(params: dict[str, Any]) -> BreakdownProvider:
    provider = registry.adapter(params.get("provider", ""))
    if not isinstance(provider, BreakdownProvider):
        raise ProviderError(f"{params.get('provider')} cannot break down scenes")
    return provider


def estimate_breakdown(params: dict, project: Project, session: Session) -> float:
    provider = registry.adapter(params.get("provider", ""))
    if not isinstance(provider, BreakdownProvider):
        return 0.0
    scenes = _scenes(session, project.id)
    targets = _targets(params, scenes)
    bible = _bible(session, project.id)
    reqs = [
        _request(s, len(scenes), bible, project, None, "", params.get("style_notes", ""))
        for s in scenes
        if s.id in targets and not s.locked
    ]
    return provider.estimate(reqs)


def _skip_reason(session: Session, scene: Scene, replace: bool) -> str | None:
    if scene.locked:
        return "locked"
    shot_ids = list(session.exec(select(Shot.id).where(Shot.scene_id == scene.id)))
    if shot_ids and not replace:
        return "already has shots"
    if shot_ids and session.exec(select(Asset.id).where(Asset.shot_id.in_(shot_ids))).first():
        return "shots already have generated assets"
    return None


def save_breakdown(
    ctx: JobContext, scene_id: str, result: SceneBreakdown, provider_id: str, model, cost: float
) -> list[Shot]:
    specs = [normalize_spec(s) for s in result.shots]
    with ctx.session() as s:
        scene = s.get(Scene, scene_id)
        for shot in s.exec(select(Shot).where(Shot.scene_id == scene_id)):
            s.delete(shot)
        s.flush()
        shots = []
        for i, spec in enumerate(specs):
            shot = Shot(
                scene_id=scene_id, index=i, spec=spec.model_dump(), duration_s=spec.duration_s
            )
            s.add(shot)
            shots.append(shot)
        if result.synopsis:
            scene.synopsis = result.synopsis
        s.add(scene)
        for c in result.characters:
            attrs = {"wardrobe": c.wardrobe} if c.wardrobe else {}
            upsert_bible(
                s, ctx.project_id, BibleKind.character, c.name.strip().upper(), c.description, attrs
            )
        for loc in result.locations:
            upsert_bible(
                s, ctx.project_id, BibleKind.location, loc.name.strip().upper(), loc.description, {}
            )
        for prop in result.props:
            upsert_bible(s, ctx.project_id, BibleKind.prop, prop.name.strip(), prop.description, {})
        s.commit()
        for shot in shots:
            s.refresh(shot)
        script_asset_id = scene.script_asset_id

    out = ctx.workdir / f"shot_list_{scene_id}.json"
    out.write_text(json.dumps(result.model_dump(), indent=2))
    ctx.add_asset(
        AssetKind.shot_list,
        out,
        scene_id=scene_id,
        shot_id=None,
        inputs=[script_asset_id] if script_asset_id else [],
        mime_type="application/json",
        provider=provider_id,
        model=model,
        cost_usd=cost,
    )
    return shots


@job_handler(
    "script.breakdown",
    title="Break down scenes into shots",
    description="Shot list, blocking, eyelines and continuity per scene; fills the Bible.",
    estimate=estimate_breakdown,
    stage=Stage.breakdown,
)
async def run_breakdown(ctx: JobContext, params: dict) -> dict:
    provider = _provider(params)
    store = ctx.secrets
    names = {*provider.info.secrets, *provider.info.optional_secrets}
    secrets = store.resolved(names) if store else {}
    replace = bool(params.get("replace_shots", False))
    style = params.get("style_notes", "")

    with ctx.session() as s:
        project = s.get(Project, ctx.project_id)
        scenes = _scenes(s, ctx.project_id)
        targets = _targets(params, scenes)
    if not scenes:
        raise ProviderError("No scenes to break down; import a script first")

    report = []
    prev: Continuity | None = None
    prev_heading = ""
    todo = [sc for sc in scenes if sc.id in targets]
    done = 0
    for scene in scenes:
        if scene.id not in targets:
            with ctx.session() as s:
                prev = _end_continuity(s, scene) or prev
            prev_heading = scene.heading
            continue
        with ctx.session() as s:
            reason = _skip_reason(s, scene, replace)
            bible = _bible(s, ctx.project_id)
        label = f"Scene {scene.index + 1}"
        if reason:
            report.append({"scene_id": scene.id, "skipped": reason})
            with ctx.session() as s:
                prev = _end_continuity(s, scene) or prev
        else:
            ctx.progress(done / len(todo), f"{label}: breaking down with {provider.info.name}")
            req = _request(scene, len(scenes), bible, project, prev, prev_heading, style)
            result = await provider.breakdown_scene(req, ctx, secrets)
            if result.cost_usd:
                ctx.record_cost(
                    provider.info.id, result.cost_usd, model=result.model, description=label
                )
            shots = save_breakdown(
                ctx, scene.id, result.breakdown, provider.info.id, result.model, result.cost_usd
            )
            report.append({"scene_id": scene.id, "shots": len(shots)})
            if shots:
                prev = ShotSpec.model_validate(shots[-1].spec).continuity
        prev_heading = scene.heading
        done += 1
    return {"scenes": report}
