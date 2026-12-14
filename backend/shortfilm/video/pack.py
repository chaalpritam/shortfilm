"""Take packs: what a video model (or the user, in any tool) needs to make a shot move.

A keyframe already says how the shot looks, so the prompt for image-to-video is about motion:
camera, action, performance. Text-to-video gets the whole picture described as well.
"""

import math
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import BaseModel
from sqlmodel import Session

from shortfilm.breakdown.lint import parse_spec
from shortfilm.breakdown.spec import ShotSpec
from shortfilm.lookdev.job import MOVING
from shortfilm.lookdev.look import project_look
from shortfilm.lookdev.prompts import (
    BASE_NEGATIVE,
    Target,
    _active,
    _entries,
    _people_in_frame,
    _sentence,
    build_pack,
)
from shortfilm.models import Asset, AssetKind, Project, QualityMode, Scene, Shot
from shortfilm.providers import registry
from shortfilm.providers.base import (
    ProviderError,
    VideoMode,
    VideoProvider,
    VideoRequest,
)
from shortfilm.providers.jobs import frame_size
from shortfilm.video.routing import ShotKind, Suggestion, classify, rank, wins

TAIL_S = 1.0  # extra at the end, so the cut can move
HEAD_S = 0.5  # only for text-to-video: a keyframe is the shot's own first frame
MAX_SPEEDUP = 1.5  # a first-and-last-frame clip may be played this much faster to fit its shot
MAX_TAKES = 4

CAMERA_WORDS = {
    "static": "The camera is locked off on a tripod and does not move",
    "pan": "The camera pans smoothly", "tilt": "The camera tilts smoothly",
    "push_in": "The camera pushes in slowly and steadily",
    "pull_out": "The camera pulls back slowly and steadily",
    "dolly": "The camera dollies smoothly on rails",
    "truck": "The camera tracks sideways, keeping its distance",
    "crane": "The camera cranes smoothly through the air",
    "handheld": "Handheld camera with small natural movement",
    "steadicam": "The camera glides with the action on a steadicam",
    "zoom": "Slow optical zoom, the camera itself stays still",
}  # fmt: skip
DIRECTION_WORDS = {
    "left": "Movement goes towards screen left", "right": "Movement goes towards screen right",
    "toward_camera": "Movement comes towards the camera",
    "away_from_camera": "Movement goes away from the camera",
}  # fmt: skip
STEADY = "Faces, wardrobe and the set stay exactly as they are in the first frame"
MOTION_NEGATIVE = "morphing, warped faces, flicker, sudden cut, jump cut, slow motion"


class TakeRef(BaseModel):
    asset_id: str
    role: Literal["first_frame", "last_frame", "blockout", "depth", "character"]
    label: str
    mime_type: str | None = None


class TakePack(BaseModel):
    shot_id: str
    scene_id: str
    title: str
    shot_kind: ShotKind
    prompt: str
    plain_prompt: str  # just camera and action, for when a content filter objects
    full_prompt: str  # the picture described too, for text-to-video
    negative: str
    refs: list[TakeRef] = []
    shot_s: float
    make_s: float  # how long to make a take by hand
    suggestions: list[Suggestion] = []
    hints: list[str] = []


class Chunk(BaseModel):
    """One request to the model. Shots longer than a model allows need several, chained."""

    mode: VideoMode
    ask_s: float
    keep_s: float  # how much of the clip goes into the take
    start_s: float = 0.0  # where in the blockout it starts (video-to-video)


class TakePlan(BaseModel):
    provider: str
    mode: VideoMode
    chunks: list[Chunk]
    head_s: float = 0.0
    tail_s: float = 0.0
    fit_s: float | None = None  # speed the clip up to this length (first and last frame)


def request_for(project: Project, chunk: Chunk, prompt: str = "", **extra) -> VideoRequest:
    width, height = frame_size(project.aspect_ratio, project.quality_mode)
    return VideoRequest(prompt=prompt, mode=chunk.mode, duration_s=chunk.ask_s, fps=project.fps,
                        width=width, height=height, quality=project.quality_mode, **extra)  # fmt: skip


def cost(provider: VideoProvider, project: Project, plan: TakePlan) -> float:
    return sum(provider.estimate(request_for(project, c)) for c in plan.chunks)


def _by_role(refs: list[TakeRef]) -> dict[str, TakeRef]:
    return {r.role: r for r in refs if r.role != "character"}


