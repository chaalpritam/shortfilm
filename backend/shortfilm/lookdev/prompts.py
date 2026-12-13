"""Prompt packs: everything needed to make one image, by API or by hand.

A pack names its target (look frame, character sheet, location view or shot keyframe), the
asset kind and slot the image belongs in, a prompt assembled from the look bible, the Bible,
the shot spec, continuity and the blockout staging, and the reference images to attach with
their roles. The same pack drives the generation jobs and the Midjourney copy-paste flow, so
both describe the shot the same way.
"""

import re
import shutil
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints
from sqlmodel import Session, select

from shortfilm.assets import create_asset
from shortfilm.breakdown.lint import parse_spec
from shortfilm.breakdown.spec import ShotSpec
from shortfilm.lookdev.look import Look, project_look
from shortfilm.models import Asset, AssetKind, BibleEntry, Project, Scene, Shot
from shortfilm.storage import ProjectStorage as Storage

TargetKind = Literal["look", "character", "location", "keyframe"]
CHARACTER_VIEWS = ("sheet", "face")
LOCATION_VIEWS = ("establishing", "reverse")
FRAMES = ("first", "last")
LOOK_FRAMES = 3
BASE_NEGATIVE = "text, captions, subtitles, watermark, logo, split screen, extra limbs"

SIZE_WORDS = {
    "extreme_wide": "extreme wide shot", "wide": "wide shot", "full": "full shot",
    "medium_wide": "medium wide shot", "medium": "medium shot",
    "medium_close": "medium close-up", "close": "close-up", "extreme_close": "extreme close-up",
    "insert": "insert shot", "over_the_shoulder": "over-the-shoulder shot", "two_shot": "two-shot",
}  # fmt: skip
ANGLE_WORDS = {
    "eye_level": "eye level", "high": "high angle", "low": "low angle",
    "birds_eye": "bird's-eye view", "worms_eye": "worm's-eye view", "dutch": "dutch angle",
    "overhead": "overhead", "pov": "point of view",
}  # fmt: skip


class Target(BaseModel):
    target: TargetKind
    index: int = 0  # look frames
    entry_id: str | None = None  # character / location
    view: str | None = None  # character / location view
    shot_id: str | None = None  # keyframe
    frame: str = "first"  # keyframe: first or last
    # Keyframe: what a review said the next attempt must show (see shortfilm.qa).
    corrections: list[Annotated[str, StringConstraints(max_length=400)]] = Field([], max_length=8)


class Ref(BaseModel):
    asset_id: str
    role: Literal["composition", "character", "location", "style"]
    label: str
    mime_type: str | None = None


class PromptPack(BaseModel):
    target: Target
    title: str
    kind: AssetKind
    slot: str
    scene_id: str | None = None
    shot_id: str | None = None
    prompt: str
    negative: str
    midjourney: str
    refs: list[Ref] = []
    people: list[str] = []  # characters in frame (keyframes)
    hints: list[str] = []  # what would make this better, e.g. "No sheet for MAYA yet"


class PackError(ValueError):
    pass


def mj_aspect(aspect_ratio: str) -> str:
    """Midjourney wants whole numbers: 2.39:1 → 43:18."""
    try:
        w, h = (Fraction(x) for x in aspect_ratio.split(":"))
        r = (w / h).limit_denominator(20)
        return f"{r.numerator}:{r.denominator}"
    except (ValueError, ZeroDivisionError):
        return "16:9"


def _sentence(*parts: str) -> str:
    return " ".join(p.strip().rstrip(".") + "." for p in parts if p and p.strip())


def _midjourney(prompt: str, negative: str, aspect_ratio: str) -> str:
    text = " ".join(prompt.split())
    return f"{text} --ar {mj_aspect(aspect_ratio)} --style raw" + (
        f" --no {negative}" if negative else ""
    )


