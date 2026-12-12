"""Film-grammar and continuity checks on a project's shot lists.

Pure functions over scenes and shot specs. Rules flag likely problems; some are deliberate
choices (a planned jump cut, a costume change), so issues are advice, not errors that block.
"""

import re
from typing import Literal

from pydantic import BaseModel, ValidationError

from shortfilm.breakdown.spec import CLOSE_SIZES, WIDE_SIZES, ShotSpec
from shortfilm.models import Scene, Shot

Severity = Literal["error", "warning", "info"]


class Issue(BaseModel):
    severity: Severity
    rule: str
    message: str
    scene_id: str
    shot_id: str | None = None


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", " ".join(text.lower().split()))


def _label(scene: Scene, shot: Shot | None = None) -> str:
    return f"{scene.index + 1}.{shot.index + 1}" if shot else f"Scene {scene.index + 1}"


def parse_spec(shot: Shot) -> ShotSpec | None:
    try:
        return ShotSpec.model_validate(shot.spec or {})
    except ValidationError:
        return None


def lint_scene(scene: Scene, shots: list[Shot]) -> list[Issue]:
    issues: list[Issue] = []
    for shot in shots:
        if parse_spec(shot) is None:
            issues.append(
                Issue(
                    severity="error",
                    rule="spec.invalid",
                    message=f"{_label(scene, shot)} has an invalid shot spec; fix it in the editor.",
                    scene_id=scene.id,
                    shot_id=shot.id,
                )
            )
    shots = [s for s in shots if parse_spec(s) is not None]
    if not shots:
        return issues
    specs = [parse_spec(s) for s in shots]

    def add(severity: Severity, rule: str, message: str, shot: Shot | None = None):
        issues.append(
            Issue(
                severity=severity,
                rule=rule,
                message=message,
                scene_id=scene.id,
                shot_id=shot.id if shot else None,
            )
        )

    has_dialogue = any(e.get("type") == "dialogue" for e in scene.elements or [])

    # ---- coverage ----
    if len(shots) > 2 and not any(s.size in WIDE_SIZES for s in specs):
        add(
            "warning",
            "coverage.no_establishing",
            f"{_label(scene)} never shows the space: add a wide.",
        )
    if has_dialogue and not any(s.size in CLOSE_SIZES for s in specs):
        add(
            "warning",
            "coverage.no_closeups",
            f"{_label(scene)} has dialogue but no close coverage.",
        )
    covered = {_norm(d.line)[:40] for s in specs for d in s.dialogue}
    for el in scene.elements or []:
        if el.get("type") != "dialogue":
            continue
        key = _norm(el.get("text", ""))[:40]
        if key and not any(key in c or c in key for c in covered if c):
            snippet = " ".join(el.get("text", "").split())[:50]
            add(
                "error",
                "coverage.dialogue_missing",
                f"{_label(scene)}: no shot covers {el.get('character', '?')}'s line “{snippet}”.",
            )

    # ---- per-shot and shot-to-shot ----
    side = None
    looks: dict[str, str] = {}
    wardrobe: dict[str, str] = {}
    for i, (shot, spec) in enumerate(zip(shots, specs, strict=True)):
        label = _label(scene, shot)
        prev_shot, prev = (shots[i - 1], specs[i - 1]) if i else (None, None)

        # 180° rule
        if spec.camera_side == "neutral":
            side = None
        elif side and spec.camera_side != side:
            add(
                "error",
                "axis.crossed",
                f"{label} jumps to side {spec.camera_side} of the line; bridge it with a neutral "
                "shot or a move across the line.",
                shot,
            )
            side = spec.camera_side
        else:
            side = spec.camera_side

        # Eyelines
        singles = [e for e in spec.eyelines if e.looks in ("left", "right")]
        for eye in singles:
            before = looks.get(eye.character)
            if before and before != eye.looks and spec.camera_side != "neutral":
                add(
                    "warning",
                    "eyeline.inconsistent",
                    f"{label}: {eye.character.title()} now looks {eye.looks}, earlier {before}.",
                    shot,
                )
            looks[eye.character] = eye.looks
        if prev and len(spec.subjects) == 1 and len(prev.subjects) == 1:
            a = next((e.looks for e in prev.eyelines if e.character == prev.subjects[0]), None)
            b = next((e.looks for e in spec.eyelines if e.character == spec.subjects[0]), None)
            talking = bool(prev.dialogue or spec.dialogue)
            if talking and prev.subjects != spec.subjects and a == b and a in ("left", "right"):
                add(
                    "warning",
                    "eyeline.mismatch",
                    f"{label}: {prev.subjects[0].title()} and {spec.subjects[0].title()} both look "
                    f"{a}, so they won't seem to face each other.",
                    shot,
                )

        # Screen direction of movement
        if (
            prev
            and {prev.movement_direction, spec.movement_direction} == {"left", "right"}
            and spec.camera_side != "neutral"
        ):
            add(
                "warning",
                "direction.flip",
                f"{label}: movement flips from {prev.movement_direction} to "
                f"{spec.movement_direction}; the action will seem to reverse.",
                shot,
            )

        # Jump cut (same size, same subjects, no move)
        if (
            prev
            and spec.size == prev.size
            and sorted(spec.subjects) == sorted(prev.subjects)
            and spec.camera_move == prev.camera_move == "static"
            and spec.angle == prev.angle
        ):
            add(
                "warning",
                "cut.jump",
                f"{label} is the same framing as {_label(scene, prev_shot)}: change size or angle "
                "by at least 30° to avoid a jump cut.",
                shot,
            )

        # Duration vs dialogue
        words = sum(len(d.line.split()) for d in spec.dialogue)
        if words and words / max(spec.duration_s, 0.1) > 3.5:
            add(
                "warning",
                "timing.dialogue_too_fast",
                f"{label}: {words} words in {spec.duration_s:g}s; allow about "
                f"{words / 2.5 + 0.5:.1f}s.",
                shot,
            )
        if spec.duration_s < 1.0:
            add("info", "timing.very_short", f"{label} is under a second.", shot)
        elif spec.duration_s > 20:
            add(
                "info",
                "timing.very_long",
                f"{label} runs {spec.duration_s:g}s; consider splitting.",
                shot,
            )

        # Continuity: wardrobe changes within a scene
        for w in spec.continuity.wardrobe:
            before = wardrobe.get(w.character)
            if before and _norm(before) != _norm(w.wardrobe):
                add(
                    "warning",
                    "continuity.wardrobe_change",
                    f"{label}: {w.character.title()}'s wardrobe changes mid-scene "
                    f"(“{before}” → “{w.wardrobe}”).",
                    shot,
                )
            wardrobe[w.character] = w.wardrobe

        # Who is this?
        known = set(scene.characters or [])
        for subject in spec.subjects:
            if known and subject not in known and subject.isupper() and len(subject.split()) <= 3:
                add(
                    "info",
                    "continuity.unknown_subject",
                    f"{label}: {subject.title()} is not in this scene's script.",
                    shot,
                )
    return issues


def lint_across_scenes(scenes: list[Scene], shots_by_scene: dict[str, list[Shot]]) -> list[Issue]:
    """Continuity across cuts: wardrobe should not change between CONTINUOUS scenes."""
    issues = []
    prev_end: dict[str, str] = {}
    for scene in scenes:
        shots = shots_by_scene.get(scene.id, [])
        if not shots:
            prev_end = {}
            continue
        first, last = parse_spec(shots[0]), parse_spec(shots[-1])
        if first is None or last is None:
            prev_end = {}
            continue
        if scene.time_of_day in {"CONTINUOUS", "SAME", "MOMENTS LATER"}:
            for w in first.continuity.wardrobe:
                before = prev_end.get(w.character)
                if before and _norm(before) != _norm(w.wardrobe):
                    issues.append(
                        Issue(
                            severity="warning",
                            rule="continuity.wardrobe_across_cut",
                            message=f"{_label(scene, shots[0])}: scene is continuous but "
                            f"{w.character.title()}'s wardrobe changed (“{before}” → “{w.wardrobe}”).",
                            scene_id=scene.id,
                            shot_id=shots[0].id,
                        )
                    )
        prev_end = {w.character: w.wardrobe for w in last.continuity.wardrobe}
    return issues
