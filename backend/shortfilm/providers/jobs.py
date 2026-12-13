"""Generic generation jobs that run through the provider adapters.

``image.generate`` and ``video.generate`` are the building blocks later phases call with
prompts assembled from the shot spec, bible and continuity. New variants are saved as versions
but do not replace the active one, so the user picks. The first version of something becomes
active automatically.
"""

from pathlib import Path
from typing import Any

from sqlmodel import select

from shortfilm.jobs.context import JobContext
from shortfilm.jobs.registry import job_handler
from shortfilm.models import Asset, AssetKind, Project, QualityMode, Shot, Stage
from shortfilm.providers import registry
from shortfilm.providers.base import (
    ImageMode,
    ImageProvider,
    ImageRequest,
    ProviderError,
    VideoMode,
    VideoProvider,
    VideoRequest,
)

IMAGE_KIND_STAGE = {
    AssetKind.storyboard: Stage.storyboard,
    AssetKind.keyframe: Stage.keyframes,
    AssetKind.look_frame: Stage.lookdev,
    AssetKind.reference_character: Stage.lookdev,
    AssetKind.reference_location: Stage.lookdev,
}


def frame_size(aspect_ratio: str, quality: QualityMode) -> tuple[int, int]:
    """Pixel size for an aspect ratio like "16:9" or "2.39:1"; long side 1280 draft / 1920 final."""
    try:
        w, h = (float(x) for x in aspect_ratio.split(":"))
        ratio = w / h
    except (ValueError, ZeroDivisionError):
        ratio = 16 / 9
    long_side = 1920 if quality == QualityMode.final else 1280

    def even(x: float) -> int:
        return int(round(x / 2) * 2)

    return (
        (long_side, even(long_side / ratio)) if ratio >= 1 else (even(long_side * ratio), long_side)
    )


def image_stage(params: dict[str, Any]) -> Stage:
    return IMAGE_KIND_STAGE.get(AssetKind(params.get("kind", AssetKind.keyframe)), Stage.keyframes)


def _image_request(params: dict[str, Any], project: Project, **paths: Any) -> ImageRequest:
    width, height = frame_size(project.aspect_ratio, project.quality_mode)
    return ImageRequest(
        prompt=params.get("prompt", ""),
        negative_prompt=params.get("negative_prompt", ""),
        mode=params.get("mode", ImageMode.text_to_image),
        control_type=params.get("control_type"),
        width=params.get("width", width),
        height=params.get("height", height),
        count=params.get("count", 1),
        seed=params.get("seed"),
        quality=project.quality_mode,
        **paths,
    )


def _video_request(
    params: dict[str, Any], project: Project, shot: Shot | None = None, **paths: Any
) -> VideoRequest:
    width, height = frame_size(project.aspect_ratio, project.quality_mode)
    return VideoRequest(
        prompt=params.get("prompt", ""),
        mode=params.get("mode", VideoMode.image_to_video),
        duration_s=params.get("duration_s") or (shot.duration_s if shot else 4.0),
        fps=project.fps,
        width=params.get("width", width),
        height=params.get("height", height),
        seed=params.get("seed"),
        quality=project.quality_mode,
        **paths,
    )


def _estimate(params: dict[str, Any], project: Project, kind: str) -> float:
    provider = registry.adapter(params.get("provider", ""))
    if isinstance(provider, ImageProvider) and kind == "image":
        return provider.estimate(_image_request(params, project))
    if isinstance(provider, VideoProvider) and kind == "video":
        return provider.estimate(_video_request(params, project))
    return 0.0


def _asset_path(ctx: JobContext, asset_id: str | None) -> tuple[Path | None, list[str]]:
    if not asset_id:
        return None, []
    with ctx.session() as s:
        asset = s.get(Asset, asset_id)
    if asset is None or asset.project_id != ctx.project_id or not asset.path:
        raise ProviderError(f"Input asset {asset_id} not found or has no file")
    return ctx.storage.resolve(ctx.project_id, asset.path), [asset.id]


def _has_active(ctx: JobContext, kind: AssetKind, slot: str, scene_id, shot_id) -> bool:
    with ctx.session() as s:
        stmt = select(Asset.id).where(
            Asset.project_id == ctx.project_id,
            Asset.scene_id == scene_id,
            Asset.shot_id == shot_id,
            Asset.kind == kind,
            Asset.slot == slot,
            Asset.is_active,
        )
        return s.exec(stmt).first() is not None