def _fits_shape(provider: VideoProvider, project: Project) -> bool:
    allowed = provider.info.aspect_ratios
    if not allowed:
        return True
    w, h = frame_size(project.aspect_ratio, QualityMode.draft)
    return any(abs(math.log((int(a.split(":")[0]) / int(a.split(":")[1])) / (w / h))) < 0.04
               for a in allowed)  # fmt: skip


def plan_take(provider: VideoProvider, pack: TakePack, *, mode: str = "auto",
              tail_s: float = TAIL_S) -> TakePlan:  # fmt: skip
    """How this model would make the shot. Raises ProviderError saying what is missing."""
    refs, modes = _by_role(pack.refs), provider.info.modes
    first, last, depth = refs.get("first_frame"), refs.get("last_frame"), refs.get("depth")
    longest = provider.info.max_duration_s or 60.0
    name = provider.info.name

    if mode != "auto" and mode not in modes:
        raise ProviderError(f"{name} does not support {mode.replace('_', ' ')}")
    if mode == "auto":
        if VideoMode.video_to_video in modes and depth:
            chosen = VideoMode.video_to_video
        elif (VideoMode.first_last_frame in modes and first and last
              and provider.clip_length(min(pack.shot_s, longest)) <= pack.shot_s * MAX_SPEEDUP):  # fmt: skip
            chosen = VideoMode.first_last_frame
        elif VideoMode.image_to_video in modes and first:
            chosen = VideoMode.image_to_video
        elif VideoMode.text_to_video in modes:
            chosen = VideoMode.text_to_video
        elif modes == [VideoMode.video_to_video]:
            raise ProviderError(f"{name} needs this shot's blockout with its depth pass")
        else:
            raise ProviderError(f"{name} needs a first keyframe for this shot")
    else:
        chosen = VideoMode(mode)
    if chosen == VideoMode.video_to_video and not depth:
        raise ProviderError(f"{name} needs this shot's blockout with its depth pass")
    if chosen in (VideoMode.image_to_video, VideoMode.first_last_frame) and not first:
        raise ProviderError(f"{name} needs a first keyframe for this shot")
    if chosen == VideoMode.first_last_frame and not last:
        raise ProviderError("First and last frame needs a last keyframe")

    head = HEAD_S if chosen == VideoMode.text_to_video else 0.0
    tail = tail_s if chosen in (VideoMode.text_to_video, VideoMode.image_to_video) else 0.0
    core = head + pack.shot_s
    total = core + tail
    if core <= longest < total:
        total = longest  # a shorter handle beats a join in the middle of the shot
    count = max(1, math.ceil(round(total / longest, 4)))
    each = total / count
    chunks = []
    for i in range(count):
        step = chosen
        if i < count - 1 and chosen == VideoMode.first_last_frame:
            step = VideoMode.image_to_video  # only the last piece knows where it must end
        if i and chosen == VideoMode.text_to_video and VideoMode.image_to_video in modes:
            step = VideoMode.image_to_video  # carries on from the piece before
        made = provider.clip_length(each)
        keep = made if i == count - 1 else each
        chunks.append(Chunk(mode=step, ask_s=each, keep_s=keep, start_s=i * each))
    length = sum(c.keep_s for c in chunks)
    fit = None
    spare = length / pack.shot_s
    if chosen == VideoMode.first_last_frame and 1.01 < spare <= MAX_SPEEDUP:
        length = fit = pack.shot_s
    return TakePlan(provider=provider.info.id, mode=chosen, chunks=chunks, head_s=head, fit_s=fit,
                    tail_s=round(max(0.0, length - core), 3))  # fmt: skip


def _motion(spec: ShotSpec, corrections: list[str]) -> tuple[str, str]:
    """The motion prompt, and a plainer one with only camera and action."""
    camera = CAMERA_WORDS.get(spec.camera_move, "")
    action = [f"{b.character.title()}: {b.action}" for b in spec.blocking if b.action.strip()]
    base = [camera, "; ".join(action) or spec.description,
            DIRECTION_WORDS.get(spec.movement_direction, "")]  # fmt: skip
    speech = [f"{d.character.title()} says: “{d.line.strip()}”" for d in spec.dialogue]
    looks = [f"{e.character.title()} looks {e.looks.replace('_', ' ')}"
             for e in spec.eyelines if e.looks != "none"]  # fmt: skip
    full = _sentence(
        *base, "; ".join(looks),
        f"{'; '.join(speech)}. Their lips move naturally with the words" if speech else "",
        f"Mood: {spec.mood}" if spec.mood else "",
        f"Must show: {'; '.join(c.strip().rstrip('.') for c in corrections)}" if corrections else "",
        "One continuous shot at normal speed", STEADY,
    )  # fmt: skip
    return full, _sentence(*base, "One continuous shot at normal speed", STEADY)