def _active(session: Session, project_id: str, kind: AssetKind, slot: str | None = None,
            shot_id: str | None = None) -> Asset | None:  # fmt: skip
    stmt = select(Asset).where(Asset.project_id == project_id, Asset.kind == kind, Asset.is_active)
    if slot is not None:
        stmt = stmt.where(Asset.slot == slot)
    if shot_id is not None:
        stmt = stmt.where(Asset.shot_id == shot_id)
    return session.exec(stmt.order_by(Asset.slot)).first()


def _style_ref(session: Session, project_id: str) -> Ref | None:
    frame = _active(session, project_id, AssetKind.look_frame)
    if frame:
        return Ref(asset_id=frame.id, role="style", label=f"Look frame ({frame.slot})",
                   mime_type=frame.mime_type)  # fmt: skip
    return None


def _entries(session: Session, project_id: str, kind: str) -> dict[str, BibleEntry]:
    rows = session.exec(select(BibleEntry).where(BibleEntry.project_id == project_id))
    return {e.name.upper(): e for e in rows if e.kind == kind}


def _scene_for_location(session: Session, project_id: str, name: str) -> Scene | None:
    scenes = list(
        session.exec(select(Scene).where(Scene.project_id == project_id).order_by(Scene.index))
    )
    name = name.upper()
    return next((s for s in scenes if (s.location or "").upper() == name), None) or next(
        (s for s in scenes if name in (s.location or s.heading or "").upper()), None
    )


def _look_negative(look: Look) -> str:
    return ", ".join(p for p in (look.avoid.strip(), BASE_NEGATIVE) if p)


# ---------- targets ----------


def _look_pack(session: Session, project: Project, t: Target, look: Look) -> PromptPack:
    scenes = list(
        session.exec(select(Scene).where(Scene.project_id == project.id).order_by(Scene.index))
    )
    scene = scenes[t.index % len(scenes)] if scenes else None
    hints = [] if not look.is_empty() else ["Fill in the look (style, palette, film stock) first."]
    prompt = _sentence(
        "Cinematic film still that sets the visual style of a short film",
        f"Setting: {scene.heading}" if scene and scene.heading else "",
        scene.synopsis if scene else "",
        f"Style: {look.phrase()}" if look.phrase() else "",
    )
    negative = _look_negative(look)
    return PromptPack(
        target=t, title=f"Look frame {t.index + 1}", kind=AssetKind.look_frame,
        slot=f"frame-{t.index + 1}", prompt=prompt, negative=negative,
        midjourney=_midjourney(prompt, negative, project.aspect_ratio), hints=hints,
    )  # fmt: skip


def _character_pack(session: Session, project: Project, t: Target, look: Look) -> PromptPack:
    entry = session.get(BibleEntry, t.entry_id or "")
    if entry is None or entry.project_id != project.id or entry.kind != "character":
        raise PackError("Character not found")
    view = t.view or "sheet"
    if view not in CHARACTER_VIEWS:
        raise PackError(f"Character views are {', '.join(CHARACTER_VIEWS)}")
    name = entry.name.title()
    desc = entry.description.strip()
    wardrobe = str(entry.attributes.get("wardrobe") or "").strip()
    hints = (
        []
        if desc
        else [f"Describe {name} in the Bible (age, build, face, hair) for a usable sheet."]
    )
    style = ", ".join(
        p for p in (look.style, look.film_stock and f"shot on {look.film_stock}", look.era) if p
    )
    if view == "sheet":
        prompt = _sentence(
            f"Character turnaround reference sheet of {name}" + (f": {desc}" if desc else ""),
            f"Wearing {wardrobe}" if wardrobe else "",
            "Full body, front, three-quarter, side and back views of the same person, side by side, "
            "on a plain neutral grey background, even studio lighting, consistent proportions",
            f"Rendered in the film's style: {style}" if style else "",
        )
    else:
        prompt = _sentence(
            f"Close-up portrait of {name}" + (f": {desc}" if desc else ""),
            "Neutral expression, looking into the lens, soft even light, plain background",
            f"Rendered in the film's style: {style}" if style else "",
        )
    refs = []
    if view == "face" and (
        sheet := _active(
            session, project.id, AssetKind.reference_character, f"{entry.name.upper()}:sheet"
        )
    ):
        refs.append(
            Ref(
                asset_id=sheet.id,
                role="character",
                label=f"{name} sheet",
                mime_type=sheet.mime_type,
            )
        )
    if style_ref := _style_ref(session, project.id):
        refs.append(style_ref)
    negative = _look_negative(look)
    return PromptPack(
        target=t, title=f"{name} · {'turnaround sheet' if view == 'sheet' else 'face'}",
        kind=AssetKind.reference_character, slot=f"{entry.name.upper()}:{view}", prompt=prompt,
        negative=negative, midjourney=_midjourney(prompt, negative, project.aspect_ratio),
        refs=refs, hints=hints,
    )  # fmt: skip


