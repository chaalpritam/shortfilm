"""``takes.generate``: video takes for a shot, a scene or the film.

``provider="auto"`` picks the best model that has its key for each shot (see ``routing``).
Every take keeps its handles (extra time at the ends, for trimming) in ``meta``, so the edit can
start the shot in the right place. A new take never replaces the one in use.
"""

import asyncio
from pathlib import Path
from typing import Any

from sqlmodel import Session, select

from shortfilm.assets import shot_spec_hash
from shortfilm.audio.job import probe_duration
from shortfilm.blockout.passes import _ffmpeg
from shortfilm.jobs.context import JobContext
from shortfilm.jobs.registry import job_handler
from shortfilm.lookdev.prompts import extract_frame
from shortfilm.models import Asset, AssetKind, Project, Scene, Shot, Stage
from shortfilm.providers import registry
from shortfilm.providers.base import (
    ContentRefused,
    GeneratedFile,
    ProviderError,
    VideoMode,
    VideoProvider,
)
from shortfilm.providers.jobs import _secrets_for, frame_size
from shortfilm.video.pack import (
    MAX_TAKES,
    TAIL_S,
    TakePack,
    TakePlan,
    build_take_pack,
    cost,
    plan_take,
    request_for,
)

ENCODE = ["-c:v", "libx264", "-crf", "16", "-preset", "medium", "-pix_fmt", "yuv420p",
          "-movflags", "+faststart"]  # fmt: skip


def take_shots(session: Session, project_id: str, params: dict[str, Any],
               scene_id: str | None = None, shot_id: str | None = None) -> list[Shot]:  # fmt: skip
    """Shots to make takes for. A named shot always counts; a scene or film skips done ones."""
    shot_id = params.get("shot_id") or shot_id
    scene_id = params.get("scene_id") or scene_id
    named = set(params.get("shot_ids") or ([shot_id] if shot_id else []))
    stmt = (
        select(Shot).join(Scene, Scene.id == Shot.scene_id).where(Scene.project_id == project_id)
        .order_by(Scene.index, Shot.index)
    )  # fmt: skip
    if named:
        return list(session.exec(stmt.where(Shot.id.in_(named))))
    if scene_id:
        stmt = stmt.where(Shot.scene_id == scene_id)
    shots = list(session.exec(stmt))
    if params.get("only_missing", True):
        done = set(session.exec(select(Asset.shot_id).where(
            Asset.project_id == project_id, Asset.kind == AssetKind.video_take, Asset.is_active,
            Asset.stale == False)))  # fmt: skip
        shots = [s for s in shots if s.id not in done]
    return shots


def _takes(params: dict[str, Any]) -> int:
    return min(max(int(params.get("takes", 1)), 1), MAX_TAKES)


def _options(params: dict[str, Any], pack: TakePack) -> list[tuple[VideoProvider, TakePlan]]:
    """Models to try in order, each with its plan. One, unless the choice is automatic."""
    mode, tail = params.get("mode") or "auto", float(params.get("tail_s", TAIL_S))
    choice = params.get("provider") or "auto"
    if choice != "auto":
        provider = registry.adapter(choice)
        if not isinstance(provider, VideoProvider):
            raise ProviderError(f"{choice} cannot make video here")
        return [(provider, plan_take(provider, pack, mode=mode, tail_s=tail))]
    ready = [registry.adapter(s.provider) for s in pack.suggestions if s.ready]
    if not ready:
        raise ProviderError(f"{pack.title}: no video model can make this shot yet")
    return [(p, plan_take(p, pack, mode=mode, tail_s=tail)) for p in ready]


def _estimate(params: dict, project: Project, session: Session) -> float:
    total = 0.0
    for shot in take_shots(session, project.id, params):
        pack = build_take_pack(session, project, shot, available=params.get("available"),
                               mode=params.get("mode") or "auto")  # fmt: skip
        try:
            provider, plan = _options(params, pack)[0]
        except ProviderError:
            continue
        total += cost(provider, project, plan) * _takes(params)
    return round(total, 4)


def _stage(params: dict) -> Stage | None:
    # "auto" is settled per shot when the job runs, so there is no one provider to check.
    return Stage.video if params.get("provider", "auto") != "auto" else None


