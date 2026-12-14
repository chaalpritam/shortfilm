"""``edit.render``: the finished film (or one scene) from the edit, with picture and sound finished."""

import asyncio
import shutil
from pathlib import Path

from PIL import Image

from shortfilm.edit import media
from shortfilm.edit.timeline import ClipView, EditView, output_size, resolve
from shortfilm.jobs.context import JobContext
from shortfilm.jobs.registry import job_handler
from shortfilm.models import Asset, AssetKind, Project
from shortfilm.providers.base import ProviderError

STILLS = {"keyframe", "storyboard"}
REAL = {"take", "keyframe"}  # pictures worth grading; layouts and boards are left as they are
UNFINISHED = {"blockout": "blockout", "keyframe": "keyframe", "storyboard": "board",
              "slate": "nothing yet"}  # fmt: skip
# Roughly, at high quality: in-between files plus the film, in megabytes per second.
MB_PER_S = {"draft": 3, "final": 8, "4k": 28}


@job_handler(
    "edit.render",
    title="Render the film",
    description="Every shot in the edit at its best, with colour, transitions and the sound mix.",
)
async def render_film(ctx: JobContext, params: dict) -> dict:
    quality = params.get("quality") or "draft"
    if quality not in media.CRF:
        raise ProviderError("Quality is draft, final or 4k")
    scene_id = params.get("scene_id") or ctx.scene_id
    with ctx.session() as s:
        project = s.get(Project, ctx.project_id)
        view = resolve(s, project, scene_id=scene_id)
        if not view.clips:
            raise ProviderError(
                "There is nothing in the edit yet: break the script into shots first"
            )
        ids = {c.source.asset_id for c in view.clips} | {
            c.voice.asset_id for c in view.clips if c.voice
        }
        ids |= {c.asset_id for c in view.cues}
        ids |= {view.settings.lut_asset_id, view.settings.match_asset_id}
        found = [s.get(Asset, i) for i in ids if i]
        files = {a.id: ctx.storage.resolve(ctx.project_id, a.path) for a in found if a and a.path}
    missing = [p.name for p in files.values() if not p.exists()]
    if missing:
        raise ProviderError(f"Files are missing from the project folder: {', '.join(missing[:5])}")
    need = view.duration_s * MB_PER_S[quality]
    free = shutil.disk_usage(ctx.workdir).free / 1_000_000
    if need + 200 > free:
        raise ProviderError(f"Not enough disk space: this needs about {need:.0f} MB and {free:.0f} MB "
                            "is free. Try draft quality or one scene.")  # fmt: skip

    size = output_size(view.aspect_ratio, quality)
    picture = await _picture(ctx, view, files, size)
    ctx.progress(0.78, "Mixing the sound")
    sound = ctx.workdir / "mix.wav"
    loudness = await asyncio.to_thread(media.mix_sound, await asyncio.to_thread(_mix, view, files),
                                       view.duration_s, sound)  # fmt: skip
    ctx.progress(0.84, "Finishing the picture")
    look = view.settings
    vf = media.finish_filter(files.get(look.lut_asset_id), look.lut_strength, look.grain,
                             look.fade_in_s, look.fade_out_s, view.duration_s, ctx.workdir)  # fmt: skip
    film = await asyncio.to_thread(media.finish, picture, sound, ctx.workdir / "film.mp4", vf, quality,
                                   view.fps)  # fmt: skip

    sources: dict[str, int] = {}
    for clip in view.clips:
        sources[clip.source.kind] = sources.get(clip.source.kind, 0) + 1
    used = {c.source.asset_id for c in view.clips} | {c.asset_id for c in view.cues}
    if look.dialogue:
        used |= {c.voice.asset_id for c in view.clips if c.voice}
    used |= {look.lut_asset_id}
    asset = ctx.add_asset(
        AssetKind.final_cut, film, slot="main", scene_id=scene_id, shot_id=None,
        inputs=[i for i in used if i in files], mime_type="video/mp4", provider="ffmpeg",
        meta={
            "duration_s": view.duration_s, "quality": quality, "size": list(size), "fps": view.fps,
            "shots": len(view.clips), "sources": sources, "fingerprint": view.fingerprint,
            "loudness": loudness,
            # Where each shot is in this cut, for review notes and for going back to it.
            "cut": [{"shot_id": c.shot_id, "label": c.label, "start_s": round(c.start_s, 4),
                     "duration_s": round(c.duration_s, 4), "source": c.source.kind,
                     "asset_id": c.source.asset_id} for c in view.clips],
            "settings": look.model_dump(),
        },
    )  # fmt: skip
    return {"asset_id": asset.id, "duration_s": view.duration_s, "sources": sources,
            "loudness": loudness}  # fmt: skip


