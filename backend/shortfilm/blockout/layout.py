"""Turn a scene's shot specs into blockout layouts: where everyone stands, where the camera is.

Pure Python (no Blender), so it is fast and testable. ``build_shot.py`` inside Blender only
builds what a :class:`ShotLayout` describes.

Conventions: metres, +z up, yaw in degrees with 0 = facing +x. Staging is solved once per scene
so characters keep their places from shot to shot, and the **line of action** runs between
the scene's two main characters. Side A of the line is the side from which the first of them
appears on the left of frame, matching the eyeline convention used by the breakdown.
"""

import math
import random
import re
from collections import Counter
from collections.abc import Sequence
from itertools import pairwise
from typing import Literal

from pydantic import BaseModel

from shortfilm.blockout.sets import Mark, SetTemplate, pick_set
from shortfilm.breakdown.spec import CLOSE_SIZES, ShotSpec

Vec3 = tuple[float, float, float]
SENSOR_MM = 36.0
LAYOUT_VERSION = 1

# Visible frame height (m) at the subject for each shot size.
FRAME_HEIGHT = {
    "extreme_close": 0.13, "close": 0.32, "medium_close": 0.55, "over_the_shoulder": 0.7,
    "medium": 0.9, "two_shot": 1.0, "medium_wide": 1.35, "full": 2.2, "wide": 3.6,
    "extreme_wide": 9.0, "insert": 0.28,
}  # fmt: skip
EYE = {"stand": 0.93, "sit": 0.68, "lean": 0.86, "crouch": 0.52, "lie": 0.14, "walk": 0.93,
       "reach": 0.9, "point": 0.93}  # fmt: skip
BEAUTY_COLORS = [
    (0.78, 0.36, 0.3), (0.3, 0.5, 0.78), (0.42, 0.66, 0.35), (0.8, 0.66, 0.28),
    (0.58, 0.42, 0.74), (0.3, 0.66, 0.66), (0.82, 0.5, 0.62), (0.55, 0.55, 0.55),
]  # fmt: skip
MASK_COLORS = [
    (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 1.0, 0.0),
    (1.0, 0.0, 1.0), (0.0, 1.0, 1.0), (1.0, 0.5, 0.0), (0.5, 0.0, 1.0),
]  # fmt: skip

WALK = re.compile(
    r"\b(walk|walks|walking|cross|crosses|step|steps|enter|enters|exit|exits|leave|leaves|"
    r"approach|approaches|run|runs|runs|heads?|moves?|goes|hurries|storms?|paces?|strides?)\b"
)
SIT = re.compile(r"\b(sits?|sitting|seated|takes a seat|slumps|perches)\b")
STAND = re.compile(r"\b(stands?|rises?|gets up|stands up|jumps up)\b")
REACH = re.compile(
    r"\b(reach|reaches|grabs?|picks? up|slides?|hands?|gives?|takes?|wipes?|pours?|opens?|"
    r"offers?|places?|puts?|sets? down|pushes|writes?|lifts?|holds? out)\b"
)
LEAN = re.compile(r"\bleans?\b")
POINT = re.compile(r"\bpoints?\b")
CROUCH = re.compile(r"\b(crouch|crouches|kneels?|squats?)\b")
LIE = re.compile(r"\b(lies|lying|lie down|collapses|sprawled)\b")
ENTER = re.compile(r"\b(enter|enters|comes in|walks in)\b")
EXIT = re.compile(r"\b(exit|exits|leave|leaves|walks out|steps out|goes out)\b")


# ---------- the layout Blender builds ----------


class BoxSpec(BaseModel):
    name: str
    shape: Literal["box", "cylinder"] = "box"
    size: Vec3
    location: Vec3
    rotation_z: float = 0.0
    color: Vec3


class ActorKey(BaseModel):
    frame: int
    x: float
    y: float
    yaw: float
    pose: str = "stand"  # stand | sit | walk | reach | lean | point | crouch | lie
    talking: bool = False


class ActorSpec(BaseModel):
    name: str
    color: Vec3
    mask_color: Vec3
    height: float = 1.72
    prop: str | None = None
    keys: list[ActorKey]


class CamKey(BaseModel):
    frame: int
    location: Vec3
    target: Vec3
    lens_mm: float
    roll: float = 0.0


class LightSpec(BaseModel):
    name: str
    kind: Literal["sun", "area", "point", "spot"]
    location: Vec3
    target: Vec3 = (0.0, 0.0, 0.0)
    color: Vec3 = (1.0, 1.0, 1.0)
    energy: float = 100.0  # watts; sun: strength
    size: float = 0.5


class ShotLayout(BaseModel):
    version: int = LAYOUT_VERSION
    label: str = ""
    heading: str = ""
    set_name: str
    fps: int = 24
    frames: int
    width: int = 640
    height: int = 360
    sensor_mm: float = SENSOR_MM
    boxes: list[BoxSpec]
    actors: list[ActorSpec]
    camera: list[CamKey]
    lights: list[LightSpec]
    world_color: Vec3 = (0.05, 0.05, 0.06)
    world_strength: float = 1.0
    notes: list[str] = []  # plain-language camera and staging notes for later prompts


# ---------- small vector helpers ----------


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b, strict=True))


