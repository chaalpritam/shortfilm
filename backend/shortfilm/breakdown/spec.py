"""The structured shot spec every later stage reads.

Kept to plain types (no dict fields, no numeric constraints) so the same models can be used as
an LLM structured-output schema. Range checks happen in ``normalize_spec`` instead.
"""

from typing import Literal

from pydantic import BaseModel, Field

ShotSize = Literal[
    "extreme_wide", "wide", "full", "medium_wide", "medium", "medium_close", "close",
    "extreme_close", "insert", "over_the_shoulder", "two_shot",
]  # fmt: skip
CameraAngle = Literal["eye_level", "high", "low", "overhead", "dutch", "pov"]
CameraMove = Literal[
    "static", "pan", "tilt", "push_in", "pull_out", "dolly", "truck", "crane", "handheld",
    "steadicam", "zoom",
]  # fmt: skip
# Which side of the line of action the camera is on. Keep it constant within a scene unless
# a neutral shot (on the line, or a move across it) bridges the change.
CameraSide = Literal["A", "B", "neutral"]
ScreenDirection = Literal["left", "right", "toward_camera", "away_from_camera", "none"]

SIZE_LENS_MM = {
    "extreme_wide": 18, "wide": 24, "full": 28, "medium_wide": 32, "medium": 35,
    "medium_close": 50, "close": 85, "extreme_close": 100, "insert": 100,
    "over_the_shoulder": 50, "two_shot": 35,
}  # fmt: skip
CLOSE_SIZES = {"medium_close", "close", "extreme_close", "over_the_shoulder"}
WIDE_SIZES = {"extreme_wide", "wide", "full", "medium_wide"}


class DialogueLine(BaseModel):
    character: str
    line: str


class BlockingBeat(BaseModel):
    character: str
    action: str = Field(description="What they do during the shot")
    position: str = Field(
        description="Where they are in the set and in frame, e.g. 'behind counter, frame left'"
    )


class Eyeline(BaseModel):
    character: str
    looks: ScreenDirection = Field(description="Direction the character looks on screen")


class WardrobeState(BaseModel):
    character: str
    wardrobe: str


class PropInHand(BaseModel):
    character: str
    prop: str


class PhysicalState(BaseModel):
    character: str
    state: str = Field(description="Injuries, dirt, wet hair, tears, makeup changes…")


class Continuity(BaseModel):
    time_of_day: str = ""
    weather: str = ""
    wardrobe: list[WardrobeState] = []
    props_in_hand: list[PropInHand] = []
    physical_state: list[PhysicalState] = []
    notes: str = ""


class ShotSpec(BaseModel):
    description: str = Field("", description="What the audience sees, in one or two sentences")
    size: ShotSize = "medium"
    angle: CameraAngle = "eye_level"
    lens_mm: int = Field(35, description="Focal length on a full-frame camera")
    camera_move: CameraMove = "static"
    camera_side: CameraSide = "A"
    subjects: list[str] = Field(default=[], description="Characters (or props) the shot is about")
    dialogue: list[DialogueLine] = []
    blocking: list[BlockingBeat] = []
    eyelines: list[Eyeline] = []
    movement_direction: ScreenDirection = "none"
    duration_s: float = 3.0
    mood: str = ""
    lighting: str = ""
    continuity: Continuity = Continuity()


class CharacterNote(BaseModel):
    name: str
    description: str = Field(description="Age, build, look: what a casting or image prompt needs")
    wardrobe: str = Field(description="What they wear in this scene")


class PlaceNote(BaseModel):
    name: str
    description: str


class SceneBreakdown(BaseModel):
    synopsis: str = Field(description="One-sentence summary of the scene")
    shots: list[ShotSpec]
    characters: list[CharacterNote] = []
    locations: list[PlaceNote] = []
    props: list[PlaceNote] = []


def normalize_spec(spec: ShotSpec) -> ShotSpec:
    """Clamp values a model (or a user) might get wrong."""
    spec.duration_s = round(min(max(spec.duration_s or 3.0, 0.5), 60.0), 2)
    if not spec.lens_mm or not 8 <= spec.lens_mm <= 600:
        spec.lens_mm = SIZE_LENS_MM.get(spec.size, 35)
    spec.subjects = [s.strip().upper() for s in spec.subjects if s.strip()]
    for line in spec.dialogue:
        line.character = line.character.strip().upper()
    for beat in spec.blocking:
        beat.character = beat.character.strip().upper()
    for eye in spec.eyelines:
        eye.character = eye.character.strip().upper()
    return spec