def _location_pack(session: Session, project: Project, t: Target, look: Look) -> PromptPack:
    entry = session.get(BibleEntry, t.entry_id or "")
    if entry is None or entry.project_id != project.id or entry.kind != "location":
        raise PackError("Location not found")
    view = t.view or "establishing"
    if view not in LOCATION_VIEWS:
        raise PackError(f"Location views are {', '.join(LOCATION_VIEWS)}")
    scene = _scene_for_location(session, project.id, entry.name)
    place = entry.name.title()
    inside = (scene.int_ext or "").upper().startswith("INT") if scene else True
    time = (scene.time_of_day or "").lower() if scene else ""
    angle = (
        "Wide establishing view of the whole space, from the main camera side"
        if view == "establishing"
        else "Reverse angle: the same space seen from the opposite side, matching the establishing view"
    )
    prompt = _sentence(
        f"Empty {'interior' if inside else 'exterior'}: {place}"
        + (f", {entry.description}" if entry.description else ""),
        angle,
        f"{time} light" if time else "",
        "No people",
        f"Style: {look.phrase()}" if look.phrase() else "",
    )
    refs = []
    if view == "reverse" and (
        est := _active(
            session, project.id, AssetKind.reference_location, f"{entry.name.upper()}:establishing"
        )
    ):
        refs.append(
            Ref(
                asset_id=est.id,
                role="location",
                label=f"{place} establishing",
                mime_type=est.mime_type,
            )
        )
    if style_ref := _style_ref(session, project.id):
        refs.append(style_ref)
    hints = (
        []
        if entry.description
        else [f"Describe {place} in the Bible so the set matches the script."]
    )
    negative = _look_negative(look) + ", people"
    return PromptPack(
        target=t, title=f"{place} · {view}", kind=AssetKind.reference_location,
        slot=f"{entry.name.upper()}:{view}", prompt=prompt, negative=negative,
        midjourney=_midjourney(prompt, negative, project.aspect_ratio), refs=refs, hints=hints,
    )  # fmt: skip


POSE_WORDS = {"stand": "standing", "sit": "sitting", "walk": "walking", "reach": "reaching",
              "lean": "leaning", "point": "pointing", "crouch": "crouching", "lie": "lying down"}  # fmt: skip


def _pose_words(note: str) -> str:
    """Blockout notes end in a pose name ("Maya frame centre, stand"): make it read as prose."""
    head, _, last = note.rpartition(", ")
    return f"{head}, {POSE_WORDS[last]}" if head and last in POSE_WORDS else note


