"""``storyboard.generate``: one board per shot, to approve framing before anything expensive.

Providers:
- ``sketch`` (default, free): the shot's staging from the blockout solver, rendered as a single
  frame in Blender and drawn as a pencil sketch with a caption (shot, size, lens, move, action,
  first line of dialogue).
- any image provider (Nano Banana, FLUX, the offline mock…): a prompt built from the shot spec.
"""

import asyncio
from pathlib import Path
from typing import Any

from sqlmodel import Session, select

from shortfilm.assets import shot_spec_hash
from shortfilm.blockout.job import _active, _scenes, _shots, _spec, render_size, scene_layouts
from shortfilm.blockout.passes import _ffmpeg
from shortfilm.blockout.runner import run_blender
from shortfilm.breakdown.spec import ShotSpec
from shortfilm.jobs.context import JobContext
from shortfilm.jobs.registry import job_handler
from shortfilm.models import AssetKind, BibleEntry, Project, QualityMode, Scene, Shot, Stage
from shortfilm.providers import registry
from shortfilm.providers.base import ImageProvider, ImageRequest, ProviderError
from shortfilm.providers.jobs import _secrets_for

FONTS = [Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
         Path("/System/Library/Fonts/Helvetica.ttc"),
         Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")]  # fmt: skip
SIZE_NAMES = {
    "extreme_wide": "EWS", "wide": "WS", "full": "FS", "medium_wide": "MWS", "medium": "MS",
    "medium_close": "MCU", "close": "CU", "extreme_close": "ECU", "insert": "INSERT",
    "over_the_shoulder": "OTS", "two_shot": "2-SHOT",
}  # fmt: skip


def shot_prompt(spec: ShotSpec, scene: Scene, bible: dict[str, str]) -> str:
    """A plain-language description of the shot for an image model."""
    who = [f"{name.title()} ({bible[name]})" if bible.get(name) else name.title()
           for name in spec.subjects]  # fmt: skip
    parts = [
        f"{spec.size.replace('_', ' ')} shot, {spec.angle.replace('_', ' ')} angle, {spec.lens_mm}mm lens",
        spec.description,
        f"Featuring {', '.join(who)}" if who else "",
        f"Setting: {scene.heading}" if scene.heading else "",
        f"Mood: {spec.mood}" if spec.mood else "",
        f"Lighting: {spec.lighting}" if spec.lighting else "",
    ]
    return ". ".join(p.strip().rstrip(".") for p in parts if p.strip()) + "."


def _caption(spec: ShotSpec, label: str) -> tuple[str, str]:
    move = (
        "" if spec.camera_move == "static" else f"  ·  {spec.camera_move.replace('_', ' ').upper()}"
    )
    top = f"{label}   {SIZE_NAMES.get(spec.size, spec.size)}  {spec.lens_mm}mm{move}   {spec.duration_s:.1f}s"
    body = spec.description.strip()
    if spec.dialogue:
        d = spec.dialogue[0]
        body = f'{body}  {d.character}: "{d.line}"'.strip()
    return top, body


def _wrap(text: str, width: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        if len(line) + len(word) + 1 > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    if line:
        lines.append(line)
    if len(lines) > 2:
        lines = [lines[0], lines[1][: max(0, width - 1)] + "…"]
    return lines


def compose_sketch(
    beauty: Path, normal: Path, out: Path, top: str, body: str, workdir: Path
) -> Path:
    """Pencil lines from the normals over a light tonal wash, plus a caption strip."""
    font = next((f for f in FONTS if f.exists()), None)
    probe = beauty
    # Width from the frame itself (ffmpeg expressions use iw/ih below).
    lines = _wrap(body, 90)
    cap_h = 30 + 18 * len(lines) + 10
    texts = [top, *lines]
    draws = []
    if font is not None:
        for i, text in enumerate(texts):
            tf = workdir / f"caption_{out.stem}_{i}.txt"
            tf.write_text(text)
            size, y = (15, 8) if i == 0 else (13, 30 + 18 * (i - 1))
            draws.append(f"drawtext=fontfile='{font}':textfile='{tf}':x=10:y=h-{cap_h}+{y}:"
                         f"fontsize={size}:fontcolor=0x222222")  # fmt: skip
    graph = (
        # Contour lines from surface direction, thickened like a soft pencil.
        "[1:v]format=gray,gblur=sigma=1.2,edgedetect=low=0.03:high=0.09,negate,erosion,erosion[lines];"
        # Outlines from the shaded frame catch silhouettes against the walls.
        "[0:v]split[b0][b1];"
        "[b0]format=gray,gblur=sigma=1.5,edgedetect=low=0.05:high=0.14,negate,erosion[sil];"
        # Shading kept but lifted towards paper, so it reads as hatching tone.
        "[b1]format=gray,gblur=sigma=1,curves=all='0/0.30 0.5/0.66 1/0.96'[tone];"
        "[tone][lines]blend=all_mode=multiply[t1];"
        "[t1][sil]blend=all_mode=multiply,format=rgb24,"
        "drawbox=x=0:y=0:w=iw:h=ih:color=0x333333:t=2,"
        f"pad=iw:ih+{cap_h}:0:0:color=0xf4f1ea"
        + ("," + ",".join(draws) if draws else "")
        + ",format=yuvj420p[out]"
    )  # fmt: skip
    _ffmpeg(["-i", str(probe), "-i", str(normal), "-filter_complex", graph, "-map", "[out]",
             "-frames:v", "1", "-q:v", "3", str(out)])  # fmt: skip
    return out


def _bible_descriptions(session: Session, project_id: str) -> dict[str, str]:
    return {e.name.upper(): e.description
            for e in session.exec(select(BibleEntry).where(BibleEntry.project_id == project_id))
            if e.kind == "character" and e.description}  # fmt: skip


def _work(
    session: Session, ctx: JobContext, params: dict[str, Any]
) -> list[tuple[Scene, list[Shot]]]:
    shot_ids = set(params.get("shot_ids") or ([ctx.shot_id] if ctx.shot_id else []))
    scene_ids = set(params.get("scene_ids") or ([ctx.scene_id] if ctx.scene_id else []))
    only_missing = params.get("only_missing", True) and not shot_ids
    out = []
    for scene in _scenes(session, ctx.project_id):
        if scene_ids and scene.id not in scene_ids and not shot_ids:
            continue
        shots = []
        for shot in _shots(session, scene.id):
            if shot_ids and shot.id not in shot_ids:
                continue
            board = _active(session, shot.id, AssetKind.storyboard)
            if only_missing and board and not board.stale:
                continue
            shots.append(shot)
        if shots:
            out.append((scene, shots))
    return out


@job_handler(
    "storyboard.generate",
    title="Storyboards",
    description="One board per shot: a pencil sketch of the staging, or an image model.",
    stage=Stage.storyboard,
)
async def generate_storyboards(ctx: JobContext, params: dict) -> dict:
    provider_id = params.get("provider") or "sketch"
    provider = registry.adapter(provider_id)
    if provider is None:
        raise ProviderError(f"Unknown storyboard provider {provider_id!r}")
    if problem := provider.problem():
        raise ProviderError(problem)
    with ctx.session() as s:
        project = s.get(Project, ctx.project_id)
        work = _work(s, ctx, params)
        bible = _bible_descriptions(s, ctx.project_id)
        plans = []
        for scene, shots in work:
            all_shots, layouts = (
                scene_layouts(s, project, scene) if provider_id == "sketch" else ([], [])
            )
            by_id = dict(zip([x.id for x in all_shots], layouts, strict=True))
            for shot in shots:
                spec = _spec(shot)
                plans.append(
                    (
                        scene,
                        shot,
                        spec,
                        by_id.get(shot.id),
                        shot_prompt(spec, scene, bible),
                        shot_spec_hash(shot),
                    )
                )
    if not plans:
        ctx.progress(1.0, "Every shot already has an up-to-date board")
        return {"boards": 0}

    ids = []
    for n, (scene, shot, spec, layout, prompt, planned) in enumerate(plans):
        label = f"{scene.index + 1}.{shot.index + 1}"
        ctx.progress(n / len(plans), f"Drawing board {label}")
        common = {
            "scene_id": scene.id,
            "shot_id": shot.id,
            "provider": provider_id,
            "prompt": prompt,
        }
        if provider_id == "sketch":
            folder = ctx.workdir / shot.id
            folder.mkdir()
            (folder / "layout.json").write_text(layout.model_dump_json())
            middle = max(1, (layout.frames + 1) // 2)
            await run_blender("build_shot.py", [str(folder / "layout.json"), str(folder / "s.blend"),
                                                str(folder / "r"), "beauty,normal", "8", str(middle)])  # fmt: skip
            beauty = next((folder / "r" / "beauty").glob("f_*"))
            normal = next((folder / "r" / "normal").glob("f_*"))
            top, body = _caption(spec, label)
            board = await asyncio.to_thread(compose_sketch, beauty, normal, folder / "board.jpg",
                                            top, body, folder)  # fmt: skip
            asset = ctx.add_asset(AssetKind.storyboard, board, mime_type="image/jpeg",
                                  model="Blender sketch", meta={"caption": [top, body], "shot_spec_hash": planned}, **common)  # fmt: skip
        elif isinstance(provider, ImageProvider):
            w, h = render_size(project)
            req = ImageRequest(prompt=f"Storyboard frame, rough pencil sketch, black and white. {prompt}",
                               width=w, height=h, quality=QualityMode.draft)  # fmt: skip
            files = await provider.generate(req, ctx, _secrets_for(ctx, provider))
            for f in files:
                if f.cost_usd:
                    ctx.record_cost(
                        provider_id, f.cost_usd, model=f.model, description=f"board {label}"
                    )
            f = files[0]
            asset = ctx.add_asset(AssetKind.storyboard, f.path, mime_type=f.mime_type, model=f.model,
                                  seed=f.seed, cost_usd=f.cost_usd, meta={"shot_spec_hash": planned}, **common)  # fmt: skip
        else:
            raise ProviderError(f"{provider.info.name} cannot draw storyboards")
        ids.append(asset.id)
    ctx.progress(1.0, f"Drew {len(ids)} board(s)")
    return {"boards": len(ids), "asset_ids": ids}
