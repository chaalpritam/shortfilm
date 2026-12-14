"""Music and effects for the film: generated, synthesised offline, or uploaded.

Each sound is an asset with its own slot (``meta.name`` is what the user sees), so the library
holds many at once. Placing one in the film is a ``SoundCue`` (see ``shortfilm.edit``).
"""

import asyncio
from typing import Any

from sqlmodel import Session

from shortfilm.audio.job import probe_duration
from shortfilm.audio.sound_providers import SoundKind, SoundProvider
from shortfilm.jobs.context import JobContext
from shortfilm.jobs.registry import job_handler
from shortfilm.models import AssetKind, Project, SoundCue, Stage, new_id
from shortfilm.providers import registry
from shortfilm.providers.base import ProviderError
from shortfilm.providers.jobs import _secrets_for


def _kind(params: dict[str, Any]) -> SoundKind:
    kind = params.get("kind", "sfx")
    if kind not in ("sfx", "music"):
        raise ProviderError("Sounds are sfx or music")
    return kind


def _length(params: dict[str, Any]) -> float:
    return min(max(float(params.get("duration_s") or 8), 0.5), 600)


def _estimate(params: dict, project: Project, session: Session) -> float:
    provider = registry.adapter(params.get("provider") or "")
    return (
        provider.estimate(_kind(params), _length(params))
        if isinstance(provider, SoundProvider)
        else 0.0
    )


@job_handler(
    "sound.generate",
    title="Make a sound",
    description="An effect, a background or a piece of music, from a description.",
    estimate=_estimate,
    stage=Stage.sound,
)
async def generate_sound(ctx: JobContext, params: dict) -> dict:
    """``place`` puts the sound in the film as well: ``{"shot_id", "at_s", "loop", "gain_db"}``."""
    kind, prompt = _kind(params), str(params.get("prompt") or "").strip()
    if not prompt:
        raise ProviderError("Describe the sound")
    provider = registry.adapter(params["provider"])
    if not isinstance(provider, SoundProvider):
        raise ProviderError(f"{params['provider']} cannot make sounds")
    loop = bool(params.get("loop"))
    ctx.progress(0.1, f"Making “{prompt[:40]}” with {provider.info.name}")
    made = await provider.generate(
        kind, prompt, _length(params), loop, ctx, _secrets_for(ctx, provider)
    )
    if made.cost_usd:
        ctx.record_cost(
            provider.info.id, made.cost_usd, model=made.model, description=f"Sound: {prompt[:60]}"
        )
    length = await asyncio.to_thread(probe_duration, made.path)
    name = str(params.get("name") or "").strip() or (
        made.model if provider.info.id == "ambience" else prompt[:60])  # fmt: skip
    asset = ctx.add_asset(
        AssetKind.music if kind == "music" else AssetKind.sfx, made.path, slot=f"sound-{new_id()}",
        scene_id=None, shot_id=None, mime_type=made.mime_type, provider=provider.info.id,
        model=made.model, prompt=prompt, cost_usd=made.cost_usd,
        meta={"name": name, "duration_s": round(length, 3), "loop": loop},
    )  # fmt: skip
    if place := params.get("place"):
        with ctx.session() as s:
            s.add(SoundCue(project_id=ctx.project_id, asset_id=asset.id, shot_id=place.get("shot_id"),
                           at_s=float(place.get("at_s") or 0), loop=bool(place.get("loop", loop)),
                           gain_db=float(place.get("gain_db") or 0), fade_s=0.3 if loop else 0.0))  # fmt: skip
            s.commit()
    return {"asset_id": asset.id}
