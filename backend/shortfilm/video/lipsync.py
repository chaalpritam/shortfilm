"""``takes.lipsync``: redraw the mouth in a finished take to match the recorded line.

The result is a new version of the take with the same handles, so the edit treats it the same
way. By hand: download the take and its sound track (``take_sound``: the line, starting where
the shot starts in the file), sync them in any tool, and upload the result from that take.
"""

import asyncio
from pathlib import Path

from sqlmodel import Session, select

from shortfilm.assets import inputs_of
from shortfilm.audio.job import probe_duration
from shortfilm.blockout.passes import _ffmpeg
from shortfilm.jobs.context import JobContext
from shortfilm.jobs.registry import job_handler
from shortfilm.models import Asset, AssetKind, Project, Scene, Shot, Stage
from shortfilm.providers import registry
from shortfilm.providers.base import ProviderError
from shortfilm.providers.fal import SyncLipsyncProvider
from shortfilm.providers.jobs import _secrets_for

KEEP = ("head_s", "tail_s", "mode", "shot_kind", "shot_spec_hash")


def carried(take: Asset) -> dict:
    """What a version made from this take has in common with it."""
    return {k: v for k, v in (take.meta or {}).items() if k in KEEP}


def voice_of(session: Session, shot_id: str, *, scratch: bool = False) -> Asset | None:
    """The finished recording of a shot's lines, or (if asked) the scratch reading."""
    for slot in ("final", "main") if scratch else ("final",):
        found = session.exec(select(Asset).where(
            Asset.shot_id == shot_id, Asset.kind == AssetKind.dialogue_audio, Asset.slot == slot,
            Asset.is_active, Asset.path.is_not(None))).first()  # fmt: skip
        if found:
            return found
    return None


def take_sound(take: Path, voice: Path, head_s: float, out: Path) -> Path:
    """The line as a track exactly as long as the take, starting where the shot does."""
    length = probe_duration(take)
    _ffmpeg(["-i", str(voice), "-af", f"aresample=48000,adelay={round(head_s * 1000)}:all=1,apad",
             "-t", f"{length:.3f}", "-c:a", "pcm_s16le", str(out)])  # fmt: skip
    return out


def _work(session: Session, project_id: str, params: dict, scene_id: str | None,
          shot_id: str | None) -> list[tuple[Asset, Asset]]:  # fmt: skip
    """(take, voice) pairs. One named take, or every take in use that isn't synced yet."""
    scratch = bool(params.get("allow_scratch"))
    if asset_id := params.get("asset_id"):
        take = session.get(Asset, asset_id)
        if take is None or take.project_id != project_id or take.kind != AssetKind.video_take:
            raise ProviderError("Take not found")
        voice = voice_of(session, take.shot_id, scratch=scratch) if take.shot_id else None
        if voice is None:
            raise ProviderError("Record or upload this shot's final dialogue first")
        return [(take, voice)]
    shot_id, scene_id = params.get("shot_id") or shot_id, params.get("scene_id") or scene_id
    stmt = (
        select(Asset).join(Shot, Shot.id == Asset.shot_id).join(Scene, Scene.id == Shot.scene_id)
        .where(Asset.project_id == project_id, Asset.kind == AssetKind.video_take, Asset.is_active)
        .order_by(Scene.index, Shot.index)
    )  # fmt: skip
    if shot_id:
        stmt = stmt.where(Asset.shot_id == shot_id)
    elif scene_id:
        stmt = stmt.where(Asset.scene_id == scene_id)
    out = []
    for take in session.exec(stmt):
        voice = voice_of(session, take.shot_id, scratch=scratch)
        if voice and (take.meta or {}).get("lipsync_voice") != voice.id:
            out.append((take, voice))
    return out


def _estimate(params: dict, project: Project, session: Session) -> float:
    provider = registry.adapter(params.get("provider") or "")
    if not isinstance(provider, SyncLipsyncProvider):
        return 0.0
    try:
        work = _work(session, project.id, params, None, None)
    except ProviderError:
        return 0.0
    return sum(provider.estimate(float((t.meta or {}).get("duration_s") or 5), project.quality_mode)
               for t, _ in work)  # fmt: skip


@job_handler(
    "takes.lipsync",
    title="Lip-sync",
    description="Match the mouth in a take to the shot's final dialogue.",
    estimate=_estimate,
    stage=Stage.lipsync,
)
async def sync_takes(ctx: JobContext, params: dict) -> dict:
    provider = registry.adapter(params["provider"])
    if not isinstance(provider, SyncLipsyncProvider):
        raise ProviderError(f"{params['provider']} cannot sync lips")
    secrets = _secrets_for(ctx, provider)
    with ctx.session() as s:
        quality = s.get(Project, ctx.project_id).quality_mode
        work = [(take, voice, [a.id for a in inputs_of(s, take.id)])
                for take, voice in _work(s, ctx.project_id, params, ctx.scene_id, ctx.shot_id)]  # fmt: skip
    if not work:
        ctx.progress(1.0, "Nothing to sync: it needs a take in use and final dialogue")
        return {"takes": 0, "asset_ids": []}
    ids = []
    for n, (take, voice, inputs) in enumerate(work):
        ctx.progress(n / len(work), f"Syncing take {n + 1} of {len(work)}")
        video = ctx.storage.resolve(ctx.project_id, take.path)
        sound = await asyncio.to_thread(
            take_sound, video, ctx.storage.resolve(ctx.project_id, voice.path),
            float((take.meta or {}).get("head_s") or 0), ctx.workdir / f"line_{n}.wav")  # fmt: skip
        length = await asyncio.to_thread(probe_duration, video)
        made = await provider.sync(video, sound, length, quality, ctx, secrets)
        if made.cost_usd:
            ctx.record_cost(
                provider.info.id, made.cost_usd, model=made.model, description="Lip-sync"
            )
        synced = await asyncio.to_thread(probe_duration, made.path)
        # Depends on what the take was made from plus the line, not on the take itself, which
        # stops being the one in use as soon as this is picked.
        asset = ctx.add_asset(
            AssetKind.video_take, made.path, scene_id=take.scene_id, shot_id=take.shot_id,
            inputs=[*inputs, voice.id], activate=False, mime_type=made.mime_type,
            provider=provider.info.id, model=made.model, prompt=take.prompt, cost_usd=made.cost_usd,
            meta={**carried(take), "duration_s": round(synced, 3), "lipsync_of": take.id,
                  "lipsync_voice": voice.id},
        )  # fmt: skip
        ids.append(asset.id)
    return {"takes": len(ids), "asset_ids": ids}