@job_handler(
    "takes.generate",
    title="Video takes",
    description="Make each shot move: from its keyframes, or following the blockout exactly.",
    estimate=_estimate,
    stage=_stage,
)
async def generate_takes(ctx: JobContext, params: dict) -> dict:
    with ctx.session() as s:
        project = s.get(Project, ctx.project_id)
        shots = take_shots(s, ctx.project_id, params, ctx.scene_id, ctx.shot_id)
        available = registry.available(ctx.secrets, Stage.video)
        work = [
            (shot, shot_spec_hash(shot), build_take_pack(
                s, project, shot, available=available, mode=params.get("mode") or "auto",
                corrections=params.get("corrections")))
            for shot in shots
        ]  # fmt: skip
    if not work:
        ctx.progress(1.0, "Every shot already has an up-to-date take")
        return {"takes": 0, "asset_ids": []}

    ids: list[str] = []
    problems: list[str] = []
    steps = len(work) * _takes(params)
    for n, (shot, spec_hash, pack) in enumerate(work):
        for k in range(_takes(params)):
            done = n * _takes(params) + k
            try:
                ids.append(await _one_take(ctx, project, params, shot, spec_hash, pack,
                                           done / steps, 1 / steps))  # fmt: skip
            except ProviderError as exc:
                if len(work) == 1:
                    raise
                problems.append(f"{pack.title}: {exc}")  # keep going: the rest may be fine
                break
    if not ids:
        raise ProviderError("; ".join(problems)[:600])
    ctx.progress(1.0, f"Made {len(ids)} take(s)")
    return {"takes": len(ids), "asset_ids": ids, "problems": problems}


async def _one_take(ctx: JobContext, project: Project, params: dict, shot: Shot, spec_hash: str,
                    pack: TakePack, base: float, share: float) -> str:  # fmt: skip
    """One take, with the fallbacks for a content refusal: plainer words, then the next model."""
    refusal = None
    for provider, plan in _options(params, pack):
        for plain in (False, True):
            try:
                files, take = await _make(
                    ctx, project, provider, plan, pack, params, plain, base, share
                )
            except ContentRefused as exc:
                refusal = exc
                if not params.get("fallback", True):
                    raise
                continue
            return _save(ctx, shot, spec_hash, pack, provider, plan, files, take, params, plain,
                         refusal)  # fmt: skip
    raise ContentRefused(f"{refusal}. Reword the shot's action or dialogue and try again.")


async def _make(ctx: JobContext, project: Project, provider: VideoProvider, plan: TakePlan,
                pack: TakePack, params: dict, plain: bool, base: float,
                share: float) -> tuple[list[GeneratedFile], Path]:  # fmt: skip
    secrets = _secrets_for(ctx, provider)
    with ctx.session() as s:
        paths = {r.role: ctx.storage.resolve(ctx.project_id, s.get(Asset, r.asset_id).path)
                 for r in pack.refs if r.role != "character"}  # fmt: skip
        sheets = [ctx.storage.resolve(ctx.project_id, s.get(Asset, r.asset_id).path)
                  for r in pack.refs if r.role == "character"]  # fmt: skip
    folder = ctx.workdir / f"take_{len(list(ctx.workdir.iterdir()))}"
    folder.mkdir()
    files: list[GeneratedFile] = []
    clips: list[Path] = []
    carry: Path | None = None  # the last frame of the piece before
    for i, chunk in enumerate(plan.chunks):
        piece = f", part {i + 1} of {len(plan.chunks)}" if len(plan.chunks) > 1 else ""
        ctx.progress(base + share * 0.9 * i / len(plan.chunks),
                     f"{pack.title} with {provider.info.name}{piece}")  # fmt: skip
        first = carry or paths.get("first_frame")
        control = None
        if chunk.mode == VideoMode.video_to_video:
            control = paths["depth"]
            if len(plan.chunks) > 1:
                control = folder / f"depth_{i}.mp4"
                await asyncio.to_thread(_ffmpeg, [
                    "-ss", f"{chunk.start_s:.3f}", "-i", str(paths["depth"]), "-t", f"{chunk.keep_s:.3f}",
                    "-an", *ENCODE, str(control)])  # fmt: skip
        text = chunk.mode == VideoMode.text_to_video
        prompt = pack.full_prompt if text else pack.plain_prompt if plain else pack.prompt
        if text and plain:
            prompt = pack.plain_prompt
        ends_here = i == len(plan.chunks) - 1 and plan.mode in (
            VideoMode.first_last_frame, VideoMode.video_to_video)  # fmt: skip
        request = request_for(
            project, chunk, prompt,
            negative_prompt=pack.negative, first_frame=None if text else first,
            last_frame=paths.get("last_frame") if ends_here else None, control_video=control,
            reference_images=sheets if control else [], seed=params.get("seed"),
            with_audio=bool(params.get("with_audio")),
        )  # fmt: skip
        made = (await provider.generate(request, ctx, secrets))[0]
        if made.cost_usd:  # each piece is paid for, even if a later one fails
            ctx.record_cost(provider.info.id, made.cost_usd, model=made.model,
                            description=f"{pack.title}{piece}")  # fmt: skip
        files.append(made)
        clip = folder / f"clip_{i}{made.path.suffix}"
        made.path.rename(clip)
        if len(plan.chunks) > 1:
            clip = await asyncio.to_thread(_trim, clip, folder / f"piece_{i}.mp4", project,
                                           chunk.keep_s, skip_first=i > 0)  # fmt: skip
            carry = folder / f"carry_{i}.png"
            if not await asyncio.to_thread(extract_frame, clip, carry, "last"):
                raise ProviderError("Could not read the last frame to carry the shot on")
        clips.append(clip)
    if len(clips) == 1:
        take = clips[0]
    else:
        listing = folder / "pieces.txt"
        listing.write_text("".join(f"file '{c.name}'\n" for c in clips))
        take = folder / "joined.mp4"
        await asyncio.to_thread(_ffmpeg, ["-f", "concat", "-safe", "0", "-i", str(listing), "-c",
                                          "copy", "-movflags", "+faststart", str(take)])  # fmt: skip
    if plan.fit_s:
        length = await asyncio.to_thread(probe_duration, take)
        fitted = folder / "fitted.mp4"
        await asyncio.to_thread(_ffmpeg, [
            "-i", str(take), "-vf", f"setpts=PTS*{plan.fit_s / length:.6f}", "-an",
            "-r", str(project.fps), "-t", f"{plan.fit_s:.3f}", *ENCODE, str(fitted)])  # fmt: skip
        take = fitted
    return files, take


