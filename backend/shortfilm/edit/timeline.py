"""The film's edit: which shots, in what order, how long, and how they join.

Nothing here copies media. A clip names its shot, and the best picture that shot has now is
looked up when the film is shown, rendered or exported: the chosen take, else the blockout, else
the keyframe held, else the storyboard, else a slate. So the film always plays from end to end,
and it improves as shots are finished.

A dissolve borrows from the outgoing shot's handle: the next shot still starts on time, and the
picture before it runs on underneath. Sound never moves when a transition changes.
"""

import hashlib
import itertools
import json
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlmodel import Session, select

from shortfilm.models import (
    Asset,
    AssetKind,
    Project,
    QualityMode,
    Scene,
    Shot,
    SoundCue,
    Timeline,
    new_id,
    utcnow,
)
from shortfilm.providers.jobs import frame_size

MIN_CLIP_S = 0.2
Transition = Literal["cut", "dissolve", "fade"]  # fade = through black
Output = Literal["draft", "final", "4k"]


class Clip(BaseModel):
    id: str = Field(default_factory=new_id)
    shot_id: str
    trim_s: float = Field(
        0.0, ge=-5, le=120
    )  # start this much later (or earlier, if handles allow)
    duration_s: float | None = Field(None, ge=MIN_CLIP_S, le=120)  # None = the shot's own length
    transition: Transition = "cut"  # into the next clip
    transition_s: float = Field(0.5, ge=0.1, le=3)
    hidden: bool = False
    take_audio: bool = False  # use the sound that came with the take
    dialogue_db: float = Field(0.0, ge=-60, le=12)


class EditSettings(BaseModel):
    aspect_ratio: str | None = None  # None = the project's
    # Picture
    match_colour: float = Field(0.5, ge=0, le=1)  # towards the scene's first finished shot
    match_asset_id: str | None = None  # …or towards this picture, for the whole film
    lut_asset_id: str | None = None
    lut_strength: float = Field(1.0, ge=0, le=1)
    grain: float = Field(0.0, ge=0, le=1)
    deflicker: bool = False
    smooth_motion: bool = False  # make in-between frames for takes below the film's frame rate
    fade_in_s: float = Field(0.0, ge=0, le=5)
    fade_out_s: float = Field(0.0, ge=0, le=5)
    label_unfinished: bool = True  # name shots that still show a blockout or a board
    # Sound
    dialogue: bool = True
    music: bool = True
    effects: bool = True
    dialogue_db: float = Field(0.0, ge=-40, le=12)
    music_db: float = Field(-12.0, ge=-40, le=12)
    effects_db: float = Field(-6.0, ge=-40, le=12)
    duck_music: bool = True
    loudness_lufs: float = Field(-14.0, ge=-30, le=-8)


class CutPoint(BaseModel):
    at_s: float
    why: str


class Source(BaseModel):
    kind: Literal["take", "blockout", "keyframe", "storyboard", "slate"]
    asset_id: str | None = None
    version: int | None = None
    stale: bool = False
    approved: bool = False
    head_s: float = 0.0  # where the shot starts in the file
    length_s: float | None = None  # None for stills, which last as long as needed


class Voice(BaseModel):
    asset_id: str
    final: bool  # a finished recording rather than scratch
    stale: bool
    lines: list[dict[str, Any]] = []


class ClipView(BaseModel):
    """A clip with everything looked up and timed."""

    clip: Clip
    shot_id: str
    scene_id: str
    label: str
    name: str
    start_s: float
    duration_s: float
    overlap_s: float = 0.0  # how long it runs on under the next clip
    source: Source
    source_in_s: float
    short_s: float = 0.0  # missing footage: the last frame is held for this long
    voice: Voice | None = None
    cut_points: list[CutPoint] = []

    @property
    def end_s(self) -> float:
        return self.start_s + self.duration_s


class CueView(BaseModel):
    cue: SoundCue
    bus: Literal["music", "effects"]
    name: str
    start_s: float
    duration_s: float
    asset_id: str
    sound_s: float | None = None


class EditView(BaseModel):
    clips: list[ClipView]
    hidden: list[ClipView]
    cues: list[CueView]
    settings: EditSettings
    custom_order: bool
    duration_s: float
    fps: int
    aspect_ratio: str
    fingerprint: str  # changes whenever a render would come out differently
    problems: list[str] = []


# ---------- storage ----------


def _ordered_shots(session: Session, project_id: str) -> list[tuple[Scene, Shot]]:
    stmt = (
        select(Scene, Shot).join(Shot, Shot.scene_id == Scene.id)
        .where(Scene.project_id == project_id).order_by(Scene.index, Shot.index)
    )  # fmt: skip
    return list(session.exec(stmt))


