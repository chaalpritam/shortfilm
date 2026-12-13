"""Blockout jobs.

- ``blockout.render``: lay out scenes from their shot lists, build each shot in Blender, save
  the .blend and render the passes. By default only shots without an up-to-date blockout.
- ``blockout.rerender``: render the passes again from the shot's active .blend, e.g. after the
  user edited it in Blender ("Open in Blender").
- ``animatic.cut``: the timed animatic (scene or whole film): each shot's best picture
  (blockout, else storyboard, else a slate), its scratch dialogue, and the temp music.

Every pass is a control_pass asset (slot = pass name) made from the .blend asset, so changing
a shot marks its whole blockout stale.
"""

import asyncio
import json
import shutil
import zlib
from pathlib import Path
from typing import Any

from sqlmodel import Session, select

from shortfilm.assets import shot_spec_hash
from shortfilm.blockout.layout import (
    SceneInfo,
    ShotLayout,
    StagingContext,
    layout_scene,
    resolve_times,
)
from shortfilm.blockout.passes import _ffmpeg, encode_passes
from shortfilm.blockout.provider import ALL_PASSES, BlenderBlockoutProvider
from shortfilm.blockout.runner import run_blender
from shortfilm.breakdown.lint import parse_spec
from shortfilm.breakdown.spec import ShotSpec
from shortfilm.jobs.context import JobContext
from shortfilm.jobs.registry import job_handler
from shortfilm.models import (
    Asset,
    AssetKind,
    BibleEntry,
    Project,
    QualityMode,
    Scene,
    Shot,
    Stage,
)
from shortfilm.providers.base import ProviderError
from shortfilm.providers.jobs import frame_size