def _people_in_frame(
    session: Session, project_id: str, shot: Shot, spec: ShotSpec, known: set[str]
) -> list[str]:
    """Who the camera sees: from the blockout's staging notes, else the set, else the spec."""
    blend = _active(session, project_id, AssetKind.blockout_scene, shot_id=shot.id)
    meta = (blend.meta or {}) if blend else {}
    actors = [a["name"] for a in (meta.get("layout") or {}).get("actors") or []]
    notes = [n.lower() for n in meta.get("notes") or []]
    framed = [
        a
        for a in actors
        if any(n.startswith(f"{a.lower()} ") and " frame " in f" {n} " for n in notes)
    ]
    if framed or actors:
        return framed or actors
    # No blockout: the subjects, anyone with blocking, and anyone named in the description
    # (an over-the-shoulder shot names the shoulder).
    named = [s.upper() for s in spec.subjects] + [b.character.upper() for b in spec.blocking]
    text = spec.description.upper()
    named += [k for k in known if re.search(rf"\b{re.escape(k)}\b", text)]
    return [n for n in dict.fromkeys(named) if n in known]


def _keyframe_pack(session: Session, storage: Storage | None, project: Project, t: Target,
                   look: Look) -> PromptPack:  # fmt: skip
    shot = session.get(Shot, t.shot_id or "")
    scene = session.get(Scene, shot.scene_id) if shot else None
    if scene is None or scene.project_id != project.id:
        raise PackError("Shot not found")
    if t.frame not in FRAMES:
        raise PackError("frame must be 'first' or 'last'")
    spec = parse_spec(shot) or ShotSpec()
    characters = _entries(session, project.id, "character")
    locations = _entries(session, project.id, "location")
    people = _people_in_frame(session, project.id, shot, spec, set(characters))
    hints: list[str] = []

    def wardrobe(name: str) -> str:
        w = next((w.wardrobe for w in spec.continuity.wardrobe if w.character.upper() == name), "")
        return (
            w or str(characters[name].attributes.get("wardrobe") or "") if name in characters else w
        )

    who = []
    for name in people:
        entry = characters.get(name)
        bits = [entry.description] if entry and entry.description else []
        if w := wardrobe(name):
            bits.append(f"wearing {w}")
        bits += [
            f"holding {p.prop}"
            for p in spec.continuity.props_in_hand
            if p.character.upper() == name
        ]
        bits += [s.state for s in spec.continuity.physical_state if s.character.upper() == name]
        who.append(name.title() + (f" ({'; '.join(bits)})" if bits else ""))

    blend = _active(session, project.id, AssetKind.blockout_scene, shot_id=shot.id)
    staging = (
        [_pose_words(n) for n in ((blend.meta or {}).get("notes") or [])[1:]
         if not n.lower().endswith(" light")]
        if blend
        else []
    )  # fmt: skip
    looks = [
        f"{e.character.title()} looks {e.looks.replace('_', ' ')}"
        for e in spec.eyelines
        if e.looks != "none"
    ]
    move = spec.camera_move.replace("_", " ")
    camera = f"{SIZE_WORDS.get(spec.size, spec.size)}, {ANGLE_WORDS.get(spec.angle, spec.angle)}, {spec.lens_mm}mm lens"
    if t.frame == "last":
        camera += f", the final frame after the {move}"
    loc = locations.get((scene.location or "").upper()) if scene else None
    setting = ", ".join(p for p in (
        scene.heading if scene else "", loc.description if loc and loc.description else "",
        spec.continuity.weather,
    ) if p)  # fmt: skip
    prompt = _sentence(
        f"Cinematic film still, {camera}",
        spec.description,
        f"In frame: {'; '.join(who)}" if who else "",
        f"Must show: {'; '.join(c.strip().rstrip('.') for c in t.corrections)}"
        if t.corrections
        else "",
        f"Staging: {'; '.join(staging)}" if staging else "",
        "; ".join(looks),
        f"Setting: {setting}" if setting else "",
        f"Lighting: {spec.lighting}" if spec.lighting else "",
        f"Mood: {spec.mood}" if spec.mood else "",
        f"Style: {look.phrase()}" if look.phrase() else "",
    )

    refs: list[Ref] = []
    if storage is not None and (
        still := blockout_still(session, storage, project.id, shot, t.frame)
    ):
        refs.append(Ref(asset_id=still.id, role="composition", label="Blockout frame (composition)",
                        mime_type=still.mime_type))  # fmt: skip
    elif not blend:
        hints.append("Render the blockout first: its frame locks the composition.")
    for name in people:
        found = False
        for view in CHARACTER_VIEWS:
            if ref := _active(session, project.id, AssetKind.reference_character, f"{name}:{view}"):
                refs.append(Ref(asset_id=ref.id, role="character", label=f"{name.title()} {view}",
                                mime_type=ref.mime_type))  # fmt: skip
                found = True
        if not found:
            hints.append(
                f"No reference sheet for {name.title()} yet: faces will drift between shots."
            )
    if loc and (
        ref := _active(
            session, project.id, AssetKind.reference_location, f"{loc.name.upper()}:establishing"
        )
    ):
        refs.append(Ref(asset_id=ref.id, role="location", label=f"{loc.name.title()} establishing",
                        mime_type=ref.mime_type))  # fmt: skip
    if style_ref := _style_ref(session, project.id):
        refs.append(style_ref)
    elif look.is_empty():
        hints.append("Set the look bible so every keyframe shares one style.")
    negative = _look_negative(look)
    label = f"{scene.index + 1}.{shot.index + 1}" if scene else f"{shot.index + 1}"
    return PromptPack(
        target=t, title=f"Shot {label} · {t.frame} frame", kind=AssetKind.keyframe, slot=t.frame,
        scene_id=shot.scene_id, shot_id=shot.id, prompt=prompt, negative=negative,
        midjourney=_midjourney(prompt, negative, project.aspect_ratio), refs=refs, hints=hints,
        people=people,
    )  # fmt: skip