def load(session: Session, project_id: str) -> Timeline:
    """The stored edit, brought up to date with the shot list: new shots in, deleted ones out."""
    row = session.get(Timeline, project_id) or Timeline(project_id=project_id)
    order = [shot.id for _, shot in _ordered_shots(session, project_id)]
    clips = [Clip.model_validate(c) for c in row.clips]
    clips = [c for c in clips if c.shot_id in set(order)]
    have = {c.shot_id for c in clips}
    for i, shot_id in enumerate(order):
        if shot_id in have:
            continue
        # After the nearest earlier shot that is in the edit, else at the front.
        before = next((s for s in reversed(order[:i]) if s in have), None)
        at = max((n + 1 for n, c in enumerate(clips) if c.shot_id == before), default=0)
        clips.insert(at, Clip(shot_id=shot_id))
        have.add(shot_id)
    if not row.custom_order:
        place = {shot_id: i for i, shot_id in enumerate(order)}
        clips.sort(key=lambda c: place[c.shot_id])
    row.clips = [c.model_dump() for c in clips]
    return row


def save(session: Session, row: Timeline) -> Timeline:
    row.updated_at = utcnow()
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def edit_settings(row: Timeline) -> EditSettings:
    try:
        return EditSettings.model_validate(row.settings or {})
    except ValueError:
        return EditSettings()


def output_size(aspect_ratio: str, output: Output) -> tuple[int, int]:
    if output == "4k":
        w, h = frame_size(aspect_ratio, QualityMode.final)
        return w * 2, h * 2
    return frame_size(aspect_ratio, QualityMode(output))


# ---------- looking everything up ----------


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) else None


def _source(assets: dict[tuple[str, str], Asset], shot: Shot) -> Source:
    def found(kind: AssetKind, slot: str = "main") -> Asset | None:
        return assets.get((kind.value, slot))

    if take := found(AssetKind.video_take):
        meta = take.meta or {}
        return Source(kind="take", asset_id=take.id, version=take.version, stale=take.stale,
                      approved=bool(meta.get("approved")), head_s=_number(meta.get("head_s")) or 0.0,
                      length_s=_number(meta.get("duration_s")))  # fmt: skip
    if blockout := found(AssetKind.blockout_video):
        return Source(kind="blockout", asset_id=blockout.id, version=blockout.version,
                      stale=blockout.stale, length_s=None if blockout.stale else shot.duration_s)  # fmt: skip
    if frame := found(AssetKind.keyframe, "first"):
        return Source(kind="keyframe", asset_id=frame.id, version=frame.version, stale=frame.stale)
    if board := found(AssetKind.storyboard):
        return Source(
            kind="storyboard", asset_id=board.id, version=board.version, stale=board.stale
        )
    return Source(kind="slate")


def cut_points(layout: dict[str, Any] | None) -> list[CutPoint]:
    """Moments to cut on: the middle of a move, or just after someone changes pose."""
    if not layout or not layout.get("fps"):
        return []
    fps = layout["fps"]
    points: list[CutPoint] = []
    for actor in layout.get("actors") or []:
        keys = sorted(actor.get("keys") or [], key=lambda k: k["frame"])
        name = str(actor.get("name", "")).title()
        for a, b in itertools.pairwise(keys):
            moved = abs(a["x"] - b["x"]) + abs(a["y"] - b["y"])
            if moved > 0.15:
                points.append(CutPoint(at_s=round((a["frame"] + b["frame"]) / 2 / fps, 2),
                                       why=f"{name} is moving"))  # fmt: skip
            elif a.get("pose") != b.get("pose"):
                middle = a["frame"] + (b["frame"] - a["frame"]) * 0.6
                points.append(CutPoint(at_s=round(middle / fps, 2),
                                       why=f"{name}: {a.get('pose')} to {b.get('pose')}"))  # fmt: skip
    points.sort(key=lambda p: p.at_s)
    return [p for i, p in enumerate(points) if i == 0 or p.at_s - points[i - 1].at_s > 0.2]


def _voice(assets: dict[tuple[str, str], Asset]) -> Voice | None:
    """A finished recording beats the scratch reading."""
    scratch = assets.get((AssetKind.dialogue_audio.value, "main"))
    for slot in ("final", "main"):
        if audio := assets.get((AssetKind.dialogue_audio.value, slot)):
            # An uploaded recording has no line times: the scratch ones are close enough for
            # subtitles, and better than none.
            timed = next((a for a in (audio, scratch) if a and (a.meta or {}).get("lines")), None)
            lines = timed.meta["lines"] if timed else []
            return Voice(asset_id=audio.id, final=slot == "final", stale=audio.stale, lines=lines)
    return None