def _add(a, b):
    return tuple(x + y for x, y in zip(a, b, strict=True))


def _mul(a, k: float):
    return tuple(x * k for x in a)


def _norm(a):
    length = math.sqrt(sum(x * x for x in a)) or 1.0
    return tuple(x / length for x in a)


def _dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _yaw_vec(yaw: float) -> tuple[float, float]:
    return (math.cos(math.radians(yaw)), math.sin(math.radians(yaw)))


def _yaw_to(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))


def camera_basis(location: Vec3, target: Vec3, roll: float = 0.0):
    """Forward, right and up unit vectors of a camera looking at ``target``."""
    f = _norm(_sub(target, location))
    up_world = (0.0, 0.0, 1.0) if abs(f[2]) < 0.999 else (0.0, 1.0, 0.0)
    r = _norm((f[1] * up_world[2] - f[2] * up_world[1],
               f[2] * up_world[0] - f[0] * up_world[2],
               f[0] * up_world[1] - f[1] * up_world[0]))  # fmt: skip
    u = (r[1] * f[2] - r[2] * f[1], r[2] * f[0] - r[0] * f[2], r[0] * f[1] - r[1] * f[0])
    if roll:
        c, s = math.cos(math.radians(roll)), math.sin(math.radians(roll))
        r, u = _add(_mul(r, c), _mul(u, s)), _add(_mul(u, c), _mul(r, -s))
    return f, r, u


def project(point: Vec3, cam: CamKey, aspect: float) -> tuple[float, float, float]:
    """Screen position of ``point``: x, y in -1..1 (right/up positive) and depth in metres."""
    f, r, u = camera_basis(cam.location, cam.target, cam.roll)
    v = _sub(point, cam.location)
    depth = _dot(v, f)
    if depth <= 1e-6:
        return (math.inf, math.inf, depth)
    half_w = SENSOR_MM / 2 / cam.lens_mm
    half_h = half_w / aspect
    return (_dot(v, r) / depth / half_w, _dot(v, u) / depth / half_h, depth)


# ---------- staging ----------


class Place(BaseModel):
    x: float
    y: float
    yaw: float = 0.0
    pose: str = "stand"
    mark: str | None = None


class SceneInfo(BaseModel):
    heading: str = ""
    int_ext: str = ""
    location: str = ""
    time_of_day: str = ""
    characters: list[str] = []
    scene_number: str = ""
    # Characters who are only heard here (every line V.O./O.S., never in the action).
    offscreen: list[str] = []


class StagingContext(BaseModel):
    """Project-wide facts that keep the blockout consistent between scenes."""

    character_order: list[str] = []  # stable colour per character
    heights: dict[str, float] = {}
    fps: int = 24
    width: int = 640
    height: int = 360
    sun_azimuth: float = 140.0


def _sentences_about(text: str, name: str) -> list[str]:
    pattern = re.compile(rf"\b{re.escape(name)}\b", re.IGNORECASE)
    return [s for s in re.split(r"(?<=[.!?])\s+", text) if pattern.search(s)]


def _about(text: str, name: str) -> str:
    """A paragraph narrowed to the sentences that mention ``name`` (if any do)."""
    return " ".join(_sentences_about(text, name)) or text


def _actions(spec: ShotSpec, name: str) -> list[str]:
    beats = [f"{_about(b.action, name)} {b.position}" for b in spec.blocking if b.character == name]
    return beats + _sentences_about(spec.description, name)


def present_characters(
    info: SceneInfo, specs: Sequence[ShotSpec], also_known: Sequence[str] = ()
) -> list[str]:
    """Characters physically in the scene: framed, given blocking, or named in the action.

    Someone who is only heard (every line V.O. or O.S.) is not placed in the set.
    """
    known = {c.upper() for c in (*info.characters, *also_known)}
    for spec in specs:
        known |= {d.character for d in spec.dialogue} | {b.character for b in spec.blocking}
    known -= {c.upper() for c in info.offscreen}
    order: list[str] = []
    for spec in specs:
        named = [n for n in sorted(known) if _sentences_about(spec.description, n)]
        for name in [*spec.subjects, *(b.character for b in spec.blocking), *named]:
            if name in known and name not in order:
                order.append(name)
    return order


def main_pair(present: list[str], specs: Sequence[ShotSpec]) -> list[str]:
    """The two characters the line of action runs between: most lines, then first seen."""
    lines = Counter(d.character for s in specs for d in s.dialogue if d.character in present)
    ranked = sorted(present, key=lambda c: (-lines[c], present.index(c)))
    return ranked[:2]


