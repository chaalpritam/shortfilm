"""Phase 3 jobs: look frames, character and location kits, and keyframes.

Every image comes from a prompt pack (``prompts.build_pack``), so an API provider and the
Midjourney copy-paste flow describe a shot the same way. Variants are saved as versions of the
same slot; the first version becomes active and later ones wait for the user to pick a hero.
"""

from typing import Any

from sqlmodel import select

from shortfilm.assets import inputs_of
from shortfilm.jobs.context import JobContext
from shortfilm.jobs.registry import job_handler
from shortfilm.lookdev.prompts import (
    CHARACTER_VIEWS,
    LOCATION_VIEWS,
    LOOK_FRAMES,
    PackError,
    PromptPack,
    Target,
    build_pack,
)
from shortfilm.models import Asset, AssetKind, BibleEntry, Project, Scene, Shot, Stage
from shortfilm.providers import registry
from shortfilm.providers.base import ImageMode, ImageProvider, ImageRequest, ProviderError
from shortfilm.providers.jobs import _secrets_for, frame_size

MOVING = {"push_in", "pull_out", "dolly", "truck", "pan", "tilt", "crane", "steadicam", "zoom"}


def _provider(params: dict[str, Any], session, project: Project, stage: Stage) -> ImageProvider:
    provider_id = params.get("provider") or registry.resolve(session, stage, project, None)
    provider = registry.adapter(provider_id or "")
    if not isinstance(provider, ImageProvider):
        raise ProviderError(
            f"{provider_id or 'No provider'} cannot generate images here. For Midjourney, copy the "
            "prompt from the shot and upload the result."
        )
    if problem := provider.problem():
        raise ProviderError(problem)
    return provider


def _has_active(session, project_id: str, pack: PromptPack) -> bool:
    stmt = select(Asset.id).where(
        Asset.project_id == project_id, Asset.kind == pack.kind, Asset.slot == pack.slot,
        Asset.scene_id == pack.scene_id, Asset.shot_id == pack.shot_id, Asset.is_active,
    )  # fmt: skip
    return session.exec(stmt).first() is not None


async def _generate(ctx: JobContext, provider: ImageProvider, targets: list[Target], variants: int,
                    secrets: dict[str, str]) -> list[str]:  # fmt: skip
    ids: list[str] = []
    for n, target in enumerate(targets):
        with ctx.session() as s:
            project = s.get(Project, ctx.project_id)
            try:
                pack = build_pack(s, ctx.storage, project, target)
            except PackError as exc:
                raise ProviderError(str(exc)) from exc
            first = not _has_active(s, ctx.project_id, pack)
            paths = {r.asset_id: ctx.storage.resolve(ctx.project_id, s.get(Asset, r.asset_id).path)
                     for r in pack.refs}  # fmt: skip
            width, height = frame_size(project.aspect_ratio, project.quality_mode)
            quality = project.quality_mode
        ctx.progress(
            n / len(targets), f"{pack.title}: {variants} variant(s) with {provider.info.name}"
        )
        composition = next((r for r in pack.refs if r.role == "composition"), None)
        others = [paths[r.asset_id] for r in pack.refs if r.role != "composition"]
        req = ImageRequest(
            prompt=pack.prompt, negative_prompt=pack.negative,
            mode=ImageMode.reference_images if others else ImageMode.text_to_image,
            reference_images=others,
            control_image=paths[composition.asset_id] if composition else None,
            control_type="composition" if composition else None,
            width=width, height=height, count=variants, quality=quality,
        )  # fmt: skip
        files = await provider.generate(req, ctx, secrets)
        for i, f in enumerate(files):
            if f.cost_usd:
                ctx.record_cost(provider.info.id, f.cost_usd, model=f.model, description=pack.title)
            asset = ctx.add_asset(
                pack.kind, f.path, slot=pack.slot, scene_id=pack.scene_id, shot_id=pack.shot_id,
                inputs=[r.asset_id for r in pack.refs], activate=first and i == 0,
                mime_type=f.mime_type, provider=provider.info.id, model=f.model,
                prompt=pack.prompt, seed=f.seed, cost_usd=f.cost_usd,
                params={"target": target.model_dump(), "negative": pack.negative},
                meta={"refs": [r.model_dump() for r in pack.refs]},
            )  # fmt: skip
            ids.append(asset.id)
    return ids