def _secrets_for(ctx: JobContext, provider) -> dict[str, str]:
    store = ctx.secrets
    names = {*provider.info.secrets, *provider.info.optional_secrets}
    secrets = store.resolved(names) if store else {}
    if missing := provider.missing_secrets(secrets):
        raise ProviderError(f"Missing API key(s): {', '.join(missing)}")
    return secrets


def _save_outputs(ctx, files, *, kind, slot, inputs, prompt, params, provider_id) -> list[str]:
    activate_first = not _has_active(ctx, kind, slot, ctx.scene_id, ctx.shot_id)
    ids = []
    for i, f in enumerate(files):
        if f.cost_usd:
            ctx.record_cost(provider_id, f.cost_usd, model=f.model, description=f"{kind} {slot}")
        asset = ctx.add_asset(
            kind,
            f.path,
            slot=slot,
            inputs=inputs,
            activate=activate_first and i == 0,
            mime_type=f.mime_type,
            provider=provider_id,
            model=f.model,
            prompt=prompt,
            seed=f.seed,
            params=params,
            cost_usd=f.cost_usd,
        )
        ids.append(asset.id)
    return ids


@job_handler(
    "image.generate",
    title="Generate images",
    description="Storyboards, look frames, reference sheets or keyframes via the chosen provider.",
    estimate=lambda params, project, _session: _estimate(params, project, "image"),
    stage=image_stage,
)
async def generate_images(ctx: JobContext, params: dict) -> dict:
    kind = AssetKind(params.get("kind", AssetKind.keyframe))
    if kind not in IMAGE_KIND_STAGE:
        raise ProviderError(f"image.generate cannot make {kind} assets")
    provider = registry.adapter(params["provider"])
    if not isinstance(provider, ImageProvider):
        raise ProviderError(f"{params['provider']} is not an image provider")

    inputs: list[str] = []
    refs = []
    for ref_id in params.get("reference_asset_ids", []):
        path, ids = _asset_path(ctx, ref_id)
        refs.append(path)
        inputs += ids
    control, ids = _asset_path(ctx, params.get("control_asset_id"))
    inputs += ids

    req = _image_request(params, ctx.project(), reference_images=refs, control_image=control)
    ctx.progress(0.1, f"Generating {req.count} image(s) with {provider.info.name}")
    files = await provider.generate(req, ctx, _secrets_for(ctx, provider))
    ctx.progress(0.9, "Saving")
    ids = _save_outputs(
        ctx,
        files,
        kind=kind,
        slot=params.get("slot", "main"),
        inputs=inputs,
        prompt=req.prompt,
        params=params,
        provider_id=provider.info.id,
    )
    return {"asset_ids": ids}


@job_handler(
    "video.generate",
    title="Generate video take",
    description="One video take for a shot from keyframes and/or the blockout.",
    estimate=lambda params, project, _session: _estimate(params, project, "video"),
    stage=Stage.video,
)
async def generate_video(ctx: JobContext, params: dict) -> dict:
    provider = registry.adapter(params["provider"])
    if not isinstance(provider, VideoProvider):
        raise ProviderError(f"{params['provider']} is not a video provider")
    mode = VideoMode(params.get("mode", VideoMode.image_to_video))
    if mode not in provider.info.modes:
        raise ProviderError(f"{provider.info.name} does not support {mode}")

    first, a = _asset_path(ctx, params.get("first_frame_asset_id"))
    last, b = _asset_path(ctx, params.get("last_frame_asset_id"))
    control, c = _asset_path(ctx, params.get("control_asset_id"))
    shot = None
    if ctx.shot_id:
        with ctx.session() as s:
            shot = s.get(Shot, ctx.shot_id)
    req = _video_request(
        params,
        ctx.project(),
        shot,
        first_frame=first,
        last_frame=last,
        control_video=control,
    )
    if provider.info.max_duration_s and req.duration_s > provider.info.max_duration_s:
        raise ProviderError(
            f"{provider.info.name} is limited to {provider.info.max_duration_s}s per take"
        )
    ctx.progress(0.1, f"Generating {req.duration_s:.1f}s take with {provider.info.name}")
    files = await provider.generate(req, ctx, _secrets_for(ctx, provider))
    ctx.progress(0.9, "Saving")
    ids = _save_outputs(
        ctx,
        files,
        kind=AssetKind.video_take,
        slot=params.get("slot", "main"),
        inputs=a + b + c,
        prompt=req.prompt,
        params=params,
        provider_id=provider.info.id,
    )
    return {"asset_ids": ids}