def initial_staging(
    info: SceneInfo, specs: Sequence[ShotSpec], st: SetTemplate, also_known: Sequence[str] = ()
):
    present = present_characters(info, specs, also_known)
    places: dict[str, Place] = {}
    taken: set[str] = set()

    def free_mark(mark: Mark) -> Mark | None:
        if mark.name not in taken:
            return mark
        sibling = st.mark(f"{mark.name}_2")
        return sibling if sibling and sibling.name not in taken else None

    for name in present:
        for spec in specs:
            # Where someone walks *to* is not where they start (but an entrance ends at
            # their place, which is where they are staged).
            texts = [a for a in _actions(spec, name)
                     if ENTER.search(a.lower()) or not (EXIT.search(a.lower()) or WALK.search(a.lower()))]  # fmt: skip
            hits = [st.match_mark(a) for a in texts]
            mark = next((free_mark(m) for m in hits if m and free_mark(m)), None)
            if mark:
                # Someone who enters starts at their destination; the entrance is animated.
                places[name] = Place(x=mark.x, y=mark.y, pose=mark.pose, mark=mark.name)
                taken.add(mark.name)
                break

    centre = st.mark("centre") or Mark("centre", 0.0, 0.0)
    for name in present:
        if name in places:
            continue
        anchor = next((p for p in places.values()), None)
        if anchor is None:
            places[name] = Place(x=centre.x, y=centre.y)
            continue
        # Stand at conversation distance from the first placed person, towards the centre.
        away = _norm((centre.x - anchor.x, centre.y - anchor.y))
        if abs(away[0]) < 1e-6 and abs(away[1]) < 1e-6:
            away = (1.0, 0.0)
        offset = 1.3 + 0.4 * (len(places) - 1)
        places[name] = Place(x=anchor.x + away[0] * offset, y=anchor.y + away[1] * offset)

    for name, place in places.items():
        mark = st.mark(place.mark) if place.mark else None
        place.yaw = (
            mark.yaw
            if mark and mark.yaw is not None
            else _face_partner(name, places, (place.x, place.y))
        )
    return present, places


def _face_partner(name: str, places: dict[str, Place], at: tuple[float, float]) -> float:
    others = [(n, p) for n, p in places.items() if n != name]
    if not others:
        return -90.0  # towards the open side of the set
    _, near = min(others, key=lambda np: math.dist(at, (np[1].x, np[1].y)))
    return _yaw_to(at, (near.x, near.y))


# ---------- the camera ----------


def _eye(place: Place, height: float) -> Vec3:
    return (place.x, place.y, height * EYE.get(place.pose, 0.93))


def _vfov(lens: float, aspect: float) -> float:
    return 2 * math.atan(SENSOR_MM / aspect / 2 / lens)


def _hfov(lens: float) -> float:
    return 2 * math.atan(SENSOR_MM / 2 / lens)


class _Line:
    """Line of action between the main pair; ``side_vec`` points to the camera side."""

    def __init__(self, pair: list[str], places: dict[str, Place]):
        if len(pair) >= 2:
            a, b = places[pair[0]], places[pair[1]]
            self.u = _norm((b.x - a.x, b.y - a.y))
            self.mid = ((a.x + b.x) / 2, (a.y + b.y) / 2)
        elif pair:
            p = places[pair[0]]
            self.u = _yaw_vec(p.yaw)
            self.mid = (p.x, p.y)
        else:
            self.u, self.mid = (1.0, 0.0), (0.0, 0.0)
        self.n = (-self.u[1], self.u[0])  # left of u

    def side_vec(self, side: str) -> tuple[float, float] | None:
        if side == "A":
            return (-self.n[0], -self.n[1])
        if side == "B":
            return self.n
        return None