def build_take_pack(session: Session, project: Project, shot: Shot, *,
                    available: list[str] | None = None, mode: str = "auto",
                    corrections: list[str] | None = None) -> TakePack:  # fmt: skip
    scene = session.get(Scene, shot.scene_id)
    spec = parse_spec(shot) or ShotSpec()
    look = project_look(project.look)
    kind = classify(spec)
    prompt, plain = _motion(spec, corrections or [])
    still = build_pack(session, None, project, Target(target="keyframe", shot_id=shot.id))
    negative = ", ".join(p for p in (look.avoid.strip(), BASE_NEGATIVE, MOTION_NEGATIVE) if p)

    refs: list[TakeRef] = []
    hints: list[str] = []

    def add(asset: Asset | None, role: str, label: str) -> bool:
        if asset is None or not asset.path:
            return False
        refs.append(TakeRef(asset_id=asset.id, role=role, label=label, mime_type=asset.mime_type))
        if asset.stale:
            hints.append(f"The {label.lower()} is out of date: remake it before spending on takes.")
        return True

    def active(asset_kind: AssetKind, slot: str | None = None) -> Asset | None:
        return _active(session, project.id, asset_kind, slot, shot_id=shot.id)

    if not add(active(AssetKind.keyframe, "first"), "first_frame", "First keyframe"):
        hints.append(
            "No first keyframe yet: a take made from words alone won't match its neighbours."
        )
    if spec.camera_move in MOVING:
        add(active(AssetKind.keyframe, "last"), "last_frame", "Last keyframe")
    add(active(AssetKind.blockout_video), "blockout", "Blockout (motion and timing)")
    add(active(AssetKind.control_pass, "depth"), "depth", "Blockout depth pass")
    characters = _entries(session, project.id, "character")
    for name in _people_in_frame(session, project.id, shot, spec, set(characters)):
        sheet = _active(session, project.id, AssetKind.reference_character, f"{name}:sheet")
        if sheet and sheet.path:
            refs.append(TakeRef(asset_id=sheet.id, role="character", label=f"{name.title()} sheet",
                                mime_type=sheet.mime_type))  # fmt: skip

    pack = TakePack(
        shot_id=shot.id, scene_id=scene.id, title=f"Shot {scene.index + 1}.{shot.index + 1} · take",
        shot_kind=kind, prompt=prompt, plain_prompt=plain,
        full_prompt=_sentence(still.prompt, prompt.replace(f" {STEADY}.", "")), negative=negative, refs=refs,
        shot_s=shot.duration_s, make_s=float(math.ceil(shot.duration_s + TAIL_S)), hints=hints,
    )  # fmt: skip
    pack.suggestions = suggest(session, project, pack, available or [], mode)
    return pack


def suggest(session: Session, project: Project, pack: TakePack, available: list[str],
            mode: str = "auto") -> list[Suggestion]:  # fmt: skip
    """Every model for this shot, best first, with price, readiness and why."""
    won = wins(session).get(pack.shot_kind, Counter())
    out, unfit = [], []
    for provider_id, reason in rank(pack.shot_kind, won):
        provider = registry.adapter(provider_id)
        if not isinstance(provider, VideoProvider):
            continue
        item = Suggestion(provider=provider_id, name=provider.info.name, reason=reason,
                          wins=won[provider_id])  # fmt: skip
        try:
            plan = plan_take(provider, pack, mode=mode)
            item.mode, item.estimate_usd = plan.mode, round(cost(provider, project, plan), 2)
            if provider_id not in available:
                keys = ", ".join(provider.info.secrets)
                item.problem = provider.problem() or f"Add {keys} in Settings"
        except ProviderError as exc:
            item.problem = str(exc)
        item.ready = item.problem is None
        if item.mode and not _fits_shape(provider, project):
            item.reason = f"only makes {' or '.join(provider.info.aspect_ratios)}: would be cropped"
            unfit.append(item)
        else:
            out.append(item)
    placeholder = [i for i in out if i.provider == "mock-video"]
    return [i for i in out if i not in placeholder] + unfit + placeholder


def ref_paths(refs: list[TakeRef], resolve) -> dict[str, Path]:
    return {r.role: resolve(r.asset_id) for r in refs if r.role != "character"}