def build_pack(
    session: Session, storage: Storage | None, project: Project, target: Target
) -> PromptPack:
    look = project_look(project.look)
    if target.target == "look":
        return _look_pack(session, project, target, look)
    if target.target == "character":
        return _character_pack(session, project, target, look)
    if target.target == "location":
        return _location_pack(session, project, target, look)
    return _keyframe_pack(session, storage, project, target, look)


# ---------- the blockout frame as a composition reference ----------


def extract_frame(source: Path, out: Path, frame: str = "first") -> bool:
    """Save a clip's first or last frame as a picture."""
    seek = ["-sseof", "-0.05"] if frame == "last" else ["-ss", "0"]
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", *seek, "-i", str(source), "-frames:v", "1", str(out)],
        capture_output=True, check=False,
    )  # fmt: skip
    return proc.returncode == 0 and out.exists()


def blockout_still(
    session: Session, storage: Storage, project_id: str, shot: Shot, frame: str = "first"
) -> Asset | None:
    """The first (or last) frame of the shot's active blockout, kept as a ``control_pass``.

    Re-extracted when the blockout is re-rendered; lineage makes keyframes built on an older
    still go out of date.
    """
    video = _active(session, project_id, AssetKind.blockout_video, shot_id=shot.id)
    if video is None or not video.path:
        return None
    slot = f"still_{frame}"
    still = _active(session, project_id, AssetKind.control_pass, slot=slot, shot_id=shot.id)
    if still and (still.meta or {}).get("from_asset") == video.id:
        return still
    source = storage.resolve(project_id, video.path)
    out = Path(tempfile.mkdtemp(prefix="shortfilm-still-")) / f"{slot}.png"
    if not extract_frame(source, out, frame):
        shutil.rmtree(out.parent, ignore_errors=True)
        return None
    try:
        return create_asset(
            session, storage, project_id=project_id, kind=AssetKind.control_pass, slot=slot,
            scene_id=shot.scene_id, shot_id=shot.id, inputs=[video.id], source_file=out, move=True,
            mime_type="image/png", provider="ffmpeg", meta={"from_asset": video.id},
        )  # fmt: skip
    finally:
        shutil.rmtree(out.parent, ignore_errors=True)