def _place_camera(
    spec: ShotSpec,
    subjects: list[str],
    places: dict[str, Place],
    heights: dict[str, float],
    line: _Line,
    st: SetTemplate,
    aspect: float,
    notes: list[str],
    path: tuple[tuple[float, float], tuple[float, float]] | None = None,
) -> CamKey:
    """Camera for the first frame. ``path`` is the main subject's walk, if they move."""
    lens = float(spec.lens_mm)
    size = spec.size
    frame_h = FRAME_HEIGHT.get(size, 0.9)
    side = line.side_vec(spec.camera_side)
    h = lambda n: heights.get(n, 1.72)

    def partner_of(name: str) -> str | None:
        others = [n for n in places if n != name]
        if not others:
            return None
        return min(others, key=lambda o: math.dist((places[o].x, places[o].y),
                                                   (places[name].x, places[name].y)))  # fmt: skip

    if not subjects:  # empty room / establishing with nobody yet
        target = (st.mark("centre").x if st.mark("centre") else 0.0,
                  st.mark("centre").y if st.mark("centre") else 0.0, 1.1)  # fmt: skip
        v = side or (0.0, -1.0)
        d = max(frame_h / 2 / math.tan(_vfov(lens, aspect) / 2), 4.0)
        loc = (target[0] + v[0] * d, target[1] + v[1] * d, 1.6)
        return CamKey(frame=1, location=loc, target=target, lens_mm=lens)

    s = subjects[0]
    sp = places[s]
    s_eye = _eye(sp, h(s))
    facing = _yaw_vec(sp.yaw)

    # Over the shoulder: the camera sits behind the partner's shoulder on the camera side.
    if size == "over_the_shoulder" and (fg := partner_of(s)) and fg not in subjects[:1]:
        fp = places[fg]
        f_eye = _eye(fp, h(fg))
        back = _norm((fp.x - sp.x, fp.y - sp.y))
        sv = side or line.side_vec("A")
        # Close behind and just beside their head, so the shoulder fills a third of frame.
        loc = (f_eye[0] + back[0] * 0.75 + sv[0] * 0.24,
               f_eye[1] + back[1] * 0.75 + sv[1] * 0.24, f_eye[2] + 0.08)  # fmt: skip
        target = (s_eye[0], s_eye[1], s_eye[2] - 0.08)
        notes.append(f"Over {fg.title()}'s shoulder onto {s.title()}")
        return CamKey(frame=1, location=loc, target=target, lens_mm=lens)

    if spec.angle == "pov" and (pv := partner_of(s)):
        p_eye = _eye(places[pv], h(pv))
        notes.append(f"{pv.title()}'s point of view")
        return CamKey(frame=1, location=p_eye, target=s_eye, lens_mm=lens)

    group = [n for n in subjects if n in places]
    if size in ("two_shot", "wide", "extreme_wide", "full", "medium_wide") and len(group) > 1:
        xs = [places[n].x for n in group]
        ys = [places[n].y for n in group]
        centre = (sum(xs) / len(xs), sum(ys) / len(ys))
        v = side or _norm(_mul(_add(*[_yaw_vec(places[n].yaw) for n in group[:2]]), 1.0))
        if abs(v[0]) < 1e-3 and abs(v[1]) < 1e-3:
            v = (-line.u[0], -line.u[1])
        right = (v[1], -v[0])
        spread = max(
            _dot((x - centre[0], y - centre[1]), right) for x, y in zip(xs, ys, strict=True)
        )
        width_needed = 2 * spread + 1.2
        d_w = width_needed / 2 / math.tan(_hfov(lens) / 2)
        d_h = frame_h / 2 / math.tan(_vfov(lens, aspect) / 2)
        d = max(d_w, d_h)
        eye_z = sum(_eye(places[n], h(n))[2] for n in group) / len(group)
        target_z = (
            eye_z - 0.2 * frame_h
            if size in ("two_shot", "medium_wide")
            else min(eye_z, max(frame_h / 2 - 0.1, 0.9))
        )
        target = (centre[0], centre[1], target_z)
        horiz = v
    elif size == "insert":
        hand_z = 1.0 if sp.pose != "sit" else 0.78
        target = (sp.x + facing[0] * 0.38, sp.y + facing[1] * 0.38, hand_z)
        horiz = _norm(_add(side or (0.0, 0.0), facing)) if side else facing
        d = frame_h / 2 / math.tan(_vfov(lens, aspect) / 2)
        loc = _add(target, (horiz[0] * d * 0.7, horiz[1] * d * 0.7, d * 0.7))
        notes.append(f"Insert on {s.title()}'s hands")
        return CamKey(frame=1, location=loc, target=target, lens_mm=lens)
    else:
        if side:
            horiz = _norm((side[0] + facing[0] * 0.9, side[1] + facing[1] * 0.9))
        else:
            horiz = facing  # on the line: straight down their eyeline
        d = frame_h / 2 / math.tan(_vfov(lens, aspect) / 2)
        if size in ("full", "wide", "extreme_wide"):
            target = (sp.x, sp.y, max(frame_h / 2 - 0.12, 0.9) if size == "full" else 1.1)
        else:
            target = (sp.x, sp.y, s_eye[2] - 0.17 * frame_h)
        if path and math.dist(*path) > 0.3:
            horiz, target, d = _walk_framing(spec, path, side, line, target, d, lens, aspect)

    if size == "extreme_wide":
        d = max(d, (st.width * 0.85 if st.interior else 22.0) / 2 / math.tan(_hfov(lens) / 2))

    # Camera height from the angle.
    eye_z = s_eye[2] if size in CLOSE_SIZES or size == "medium" else 1.55
    roll = 0.0
    if spec.angle == "high":
        cam_z = eye_z + max(1.0, d * 0.5)
    elif spec.angle == "low":
        cam_z = max(0.35, eye_z - max(0.8, d * 0.4))
    elif spec.angle == "overhead":
        loc = (target[0] + horiz[0] * 0.01, target[1] + horiz[1] * 0.01, target[2] + d)
        return CamKey(frame=1, location=loc, target=target, lens_mm=lens)
    else:
        cam_z = eye_z
        if spec.angle == "dutch":
            roll = 12.0 if spec.camera_side != "B" else -12.0
    if size == "extreme_wide" and not st.interior:
        cam_z = max(cam_z, 4.0)
    dz = cam_z - target[2]
    dh = math.sqrt(max(d * d - dz * dz, 0.25))
    loc = (target[0] + horiz[0] * dh, target[1] + horiz[1] * dh, cam_z)
    cam = CamKey(frame=1, location=loc, target=target, lens_mm=lens, roll=roll)

    # Look room: push the subject away from the side they look towards.
    if len(group) <= 1 and size not in ("wide", "extreme_wide", "full"):
        _, r, _ = camera_basis(cam.location, cam.target)
        look = _dot((facing[0], facing[1], 0.0), r)
        if abs(look) > 0.2:
            shift = 0.12 * frame_h * aspect * (1 if look > 0 else -1)
            cam.target = _add(cam.target, _mul((r[0], r[1], 0.0), shift))
    return cam


FOLLOW_MOVES = ("pan", "steadicam", "truck", "handheld", "dolly")