async def _picture(ctx: JobContext, view: EditView, files: dict[str, Path],
                   size: tuple[int, int]) -> Path:  # fmt: skip
    fps, look = view.fps, view.settings
    target: dict[str, tuple] = {}
    if look.match_colour and look.match_asset_id in files:
        picture = await asyncio.to_thread(_open, files[look.match_asset_id])
        if picture:
            target["film"] = media.colour_stats([picture])
    parts: list[Path] = []
    lengths: list[int] = []
    start = 0
    for n, clip in enumerate(view.clips):
        ctx.progress(0.75 * n / len(view.clips), f"Shot {clip.label}")
        # Count frames from the film's start, so rounding never adds up.
        end = round(clip.end_s * fps)
        frames = end - start + round(clip.overlap_s * fps)
        start = end
        path = files.get(clip.source.asset_id)
        segment = await asyncio.to_thread(_segment, ctx, view, clip, path, frames, target, n)
        out = ctx.workdir / f"shot_{n:04d}.mp4"
        parts.append(
            await asyncio.to_thread(media.render_segment, segment, out, size, fps, ctx.workdir)
        )
        lengths.append(frames)

    # Join dissolving runs first; everything else is a straight cut and needs no re-encoding.
    joined: list[Path] = []
    i = 0
    while i < len(parts):
        j = i
        while j < len(parts) - 1 and view.clips[j].overlap_s:
            j += 1
        if j == i:
            joined.append(parts[i])
        else:
            overlaps = [round(c.overlap_s * fps) for c in view.clips[i:j]]
            run = ctx.workdir / f"run_{i:04d}.mp4"
            joined.append(await asyncio.to_thread(media.join_dissolves, parts[i : j + 1], overlaps,
                                                  lengths[i : j + 1], fps, run))  # fmt: skip
            for part in parts[i : j + 1]:
                part.unlink(missing_ok=True)
        i = j + 1
    film = await asyncio.to_thread(media.concat, joined, ctx.workdir / "picture.mp4")
    for part in joined:
        part.unlink(missing_ok=True)
    return film


def _open(path: Path) -> Image.Image | None:
    try:
        with Image.open(path) as img:
            return img.convert("RGB")
    except OSError:
        return None


def _segment(ctx: JobContext, view: EditView, clip: ClipView, path: Path | None, frames: int,
             target: dict, n: int) -> media.Segment:  # fmt: skip
    look, kind = view.settings, clip.source.kind
    still = kind in STILLS
    grade = None
    if look.match_colour and path and kind in REAL:
        at = [clip.source_in_s + clip.duration_s * f for f in (0.15, 0.5, 0.85)]
        if frames_seen := media.sample(path, ctx.workdir, still=still, at=at):
            stats = media.colour_stats(frames_seen)
            goal = target.get("film") or target.setdefault(clip.scene_id, stats)
            grade = media.match_grade(stats, goal, look.match_colour)
    smooth = None
    if look.smooth_motion and path and kind == "take":
        rate = media.probe(path)["fps"]
        smooth = rate if 0 < rate < view.fps - 0.5 else None
    before = view.clips[n - 1] if n else None
    half = clip.clip.transition_s / 2
    label = None
    if look.label_unfinished and kind in UNFINISHED:
        label = f"{clip.label}  {UNFINISHED[kind]}"
    return media.Segment(
        path=path, still=still, start_s=clip.source_in_s, frames=frames, label=label, grade=grade,
        deflicker=look.deflicker and kind == "take", smooth_from_fps=smooth,
        fade_out_s=min(half, clip.duration_s / 2) if clip.clip.transition == "fade" else 0,
        fade_in_s=min(before.clip.transition_s / 2, clip.duration_s / 2)
        if before and before.clip.transition == "fade" else 0,
    )  # fmt: skip


def _mix(view: EditView, files: dict[str, Path]) -> media.Mix:
    look = view.settings
    mix = media.Mix(dialogue_db=look.dialogue_db, music_db=look.music_db, effects_db=look.effects_db,
                    duck=look.duck_music, loudness=look.loudness_lufs)  # fmt: skip
    for n, clip in enumerate(view.clips):
        last = n == len(view.clips) - 1
        if look.dialogue and clip.voice and clip.voice.asset_id in files:
            # A line can finish over the next shot, but a shortened shot doesn't drag it along.
            length = clip.duration_s + (0 if last else media.SPILL_S)
            mix.dialogue.append(media.Sound(
                files[clip.voice.asset_id], clip.start_s + max(0.0, -clip.clip.trim_s), length,
                skip_s=max(0.0, clip.clip.trim_s), gain_db=clip.clip.dialogue_db, fade_out_s=0.15,
            ))  # fmt: skip
        if clip.clip.take_audio and clip.source.kind == "take":
            path = files[clip.source.asset_id]
            if media.probe(path)["audio"]:
                mix.effects.append(media.Sound(path, clip.start_s, clip.duration_s,
                                               skip_s=clip.source_in_s, fade_in_s=0.03, fade_out_s=0.03))  # fmt: skip
    for cue in view.cues:
        wanted = look.music if cue.bus == "music" else look.effects
        if wanted and cue.asset_id in files:
            bus = mix.music if cue.bus == "music" else mix.effects
            fade = cue.cue.fade_s
            bus.append(media.Sound(files[cue.asset_id], cue.start_s, cue.duration_s, loop=cue.cue.loop,
                                   gain_db=cue.cue.gain_db, fade_in_s=fade, fade_out_s=fade))  # fmt: skip
    return mix