def _estimate(params: dict, project: Project, session, stage: Stage, count: int) -> float:
    try:
        provider = _provider(params, session, project, stage)
    except ProviderError:
        return 0.0
    width, height = frame_size(project.aspect_ratio, project.quality_mode)
    one = provider.estimate(ImageRequest(prompt="", width=width, height=height,
                                         count=int(params.get("variants", 2))))  # fmt: skip
    return one * count


def lookdev_targets(session, project_id: str, params: dict) -> list[Target]:
    """Explicit ``targets``, or a whole kit: ``kit`` = look | characters | locations | all."""
    if params.get("targets"):
        return [Target.model_validate(t) for t in params["targets"]]
    kit = params.get("kit", "all")
    entries = list(session.exec(select(BibleEntry).where(BibleEntry.project_id == project_id)))
    targets: list[Target] = []
    if kit in ("look", "all"):
        targets += [Target(target="look", index=i) for i in range(LOOK_FRAMES)]
    if kit in ("characters", "all"):
        targets += [Target(target="character", entry_id=e.id, view=v)
                    for e in entries if e.kind == "character" for v in CHARACTER_VIEWS]  # fmt: skip
    if kit in ("locations", "all"):
        targets += [Target(target="location", entry_id=e.id, view=v)
                    for e in entries if e.kind == "location" for v in LOCATION_VIEWS]  # fmt: skip
    return targets


def keyframe_targets(
    session, ctx_scene_id, ctx_shot_id, project_id: str, params: dict
) -> list[Target]:
    shot_ids = set(params.get("shot_ids") or ([ctx_shot_id] if ctx_shot_id else []))
    scene_id = params.get("scene_id") or ctx_scene_id
    with_last = params.get("last_frames", True)
    only_missing = params.get("only_missing", not shot_ids)
    targets = []
    scenes = session.exec(select(Scene).where(Scene.project_id == project_id).order_by(Scene.index))
    for scene in scenes:
        if scene_id and scene.id != scene_id and not shot_ids:
            continue
        for shot in session.exec(
            select(Shot).where(Shot.scene_id == scene.id).order_by(Shot.index)
        ):
            if shot_ids and shot.id not in shot_ids:
                continue
            frames = ["first"]
            if with_last and (shot.spec or {}).get("camera_move") in MOVING:
                frames.append("last")
            if params.get("frames"):  # e.g. ["last"]: just that frame
                frames = [f for f in frames if f in params["frames"]]
            for frame in frames:
                if only_missing:
                    current = session.exec(select(Asset).where(
                        Asset.shot_id == shot.id, Asset.kind == "keyframe", Asset.slot == frame,
                        Asset.is_active)).first()  # fmt: skip
                    if current and not current.stale:
                        continue
                targets.append(Target(target="keyframe", shot_id=shot.id, frame=frame))
    return targets


@job_handler(
    "lookdev.generate",
    title="Look development",
    description="Look frames, character turnaround sheets and faces, location views.",
    estimate=lambda params, project, session: _estimate(
        params, project, session, Stage.lookdev, len(lookdev_targets(session, project.id, params))
    ),
    stage=Stage.lookdev,
)
async def generate_lookdev(ctx: JobContext, params: dict) -> dict:
    with ctx.session() as s:
        project = s.get(Project, ctx.project_id)
        provider = _provider(params, s, project, Stage.lookdev)
        targets = lookdev_targets(s, ctx.project_id, params)
    if not targets:
        ctx.progress(1.0, "Nothing to make: add characters or locations to the Bible")
        return {"images": 0}
    ids = await _generate(
        ctx, provider, targets, int(params.get("variants", 2)), _secrets_for(ctx, provider)
    )
    return {"images": len(ids), "asset_ids": ids}