def _walk_framing(spec, path, side, line, target, d, lens, aspect):
    """Shoot a walk side-on (or head-on if asked), framing the whole path for a static camera."""
    (x0, y0), (x1, y1) = path
    dv = _norm((x1 - x0, y1 - y0))
    perp_a, perp_b = (-dv[1], dv[0]), (dv[1], -dv[0])
    want = spec.movement_direction
    if want == "toward_camera":
        horiz = dv
    elif want == "away_from_camera":
        horiz = (-dv[0], -dv[1])
    elif want in ("left", "right"):
        # The camera's right vector is (-h.y, h.x); pick the side that makes the move read right.
        sign = 1 if want == "right" else -1
        horiz = perp_a if _dot((-perp_a[1], perp_a[0]), dv) * sign > 0 else perp_b
    else:
        ref = side or line.side_vec("A")
        horiz = perp_a if _dot(perp_a, ref) >= 0 else perp_b
    if spec.camera_move in FOLLOW_MOVES:
        return horiz, target, d  # the camera travels with them
    mid = ((x0 + x1) / 2, (y0 + y1) / 2, target[2])
    if want in ("toward_camera", "away_from_camera"):
        return horiz, (x1, y1, target[2]) if want == "toward_camera" else (x0, y0, target[2]), d
    reach = math.dist(path[0], path[1]) + 1.0
    return horiz, mid, max(d, reach / 2 / math.tan(_hfov(lens) / 2))


def _moved(cam: CamKey, frame: int, *, scale_d: float = 1.0, dz: float = 0.0,
           shift: Vec3 = (0.0, 0.0, 0.0), target_shift: Vec3 = (0.0, 0.0, 0.0),
           lens_k: float = 1.0) -> CamKey:  # fmt: skip
    offset = _sub(cam.location, cam.target)
    loc = _add(_add(cam.target, _mul(offset, scale_d)), shift)
    loc = (loc[0], loc[1], loc[2] + dz)
    return CamKey(frame=frame, location=loc, target=_add(cam.target, target_shift),
                  lens_mm=cam.lens_mm * lens_k, roll=cam.roll)  # fmt: skip


def _camera_keys(
    spec: ShotSpec, base: CamKey, frames: int, aspect: float, follow: list[tuple[int, Vec3]],
    seed: int,
) -> list[CamKey]:  # fmt: skip
    end = max(frames, 2)
    move = spec.camera_move
    frame_h = FRAME_HEIGHT.get(spec.size, 0.9)
    _, r, _ = camera_basis(base.location, base.target)
    if move in ("push_in", "dolly"):
        keys = [_moved(base, 1, scale_d=1.15), _moved(base, end, scale_d=0.82)]
    elif move == "pull_out":
        keys = [_moved(base, 1, scale_d=0.82), _moved(base, end, scale_d=1.15)]
    elif move == "zoom":
        keys = [_moved(base, 1, lens_k=0.7), _moved(base, end)]
    elif move == "truck":
        span = _mul(r, 0.15 * frame_h * aspect + 0.4)
        keys = [_moved(base, 1, shift=_mul(span, -1), target_shift=_mul(span, -1)),
                _moved(base, end, shift=span, target_shift=span)]  # fmt: skip
    elif move == "pan" and not follow:
        keys = [_moved(base, 1, target_shift=_mul(r, -0.45 * frame_h * aspect)), _moved(base, end)]
    elif move == "tilt":
        keys = [_moved(base, 1, target_shift=(0.0, 0.0, -0.6 * frame_h)), _moved(base, end)]
    elif move == "crane":
        keys = [_moved(base, 1, dz=-min(0.9, base.location[2] - 0.4)), _moved(base, end, dz=1.6)]
    elif move == "steadicam" and not follow:
        keys = [_moved(base, 1, scale_d=1.08), _moved(base, end, scale_d=0.95)]
    else:
        keys = [base.model_copy(update={"frame": 1})]

    # Pans, steadicam and truck moves follow a walking subject.
    if follow and move in FOLLOW_MOVES:
        start = follow[0][1]
        keys = []
        for frame, pos in follow:
            delta = _sub(pos, start)
            if move == "pan":
                keys.append(_moved(base, frame, target_shift=delta))
            else:
                keys.append(_moved(base, frame, shift=delta, target_shift=delta))

    if move in ("handheld", "steadicam"):
        rng = random.Random(seed)
        amp = 0.014 if move == "handheld" else 0.005
        step = 4 if move == "handheld" else 8
        dense = []
        for frame in range(1, end + 1, step):
            k = _interp_cam(keys, frame)
            jitter = lambda a: (rng.uniform(-a, a), rng.uniform(-a, a), rng.uniform(-a, a))
            dense.append(k.model_copy(update={
                "location": _add(k.location, jitter(amp)),
                "target": _add(k.target, jitter(amp * 2.2)),
            }))  # fmt: skip
        keys = dense
    return keys


def _lerp(p, q, t: float):
    return tuple(x + (y - x) * t for x, y in zip(p, q, strict=True))