def resolve(session: Session, project: Project, row: Timeline | None = None,
            scene_id: str | None = None) -> EditView:  # fmt: skip
    row = row or load(session, project.id)
    settings = edit_settings(row)
    shots = {shot.id: (scene, shot) for scene, shot in _ordered_shots(session, project.id)}
    by_shot: dict[str, dict[tuple[str, str], Asset]] = {}
    names: dict[str, Asset] = {}
    for a in session.exec(select(Asset).where(Asset.project_id == project.id, Asset.is_active)):
        names[a.id] = a
        if a.shot_id and a.path:
            by_shot.setdefault(a.shot_id, {})[(a.kind.value, a.slot)] = a

    shown: list[ClipView] = []
    hidden: list[ClipView] = []
    problems: list[str] = []
    t = 0.0
    for raw in row.clips:
        clip = Clip.model_validate(raw)
        scene, shot = shots[clip.shot_id]
        if scene_id and scene.id != scene_id:
            continue
        assets = by_shot.get(shot.id, {})
        source = _source(assets, shot)
        duration = clip.duration_s or max(MIN_CLIP_S, shot.duration_s - max(clip.trim_s, 0))
        # Land every cut on a whole frame, so picture and sound can't drift apart.
        duration = max(1, round(duration * project.fps)) / project.fps
        blend = assets.get((AssetKind.blockout_scene.value, "main"))
        view = ClipView(
            clip=clip, shot_id=shot.id, scene_id=scene.id, label=f"{scene.index + 1}.{shot.index + 1}",
            name=str((shot.spec or {}).get("description") or ""), start_s=t, duration_s=duration,
            source=source, source_in_s=max(0.0, source.head_s + clip.trim_s), voice=_voice(assets),
            cut_points=cut_points((blend.meta or {}).get("layout")) if blend else [],
        )  # fmt: skip
        if clip.hidden:
            hidden.append(view)
            continue
        shown.append(view)
        t += duration
    for i, view in enumerate(shown):
        following = shown[i + 1] if i + 1 < len(shown) else None
        if following and view.clip.transition == "dissolve":
            longest = min(view.duration_s, following.duration_s) * 0.9
            frames = round(min(view.clip.transition_s, longest) * project.fps)
            view.overlap_s = frames / project.fps
        if view.source.length_s is not None:
            needed = view.source_in_s + view.duration_s + view.overlap_s
            view.short_s = max(0.0, round(needed - view.source.length_s, 3))
            if view.short_s < 1.5 / project.fps:
                view.short_s = 0.0
        if view.short_s > view.overlap_s + 0.1:
            problems.append(f"Shot {view.label}'s footage is {view.short_s:.1f}s too short: the last "
                            "frame is held.")  # fmt: skip
    cues = _cues(session, project.id, shown, t, names, partial=scene_id is not None)
    view = EditView(
        clips=shown, hidden=hidden, cues=cues, settings=settings, custom_order=row.custom_order,
        duration_s=round(t, 4), fps=project.fps, problems=problems, fingerprint="",
        aspect_ratio=settings.aspect_ratio or project.aspect_ratio,
    )  # fmt: skip
    body = view.model_dump_json(exclude={"hidden": True, "problems": True,
                                         "clips": {"__all__": {"cut_points", "name"}}})  # fmt: skip
    view.fingerprint = hashlib.sha256(
        json.dumps(json.loads(body), sort_keys=True).encode()
    ).hexdigest()[:16]
    return view


def _cues(session: Session, project_id: str, shown: list[ClipView], total: float,
          active: dict[str, Asset], *, partial: bool) -> list[CueView]:  # fmt: skip
    at = {c.shot_id: c for c in reversed(shown)}  # a shot used twice: its first use
    out: list[CueView] = []
    rows = session.exec(
        select(SoundCue, Asset).join(Asset, Asset.id == SoundCue.asset_id)
        .where(SoundCue.project_id == project_id).order_by(SoundCue.created_at)
    )  # fmt: skip
    for cue, asset in rows:
        shot = at.get(cue.shot_id) if cue.shot_id else None
        if (cue.shot_id and shot is None) or (partial and shot is None):
            continue  # its shot isn't in this cut; film-long cues don't belong in a scene preview
        start = (shot.start_s if shot else 0.0) + cue.at_s
        sound_s = _number((asset.meta or {}).get("duration_s"))
        room = (shot.end_s if shot and cue.loop else total) - start
        length = cue.duration_s or (room if cue.loop or sound_s is None else sound_s)
        length = min(length, total - start)
        if start >= total or length <= 0:
            continue
        out.append(CueView(cue=cue, bus="music" if asset.kind == AssetKind.music else "effects",
                           name=sound_name(asset), start_s=max(0.0, start), duration_s=length,
                           asset_id=asset.id, sound_s=sound_s))  # fmt: skip
    if not any(c.bus == "music" for c in out):
        # No music placed: the uploaded track plays under the whole film, as in the animatic.
        track = next((a for a in active.values() if a.kind == AssetKind.music and a.slot == "main"
                      and a.path), None)  # fmt: skip
        if track and total:
            cue = SoundCue(
                id="music-bed", project_id=project_id, asset_id=track.id, loop=True, fade_s=1.0
            )
            out.append(CueView(cue=cue, bus="music", name=sound_name(track), start_s=0.0,
                               duration_s=total, asset_id=track.id,
                               sound_s=_number((track.meta or {}).get("duration_s"))))  # fmt: skip
    return out


def sound_name(asset: Asset) -> str:
    return str(
        (asset.meta or {}).get("name") or asset.notes or f"{asset.kind.value} v{asset.version}"
    )