@job_handler(
    "keyframes.generate",
    title="Keyframes",
    description="First (and, for moving shots, last) frames per shot, composed from the blockout.",
    estimate=lambda params, project, session: _estimate(
        params,
        project,
        session,
        Stage.keyframes,
        len(
            keyframe_targets(
                session, params.get("scene_id"), params.get("shot_id"), project.id, params
            )
        ),
    ),
    stage=Stage.keyframes,
)
async def generate_keyframes(ctx: JobContext, params: dict) -> dict:
    with ctx.session() as s:
        project = s.get(Project, ctx.project_id)
        provider = _provider(params, s, project, Stage.keyframes)
        targets = keyframe_targets(s, ctx.scene_id, ctx.shot_id, ctx.project_id, params)
    if not targets:
        ctx.progress(1.0, "Every shot already has up-to-date keyframes")
        return {"images": 0}
    ids = await _generate(
        ctx, provider, targets, int(params.get("variants", 2)), _secrets_for(ctx, provider)
    )
    return {"images": len(ids), "asset_ids": ids}


EDITABLE = {AssetKind.keyframe, AssetKind.look_frame, AssetKind.reference_character,
            AssetKind.reference_location, AssetKind.storyboard}  # fmt: skip


def _edit_estimate(params: dict, project: Project, session) -> float:
    provider = registry.adapter(params.get("provider") or "")
    if not isinstance(provider, ImageProvider):
        return 0.0
    count = int(params.get("variants", 1))
    return provider.estimate(ImageRequest(prompt="", count=count, quality=project.quality_mode))


@job_handler(
    "image.edit",
    title="Change one thing",
    description="Ask for one change to a picture you like and keep the rest of it.",
    estimate=_edit_estimate,
    stage=Stage.keyframes,
)
async def edit_image(ctx: JobContext, params: dict) -> dict:
    change = str(params.get("change") or "").strip()
    if not change:
        raise ProviderError("Say what to change")
    with ctx.session() as s:
        project = s.get(Project, ctx.project_id)
        source = s.get(Asset, params.get("asset_id") or "")
        if source is None or source.project_id != ctx.project_id or not source.path:
            raise ProviderError("Picture not found")
        if source.kind not in EDITABLE:
            raise ProviderError("Only pictures can be changed this way")
        inputs = [a.id for a in inputs_of(s, source.id)]
    provider = registry.adapter(params["provider"])
    if not isinstance(provider, ImageProvider) or ImageMode.edit not in provider.info.modes:
        raise ProviderError(f"{params['provider']} cannot edit pictures")
    ctx.progress(0.1, f"Changing it with {provider.info.name}")
    prompt = f"{change.rstrip('.')}. Keep everything else in the picture exactly the same."
    width, height = frame_size(project.aspect_ratio, project.quality_mode)
    request = ImageRequest(
        prompt=prompt, mode=ImageMode.edit, quality=project.quality_mode, width=width, height=height,
        reference_images=[ctx.storage.resolve(ctx.project_id, source.path)],
        count=min(max(int(params.get("variants", 1)), 1), 4),
    )  # fmt: skip
    ids = []
    for f in await provider.generate(request, ctx, _secrets_for(ctx, provider)):
        if f.cost_usd:
            ctx.record_cost(provider.info.id, f.cost_usd, model=f.model, description="Edit")
        # The new version replaces the old one's place, so it depends on what the old one was
        # made from, not on the old one itself (which would make it stale once picked).
        asset = ctx.add_asset(
            source.kind, f.path, slot=source.slot, scene_id=source.scene_id, shot_id=source.shot_id,
            inputs=inputs, activate=False, mime_type=f.mime_type, provider=provider.info.id,
            model=f.model, prompt=prompt, seed=f.seed, cost_usd=f.cost_usd,
            meta={"edited_from": source.id, "edited_from_version": source.version},
        )  # fmt: skip
        ids.append(asset.id)
    return {"asset_ids": ids}