def _interp_cam(keys: list[CamKey], frame: int) -> CamKey:
    if len(keys) == 1 or frame <= keys[0].frame:
        return keys[0].model_copy(update={"frame": frame})
    for a, b in pairwise(keys):
        if a.frame <= frame <= b.frame:
            t = (frame - a.frame) / max(b.frame - a.frame, 1)
            return CamKey(frame=frame, location=_lerp(a.location, b.location, t),
                          target=_lerp(a.target, b.target, t),
                          lens_mm=a.lens_mm + (b.lens_mm - a.lens_mm) * t, roll=a.roll)  # fmt: skip
    return keys[-1].model_copy(update={"frame": frame})


# ---------- light ----------


CARRY_OVER = ("CONTINUOUS", "SAME", "LATER", "MOMENTS LATER", "CONT'D", "SAME TIME")


def resolve_times(times: Sequence[str]) -> list[str]:
    """Replace CONTINUOUS / SAME / LATER with the time of the scene before."""
    out: list[str] = []
    for t in times:
        carried = not t.strip() or t.strip().upper() in CARRY_OVER
        out.append(out[-1] if carried and out else t)
    return out


def _time_class(time_of_day: str) -> str:
    t = time_of_day.lower()
    if any(w in t for w in ("night", "midnight", "late", "2am", "3am")):
        return "night"
    if any(w in t for w in ("dusk", "sunset", "evening", "twilight", "magic hour", "golden")):
        return "dusk"
    if any(w in t for w in ("dawn", "sunrise", "first light")):
        return "dawn"
    return "day"


def _lights(spec: ShotSpec, info: SceneInfo, st: SetTemplate, ctx: StagingContext,
            focus: Vec3, cam: CamKey) -> tuple[list[LightSpec], Vec3, float, str]:  # fmt: skip
    own = spec.continuity.time_of_day
    if not own or own.strip().upper() in CARRY_OVER:
        own = info.time_of_day
    tod = _time_class(own)
    elevation = {"day": 50.0, "dusk": 9.0, "dawn": 7.0, "night": 35.0}[tod]
    az = math.radians(ctx.sun_azimuth)
    el = math.radians(elevation)
    sun_dir = (math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el))
    sun_color = {"day": (1.0, 0.96, 0.9), "dusk": (1.0, 0.62, 0.36),
                 "dawn": (1.0, 0.72, 0.5), "night": (0.55, 0.65, 1.0)}[tod]  # fmt: skip
    # Night is kept readable: a blockout has to show staging, not just mood.
    sun_strength = {"day": 4.0, "dusk": 2.6, "dawn": 2.2, "night": 0.9}[tod]
    if st.interior:
        sun_strength *= 0.6
    lights = [LightSpec(name="sun" if tod != "night" else "moon", kind="sun",
                        location=_mul(sun_dir, 20.0), color=sun_color, energy=sun_strength)]  # fmt: skip
    world = {
        "day": ((0.45, 0.55, 0.75), 0.9), "dusk": ((0.42, 0.33, 0.4), 0.6),
        "dawn": ((0.45, 0.42, 0.5), 0.6), "night": ((0.04, 0.05, 0.09), 1.0),
    }[tod]  # fmt: skip
    world_color, world_strength = world
    if st.interior:
        world_strength *= 0.45
    practical_k = 1.0 if tod == "night" or st.interior and tod != "day" else 0.35
    for i, p in enumerate(st.practicals):
        lights.append(LightSpec(name=f"practical_{i}", kind=p.kind, location=p.location,
                                target=(p.location[0], p.location[1], 0.0), color=p.color,
                                energy=p.power_w * practical_k, size=p.size))  # fmt: skip

    text = f"{spec.lighting} {spec.mood} {spec.description}".lower()
    weather = spec.continuity.weather.lower()
    if "rain" in weather or "rain" in text or "storm" in text:
        world_strength *= 0.7
    if "neon" in text:
        lights += [
            LightSpec(name="neon_pink", kind="point", location=_add(focus, (1.2, 1.0, 0.6)),
                      color=(1.0, 0.2, 0.6), energy=160),
            LightSpec(name="neon_blue", kind="point", location=_add(focus, (-1.2, 1.0, 0.4)),
                      color=(0.2, 0.5, 1.0), energy=160),
        ]  # fmt: skip
    if "headlight" in text:
        fwd, _, _ = camera_basis(cam.location, cam.target)
        src = _add(focus, (-fwd[0] * -6.0, -fwd[1] * -6.0, -focus[2] + 0.8))
        lights.append(LightSpec(name="headlights", kind="spot", location=src, target=focus,
                                color=(1.0, 0.95, 0.85), energy=4000, size=0.4))  # fmt: skip
    if "candle" in text or "firelight" in text or "fireplace" in text:
        lights.append(LightSpec(name="candle", kind="point", location=_add(focus, (0.5, 0.3, -0.5)),
                                color=(1.0, 0.6, 0.3), energy=40))  # fmt: skip
    if "flashlight" in text or "torch" in text:
        lights.append(LightSpec(name="flashlight", kind="spot", location=_add(focus, (0.2, 0, -0.4)),
                                target=_add(focus, (2.5, 0, -1.0)), energy=600, size=0.05))  # fmt: skip
    if any(w in text for w in ("backlit", "silhouette", "rim light")):
        fwd, _, _ = camera_basis(cam.location, cam.target)
        lights.append(LightSpec(name="backlight", kind="area",
                                location=_add(focus, (fwd[0] * 2.0, fwd[1] * 2.0, 0.8)),
                                target=focus, energy=500, size=1.0))  # fmt: skip
    return lights, world_color, world_strength, tod