def _trim(source: Path, out: Path, project: Project, keep_s: float, *, skip_first: bool) -> Path:
    """Same size and rate for every piece; a carried-on piece drops its repeated first frame."""
    width, height = frame_size(project.aspect_ratio, project.quality_mode)
    cut = "trim=start_frame=1,setpts=PTS-STARTPTS," if skip_first else ""
    _ffmpeg(["-i", str(source), "-an", "-vf",
             (f"fps={project.fps},{cut}scale={width}:{height}:force_original_aspect_ratio=increase,"
              f"crop={width}:{height},setsar=1"), "-t", f"{keep_s:.3f}", *ENCODE, str(out)])  # fmt: skip
    return out


def _save(ctx: JobContext, shot: Shot, spec_hash: str, pack: TakePack, provider: VideoProvider,
          plan: TakePlan, files: list[GeneratedFile], take: Path, params: dict, plain: bool,
          refusal: ContentRefused | None) -> str:  # fmt: skip
    length = probe_duration(take)
    used = {VideoMode.text_to_video: set(), VideoMode.image_to_video: {"first_frame"},
            VideoMode.first_last_frame: {"first_frame", "last_frame"},
            VideoMode.video_to_video: {"first_frame", "last_frame", "depth", "character"}}[plan.mode]  # fmt: skip
    with ctx.session() as s:
        has_active = s.exec(select(Asset.id).where(
            Asset.shot_id == shot.id, Asset.kind == AssetKind.video_take, Asset.is_active,
            Asset.slot == "main")).first()  # fmt: skip
    meta = {
        "mode": plan.mode, "shot_kind": pack.shot_kind, "duration_s": round(length, 3),
        "head_s": plan.head_s, "tail_s": round(max(0.0, length - plan.head_s - pack.shot_s), 3),
        "parts": len(plan.chunks), "shot_spec_hash": spec_hash,
    }  # fmt: skip
    if refusal:
        meta["after_refusal"] = "plainer prompt" if plain else "another model"
    prompt = pack.full_prompt if plan.mode == VideoMode.text_to_video else pack.prompt
    asset = ctx.add_asset(
        AssetKind.video_take, take, scene_id=shot.scene_id, shot_id=shot.id,
        inputs=[r.asset_id for r in pack.refs if r.role in used], activate=not has_active,
        mime_type="video/mp4", provider=provider.info.id, model=files[0].model,
        prompt=pack.plain_prompt if plain else prompt, seed=files[0].seed,
        cost_usd=sum(f.cost_usd for f in files), meta=meta,
        params={k: v for k, v in params.items() if k in ("provider", "mode", "corrections", "seed")},
    )  # fmt: skip
    return asset.id