OFFSCREEN = ("V.O", "VO", "O.S", "OS", "O.C", "OC")
FONT_CANDIDATES = [
    Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
    Path("/System/Library/Fonts/Helvetica.ttc"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
]


def render_size(project: Project) -> tuple[int, int]:
    """Blockouts are reference, not picture: 640 px long side in draft, 1280 in final."""
    w, h = frame_size(project.aspect_ratio, QualityMode.draft)
    scale = 0.5 if project.quality_mode == QualityMode.draft else 1.0
    return int(round(w * scale / 2) * 2), int(round(h * scale / 2) * 2)


def samples_for(project: Project) -> int:
    return 4 if project.quality_mode == QualityMode.draft else 16


def offscreen_characters(scene: Scene) -> list[str]:
    """Characters who are only heard in this scene: every line V.O./O.S., never in the action."""
    lines: dict[str, list[bool]] = {}
    action = " ".join(e.get("text", "") for e in scene.elements or [] if e.get("type") == "action")
    for el in scene.elements or []:
        if el.get("type") == "dialogue" and el.get("character"):
            ext = (el.get("extension") or "").upper().replace(" ", "")
            lines.setdefault(el["character"].upper(), []).append(any(x in ext for x in OFFSCREEN))
    return [
        name
        for name, off in lines.items()
        if off and all(off) and name.lower() not in action.lower()
    ]


def _scenes(session: Session, project_id: str) -> list[Scene]:
    stmt = select(Scene).where(Scene.project_id == project_id).order_by(Scene.index)
    return list(session.exec(stmt))


def _shots(session: Session, scene_id: str) -> list[Shot]:
    return list(session.exec(select(Shot).where(Shot.scene_id == scene_id).order_by(Shot.index)))


def _spec(shot: Shot) -> ShotSpec:
    spec = parse_spec(shot) or ShotSpec()
    spec.duration_s = shot.duration_s or spec.duration_s
    return spec


def _staging_context(session: Session, project: Project, scenes: list[Scene]) -> StagingContext:
    order: list[str] = []
    for scene in scenes:
        for c in scene.characters or []:
            if c.upper() not in order:
                order.append(c.upper())
    heights: dict[str, float] = {}
    for entry in session.exec(select(BibleEntry).where(BibleEntry.project_id == project.id)):
        if entry.kind == "character":
            if entry.name.upper() not in order:
                order.append(entry.name.upper())
            try:
                if (h := float(entry.attributes.get("height_m", 0))) and 0.5 < h < 2.5:
                    heights[entry.name.upper()] = h
            except (TypeError, ValueError):
                pass
    width, height = render_size(project)
    return StagingContext(
        character_order=order, heights=heights, fps=project.fps, width=width, height=height
    )


def scene_layouts(
    session: Session, project: Project, scene: Scene
) -> tuple[list[Shot], list[ShotLayout]]:
    """Lay out every shot of a scene (staging needs the whole scene, in order)."""
    scenes = _scenes(session, project.id)
    times = resolve_times([s.time_of_day for s in scenes])
    time_of_day = times[[s.id for s in scenes].index(scene.id)]
    ctx = _staging_context(session, project, scenes)
    # Same location, same sun: keeps light direction consistent wherever we return.
    ctx.sun_azimuth = float(zlib.crc32(scene.location.upper().encode()) % 360)
    shots = _shots(session, scene.id)
    info = SceneInfo(
        heading=scene.heading, int_ext=scene.int_ext, location=scene.location,
        time_of_day=time_of_day, characters=scene.characters or [],
        scene_number=scene.scene_number or "", offscreen=offscreen_characters(scene),
    )  # fmt: skip
    layouts = layout_scene(
        info,
        [_spec(s) for s in shots],
        ctx,
        labels=[f"{scene.index + 1}.{s.index + 1}" for s in shots],
        seeds=[zlib.crc32(s.id.encode()) for s in shots],
    )
    return shots, layouts


def _active(session: Session, shot_id: str, kind: AssetKind, slot: str = "main") -> Asset | None:
    stmt = select(Asset).where(
        Asset.shot_id == shot_id, Asset.kind == kind, Asset.slot == slot, Asset.is_active
    )
    return session.exec(stmt).first()


def _passes(params: dict[str, Any]) -> list[str]:
    passes = [p for p in params.get("passes", ALL_PASSES) if p in ALL_PASSES]
    return passes if "beauty" in passes else ["beauty", *passes]


def _blender_passes(passes: list[str]) -> list[str]:
    wanted = [p for p in passes if p != "edges"]
    if "edges" in passes and "normal" not in wanted:
        wanted.append("normal")  # edges are traced from the normals
    return wanted


def _save_outputs(ctx: JobContext, shot: Shot, render_dir: Path, passes: list[str],
                  blend: Asset, notes: list[str], fps: int, model: str) -> list[str]:  # fmt: skip
    meta_file = render_dir / "meta.json"
    meta = json.loads(meta_file.read_text()) if meta_file.exists() else {}
    clips = encode_passes(render_dir, passes, fps)
    common = {"scene_id": shot.scene_id, "shot_id": shot.id, "provider": "blender", "model": model}
    ids = []
    beauty = clips.pop("beauty")
    asset = ctx.add_asset(AssetKind.blockout_video, beauty, inputs=[blend.id],
                          mime_type="video/mp4", meta={"notes": notes}, **common)  # fmt: skip
    ids.append(asset.id)
    for name, clip in clips.items():
        extra = {}
        if name == "depth":
            extra = {"near_m": meta.get("depth_near_m"), "far_m": meta.get("depth_far_m"),
                     "encoding": "near=white, far=black, linear in camera Z"}  # fmt: skip
        elif name == "mask":
            extra = {"colors": meta.get("mask_colors", {})}
        elif name == "normal":
            extra = {
                "encoding": "camera space, RGB = (x right, y up, z towards camera) * 0.5 + 0.5"
            }
        asset = ctx.add_asset(AssetKind.control_pass, clip, slot=name, inputs=[blend.id],
                              mime_type="video/mp4", meta=extra, **common)  # fmt: skip
        ids.append(asset.id)
    if "pose" in passes and (render_dir / "pose.json").exists():
        asset = ctx.add_asset(AssetKind.control_pass, render_dir / "pose.json",
                              slot="pose_keypoints", inputs=[blend.id],
                              mime_type="application/json", **common)  # fmt: skip
        ids.append(asset.id)
    shutil.rmtree(render_dir, ignore_errors=True)
    return ids


def _targets(
    session: Session, ctx: JobContext, params: dict[str, Any]
) -> list[tuple[Scene, set[str] | None]]:
    """(scene, shot ids to render or None for all) in script order."""
    scenes = _scenes(session, ctx.project_id)
    shot_ids = set(params.get("shot_ids") or ([ctx.shot_id] if ctx.shot_id else []))
    scene_ids = set(params.get("scene_ids") or ([ctx.scene_id] if ctx.scene_id else []))
    out = []
    for scene in scenes:
        if shot_ids:
            wanted = {s.id for s in _shots(session, scene.id)} & shot_ids
            if wanted:
                out.append((scene, wanted))
        elif not scene_ids or scene.id in scene_ids:
            out.append((scene, None))
    return out


@job_handler(
    "blockout.render",
    title="Render blockouts",
    description="Stage shots in Blender from the shot list and render the blockout passes.",
    stage=Stage.blockout,
)
async def render_blockouts(ctx: JobContext, params: dict) -> dict:
    provider = BlenderBlockoutProvider()
    if problem := provider.problem():
        raise ProviderError(problem)
    model = provider.model()
    passes = _passes(params)
    only_missing = params.get("only_missing", True)

    with ctx.session() as s:
        project = s.get(Project, ctx.project_id)
        work: list[tuple[Shot, ShotLayout]] = []
        skipped = 0
        for scene, wanted in _targets(s, ctx, params):
            shots, layouts = scene_layouts(s, project, scene)
            for shot, layout in zip(shots, layouts, strict=True):
                if wanted is not None and shot.id not in wanted:
                    continue
                current = _active(s, shot.id, AssetKind.blockout_video)
                if only_missing and wanted is None and current and not current.stale:
                    skipped += 1
                    continue
                work.append((shot, layout, shot_spec_hash(shot)))
        samples = samples_for(project)
    if not work:
        ctx.progress(1.0, "Every shot already has an up-to-date blockout")
        return {"rendered": 0, "skipped": skipped}

    asset_ids: list[str] = []
    for n, (shot, layout, planned) in enumerate(work):
        base, span = n / len(work), 1 / len(work)
        label = layout.label

        def report(frac: float, msg: str, base=base, span=span, label=label) -> None:
            ctx.progress(base + span * frac * 0.9, f"Shot {label}: {msg}")

        shot_dir = ctx.workdir / shot.id
        shot_dir.mkdir(parents=True, exist_ok=True)
        layout_file = shot_dir / "layout.json"
        layout_file.write_text(layout.model_dump_json())
        blend_file = shot_dir / "shot.blend"
        render_dir = shot_dir / "render"
        report(0.0, "building the set")
        await run_blender(
            "build_shot.py",
            [str(layout_file), str(blend_file), str(render_dir),
             ",".join(_blender_passes(passes)), str(samples)],
            on_progress=report,
        )  # fmt: skip
        report(0.95, "encoding passes")
        blend = ctx.add_asset(
            AssetKind.blockout_scene, blend_file, scene_id=shot.scene_id, shot_id=shot.id,
            mime_type="application/x-blender", provider="blender", model=model,
            params={"passes": passes, "samples": samples, "layout_version": layout.version},
            meta={"notes": layout.notes, "set": layout.set_name, "layout": layout.model_dump(),
                  "shot_spec_hash": planned},
        )  # fmt: skip
        asset_ids += [blend.id] + await asyncio.to_thread(
            _save_outputs, ctx, shot, render_dir, passes, blend, layout.notes, layout.fps, model
        )
        shutil.rmtree(shot_dir, ignore_errors=True)  # keep the temp disk footprint small
    ctx.progress(1.0, f"Rendered {len(work)} blockout(s)")
    return {"rendered": len(work), "skipped": skipped, "asset_ids": asset_ids}


@job_handler(
    "blockout.rerender",
    title="Re-render blockout passes",
    description="Render the passes again from the shot's active .blend (after editing it).",
    stage=Stage.blockout,
)
async def rerender_blockout(ctx: JobContext, params: dict) -> dict:
    provider = BlenderBlockoutProvider()
    if problem := provider.problem():
        raise ProviderError(problem)
    shot_id = params.get("shot_id") or ctx.shot_id
    passes = _passes(params)
    with ctx.session() as s:
        shot = s.get(Shot, shot_id) if shot_id else None
        if shot is None:
            raise ProviderError("Pick a shot to re-render")
        blend = _active(s, shot.id, AssetKind.blockout_scene)
        if blend is None or not blend.path:
            raise ProviderError("This shot has no blockout yet: render one first")
        project = s.get(Project, ctx.project_id)
        samples = samples_for(project)
    blend_path = ctx.storage.resolve(ctx.project_id, blend.path)
    render_dir = ctx.workdir / "render"

    def report(frac: float, msg: str) -> None:
        ctx.progress(frac * 0.9, msg)

    await run_blender(
        "render_passes.py", [str(render_dir), ",".join(_blender_passes(passes)), str(samples)],
        blend_file=blend_path, on_progress=report,
    )  # fmt: skip
    ctx.progress(0.92, "Encoding passes")
    notes = list(blend.meta.get("notes", []))
    if blend.meta.get("edited_in_blender"):
        notes.append("Edited by hand in Blender")
    fps = json.loads((render_dir / "meta.json").read_text()).get("fps", project.fps)
    ids = await asyncio.to_thread(
        _save_outputs, ctx, shot, render_dir, passes, blend, notes, fps, provider.model()
    )
    ctx.progress(1.0, "Re-rendered from the .blend")
    return {"asset_ids": ids}


def _font() -> Path | None:
    return next((f for f in FONT_CANDIDATES if f.exists()), None)


def _label_filter(label_file: Path, font: Path | None, size: int) -> str:
    if font is None:
        return "null"
    return (f"drawtext=fontfile='{font}':textfile='{label_file}':x=12:y=10:fontsize={size}:"
            "fontcolor=white:box=1:boxcolor=black@0.55:boxborderw=6")  # fmt: skip


MUSIC_BED = (
    "[1:a]aresample=48000,aformat=channel_layouts=mono,volume=0.25[m];"
    "[0:a][m]amix=inputs=2:duration=first:normalize=0[a]"
)


@job_handler(
    "animatic.cut",
    title="Cut the animatic",
    description="Every shot in script order with its scratch dialogue and the temp music.",
)
async def cut_animatic(ctx: JobContext, params: dict) -> dict:
    """Each shot shows the best picture it has: blockout clip, else storyboard, else a slate.

    ``prefer="storyboard"`` uses boards even where a blockout exists (the pure board animatic).
    """
    scene_id = params.get("scene_id") or ctx.scene_id
    prefer = params.get("prefer", "blockout")
    with ctx.session() as s:
        project = s.get(Project, ctx.project_id)
        scenes = [sc for sc in _scenes(s, ctx.project_id) if not scene_id or sc.id == scene_id]
        items = []
        for scene in scenes:
            for shot in _shots(s, scene.id):
                spec = _spec(shot)
                label = (f"{scene.index + 1}.{shot.index + 1}  {spec.size.replace('_', ' ')}  "
                         f"{spec.lens_mm}mm")  # fmt: skip
                clip = _active(s, shot.id, AssetKind.blockout_video)
                board = _active(s, shot.id, AssetKind.storyboard)
                audio = _active(s, shot.id, AssetKind.dialogue_audio)
                if prefer == "storyboard" and board:
                    clip = None
                picture = clip or board
                items.append({
                    "label": label, "duration": shot.duration_s,
                    "path": ctx.storage.resolve(ctx.project_id, picture.path) if picture and picture.path else None,
                    "still": picture is not None and picture.kind == AssetKind.storyboard,
                    "audio": ctx.storage.resolve(ctx.project_id, audio.path) if audio and audio.path else None,
                    "inputs": [a.id for a in (picture, audio) if a],
                    "source": "blockout" if clip else "storyboard" if board else "slate",
                })  # fmt: skip
        music = s.exec(select(Asset).where(Asset.project_id == ctx.project_id, Asset.is_active,
                                           Asset.kind == AssetKind.music)).first()  # fmt: skip
        music_path = (
            ctx.storage.resolve(ctx.project_id, music.path) if music and music.path else None
        )
    if not items:
        raise ProviderError("No shots to cut together yet")

    width, height = render_size(project)
    fps = project.fps
    font = _font()
    fontsize = max(12, height // 22)
    fit = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
           f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=0x202020,fps={fps},format=yuv420p")  # fmt: skip
    parts: list[Path] = []
    for n, item in enumerate(items):
        ctx.progress(0.85 * n / len(items), f"Preparing {item['label'].split()[0]}")
        label_file = ctx.workdir / f"label_{n}.txt"
        label_file.write_text(item["label"] if item["path"] else f"{item['label']}  (nothing yet)")
        out = ctx.workdir / f"part_{n:04d}.mp4"
        dur = f"{item['duration']:.3f}"
        if item["path"] is None:
            video = ["-f", "lavfi", "-i", f"color=c=0x202020:s={width}x{height}:r={fps}"]
        elif item["still"]:
            video = ["-loop", "1", "-framerate", str(fps), "-i", str(item["path"])]
        else:
            video = ["-i", str(item["path"])]
        audio = (["-i", str(item["audio"])] if item["audio"]
                 else ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono"])  # fmt: skip
        await asyncio.to_thread(_ffmpeg, [
            *video, *audio, "-map", "0:v", "-map", "1:a",
            "-vf", f"{fit},{_label_filter(label_file, font, fontsize)}",
            "-af", "aresample=48000,aformat=channel_layouts=mono,apad",
            "-t", dur, "-c:v", "libx264", "-crf", "20", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", "-ar", "48000", str(out),
        ])  # fmt: skip
        parts.append(out)

    concat = ctx.workdir / "parts.txt"
    concat.write_text("".join(f"file '{p.name}'\n" for p in parts))
    joined = ctx.workdir / "joined.mp4"
    await asyncio.to_thread(_ffmpeg, ["-f", "concat", "-safe", "0", "-i", str(concat), "-c", "copy",
                                      str(joined)])  # fmt: skip
    film = ctx.workdir / "animatic.mp4"
    if music_path is not None:
        ctx.progress(0.9, "Laying the temp music under the dialogue")
        await asyncio.to_thread(_ffmpeg, [
            "-i", str(joined), "-stream_loop", "-1", "-i", str(music_path),
            "-filter_complex", MUSIC_BED,
            "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart", str(film),
        ])  # fmt: skip
    else:
        await asyncio.to_thread(_ffmpeg, ["-i", str(joined), "-c", "copy", "-movflags", "+faststart",
                                          str(film)])  # fmt: skip
    ctx.progress(0.95, "Saving")
    total = sum(i["duration"] for i in items)
    sources = {
        k: sum(1 for i in items if i["source"] == k) for k in ("blockout", "storyboard", "slate")
    }
    inputs = [a for i in items for a in i["inputs"]] + ([music.id] if music_path else [])
    asset = ctx.add_asset(
        AssetKind.animatic, film, slot="main", scene_id=scene_id, shot_id=None, inputs=inputs,
        mime_type="video/mp4", provider="ffmpeg",
        meta={"duration_s": round(total, 2), "shots": len(items), "sources": sources,
              "music": bool(music_path), "dialogue_shots": sum(1 for i in items if i["audio"])},
    )  # fmt: skip
    return {
        "asset_id": asset.id,
        "duration_s": total,
        "missing": sources["slate"],
        "sources": sources,
    }