# ---------- putting a scene together ----------


def _walk_target(name: str, text: str, place: Place, st: SetTemplate, places: dict[str, Place],
                 cam: CamKey, spec: ShotSpec) -> tuple[float, float] | None:  # fmt: skip
    if EXIT.search(text):
        door = st.match_mark(text)
        if door and door.name != place.mark:
            return (door.x, door.y)
        door = next((m for m in st.marks if "door" in m.name and m.name != place.mark), None)
        if door and place.mark != door.name:
            return (door.x, door.y)
    mark = st.match_mark(text)
    if mark and mark.name != place.mark:
        return (mark.x, mark.y)
    if place.mark and "door" in place.mark and (centre := st.mark("centre")):
        return (centre.x, centre.y)  # stepping out of a doorway into the room
    _, r, _ = camera_basis(cam.location, cam.target)
    direction = {"left": -1.0, "right": 1.0}.get(spec.movement_direction)
    if direction is not None:
        return (place.x + r[0] * 2.5 * direction, place.y + r[1] * 2.5 * direction)
    return None


def layout_scene(
    info: SceneInfo,
    specs: Sequence[ShotSpec],
    ctx: StagingContext,
    *,
    labels: Sequence[str] = (),
    seeds: Sequence[int] = (),
) -> list[ShotLayout]:
    """Lay out every shot of a scene in order (staging carries from shot to shot)."""
    st = pick_set(info.location, info.int_ext, info.heading)
    present, places = initial_staging(info, specs, st, ctx.character_order)
    pair = main_pair(present, specs)
    line = _Line(pair, places)
    aspect = ctx.width / ctx.height
    heights = {n: ctx.heights.get(n, 1.72) for n in present}
    layouts: list[ShotLayout] = []

    # People who enter during a shot are offstage (at the door) until that shot.
    entering: dict[str, int] = {}
    for i, spec in enumerate(specs):
        for name in present:
            if name not in entering and any(ENTER.search(a.lower()) for a in _actions(spec, name)):
                entering[name] = i

    for i, spec in enumerate(specs):
        notes: list[str] = []
        frames = max(1, round(spec.duration_s * ctx.fps))
        subjects = [s for s in spec.subjects if s in places]
        if not subjects:
            subjects = [n for n in places if _sentences_about(spec.description, n)]
        if not subjects:
            speakers = [d.character for d in spec.dialogue if d.character in places]
            subjects = speakers[:1] or (present if spec.size in ("wide", "extreme_wide") else [])
        start = {n: p.model_copy() for n, p in places.items()}
        visible = [n for n in present if entering.get(n, -1) <= i]
        provisional = _place_camera(spec, subjects, start, heights, line, st, aspect, [])

        # Who walks where this shot (needs a camera for "exits frame left"-style moves).
        walks: dict[str, tuple[tuple[float, float], tuple[float, float]]] = {}
        for name in visible:
            p = places[name]
            text = " ".join(_actions(spec, name)).lower()
            origin = (p.x, p.y)
            walking = bool(WALK.search(text)) and p.pose != "lie"
            if entering.get(name) == i and (
                door := next((m for m in st.marks if "door" in m.name), None)
            ):
                origin, walking = (door.x, door.y), True
            if not walking:
                continue
            goal = (p.x, p.y) if entering.get(name) == i else _walk_target(
                name, text, p, st, places, provisional, spec)  # fmt: skip
            if goal is None:
                continue
            # Nobody covers more ground than a brisk walk allows in the shot's length.
            reach = 1.3 * spec.duration_s
            if math.dist(origin, goal) > reach:
                k = reach / math.dist(origin, goal)
                goal = (
                    origin[0] + (goal[0] - origin[0]) * k,
                    origin[1] + (goal[1] - origin[1]) * k,
                )
            walks[name] = (origin, goal)

        main_walk = walks.get(subjects[0]) if subjects else None
        base = _place_camera(spec, subjects, start, heights, line, st, aspect, notes, main_walk)

        actors: list[ActorSpec] = []
        follow: list[tuple[int, Vec3]] = []
        speakers = {d.character for d in spec.dialogue}
        for name in visible:
            p = places[name]
            text = " ".join(_actions(spec, name)).lower()
            keys = [ActorKey(frame=1, x=p.x, y=p.y, yaw=p.yaw, pose=p.pose,
                             talking=name in speakers)]  # fmt: skip
            if name in walks:
                (sx, sy), goal = walks[name]
                dist = math.dist((sx, sy), goal)
                yaw = _yaw_to((sx, sy), goal) if dist > 0.05 else p.yaw
                keys[0] = keys[0].model_copy(update={"x": sx, "y": sy})
                arrive = min(frames, max(2, round(dist / 1.3 * ctx.fps)))
                end_pose = "sit" if SIT.search(text) else "stand"
                keys[0] = keys[0].model_copy(update={"yaw": yaw, "pose": "walk"})
                keys.append(ActorKey(frame=arrive, x=goal[0], y=goal[1], yaw=yaw, pose="walk",
                                     talking=name in speakers))  # fmt: skip
                if arrive < frames:
                    keys.append(ActorKey(frame=arrive + 1, x=goal[0], y=goal[1], yaw=yaw,
                                         pose=end_pose, talking=name in speakers))  # fmt: skip
                p.x, p.y, p.yaw, p.pose = goal[0], goal[1], yaw, end_pose
                p.mark = next((m.name for m in st.marks
                               if math.dist((m.x, m.y), goal) < 0.1), None)  # fmt: skip
                if subjects and name == subjects[0]:
                    eye_z = heights[name] * EYE["stand"]
                    follow = [(k.frame, (k.x, k.y, eye_z)) for k in keys]
                    notes.append(f"{name.title()} walks {spec.movement_direction}"
                                 if spec.movement_direction != "none" else f"{name.title()} moves")  # fmt: skip
            else:
                new_pose = None
                for pattern, pose in ((LIE, "lie"), (CROUCH, "crouch"), (SIT, "sit"),
                                      (STAND, "stand"), (LEAN, "lean")):  # fmt: skip
                    if pattern.search(text):
                        new_pose = pose
                        break
                gesture = "point" if POINT.search(text) else "reach" if REACH.search(text) else None
                if new_pose and new_pose != p.pose:
                    mid = max(2, frames // 3)
                    keys.append(keys[0].model_copy(update={"frame": mid, "pose": new_pose}))
                    p.pose = new_pose
                if gesture and frames >= 6:
                    base_pose = p.pose
                    keys.append(keys[0].model_copy(update={"frame": max(2, int(frames * 0.35)),
                                                           "pose": gesture}))  # fmt: skip
                    keys.append(keys[0].model_copy(update={"frame": max(3, int(frames * 0.8)),
                                                           "pose": base_pose}))  # fmt: skip
            keys.sort(key=lambda k: k.frame)
            idx = ctx.character_order.index(name) if name in ctx.character_order else len(actors)
            prop = next((pp.prop for pp in spec.continuity.props_in_hand if pp.character == name),
                        None)  # fmt: skip
            actors.append(ActorSpec(
                name=name, color=BEAUTY_COLORS[idx % len(BEAUTY_COLORS)],
                mask_color=MASK_COLORS[idx % len(MASK_COLORS)], height=heights[name],
                prop=prop, keys=keys,
            ))  # fmt: skip

        seed = seeds[i] if i < len(seeds) else i
        camera = _camera_keys(spec, base, frames, aspect, follow, seed)
        focus = base.target
        lights, world_color, world_strength, tod = _lights(spec, info, st, ctx, focus, base)

        boxes = [BoxSpec(name=b.name, shape=b.shape, size=b.size, location=b.location,
                         rotation_z=b.rotation_z, color=b.color)
                 for b in [*st.shell(), *st.props]]  # fmt: skip
        if st.interior:
            boxes = _wild_walls(boxes, camera, st)

        first = camera[0]
        notes.insert(0, _camera_note(spec, first, line, start, subjects))
        for a in actors:
            sx, _, depth = project((a.keys[0].x, a.keys[0].y, 1.2), first, aspect)
            if depth > 0 and abs(sx) <= 1.2:
                where = "left" if sx < -0.33 else "right" if sx > 0.33 else "centre"
                notes.append(f"{a.name.title()} frame {where}, {a.keys[0].pose}")
        notes.append(f"{st.name.title()} set, {tod} light")

        layouts.append(ShotLayout(
            label=labels[i] if i < len(labels) else str(i + 1), heading=info.heading,
            set_name=st.name, fps=ctx.fps, frames=frames, width=ctx.width, height=ctx.height,
            boxes=boxes, actors=actors, camera=camera, lights=lights,
            world_color=world_color, world_strength=world_strength, notes=notes,
        ))  # fmt: skip
    return layouts


def _wild_walls(boxes: list[BoxSpec], camera: list[CamKey], st: SetTemplate) -> list[BoxSpec]:
    """Pull any wall the camera ends up behind, as on a studio set."""
    hw, hd = st.width / 2 - 0.05, st.depth / 2 - 0.05
    xs = [k.location[0] for k in camera]
    ys = [k.location[1] for k in camera]
    drop = set()
    if max(ys) > hd:
        drop.add("wall_back")
    if min(xs) < -hw:
        drop.add("wall_left")
    if max(xs) > hw:
        drop.add("wall_right")
    return [b for b in boxes if b.name not in drop]


def _camera_note(spec: ShotSpec, cam: CamKey, line: _Line, places: dict[str, Place],
                 subjects: list[str]) -> str:  # fmt: skip
    dist = math.dist(cam.location, cam.target)
    who = ", ".join(s.title() for s in subjects) or "the set"
    side = {"A": "side A of the line", "B": "side B of the line", "neutral": "on the line"}
    return (f"{spec.size.replace('_', ' ')} on {who}: {cam.lens_mm:.0f}mm, {dist:.1f} m away, "
            f"camera {cam.location[2]:.1f} m high, {side[spec.camera_side]}, "
            f"{spec.angle.replace('_', ' ')}, {spec.camera_move.replace('_', ' ')}")  # fmt: skip
