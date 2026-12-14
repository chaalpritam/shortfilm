"""Which video model suits a shot: what kind of shot it is, and which model tends to win there.

The starting order is the plan's judgement about each model. Approved takes then count as
votes: once a model has won enough shots of one kind, it goes first for that kind. The user
can always pick another.
"""

from collections import Counter
from typing import Literal

from pydantic import BaseModel
from sqlmodel import Session, select

from shortfilm.breakdown.spec import CLOSE_SIZES, WIDE_SIZES, ShotSpec
from shortfilm.models import Asset, AssetKind

ShotKind = Literal["dialogue", "controlled_move", "action", "landscape", "insert", "general"]
KIND_LABELS: dict[str, str] = {
    "dialogue": "Dialogue close-up", "controlled_move": "Controlled camera move",
    "action": "Action", "landscape": "Landscape", "insert": "Insert or detail",
    "general": "General",
}  # fmt: skip
# Model and why, best first.
ORDER: dict[str, list[tuple[str, str]]] = {
    "dialogue": [("kling", "natural faces and mouths"), ("seedance", "good performances"),
                 ("veo", "clean light on faces")],
    "controlled_move": [("wan-vace", "follows the blockout's camera exactly"),
                        ("seedance", "handles big camera moves"), ("kling", "smooth moves")],
    "action": [("seedance", "strong body motion"), ("wan-vace", "keeps the blocked moves"),
               ("kling", "believable motion")],
    "landscape": [("veo", "best at places, light and weather"), ("seedance", "wide camera moves"),
                  ("kling", "clean detail")],
    "insert": [("kling", "steady small detail"), ("seedance", "follows the prompt closely"),
               ("veo", "realistic surfaces")],
    "general": [("seedance", "a good all-rounder"), ("kling", "natural people"),
                ("veo", "realistic light")],
}  # fmt: skip
PLACEHOLDER = ("mock-video", "placeholder only: moves the keyframe, no AI")
WINS_TO_LEAD = 3
CAMERA_PATHS = {"dolly", "truck", "crane", "steadicam", "push_in", "pull_out"}


class Suggestion(BaseModel):
    provider: str
    name: str
    reason: str
    mode: str | None = None
    estimate_usd: float | None = None  # for one take
    wins: int = 0  # approved takes of this kind of shot, in every project
    ready: bool = False
    problem: str | None = None  # why it can't make this shot now


def classify(spec: ShotSpec) -> ShotKind:
    moving_people = bool(spec.blocking) or spec.movement_direction != "none"
    if spec.size == "insert":
        return "insert"
    if not spec.subjects and not spec.blocking and not spec.dialogue:
        return "landscape" if spec.size in WIDE_SIZES else "insert"
    if spec.dialogue and spec.size in CLOSE_SIZES | {"medium", "two_shot"}:
        return "dialogue"
    if spec.camera_move in CAMERA_PATHS:
        return "controlled_move"
    if moving_people and spec.size in WIDE_SIZES:
        return "action"
    return "general"


def wins(session: Session) -> dict[str, Counter[str]]:
    """Approved takes per kind of shot and maker, over every project in the app."""
    table: dict[str, Counter[str]] = {}
    takes = session.exec(select(Asset).where(Asset.kind == AssetKind.video_take))
    for take in takes:
        meta = take.meta or {}
        if meta.get("approved") and meta.get("shot_kind") and take.provider != "mock-video":
            table.setdefault(meta["shot_kind"], Counter())[maker(take)] += 1
    return table


def maker(take: Asset) -> str:
    """The provider, or what the user says they made an uploaded take with."""
    return take.model if take.provider == "manual" and take.model else take.provider or "manual"


def rank(kind: ShotKind, won: Counter[str]) -> list[tuple[str, str]]:
    """Every video model for this kind of shot with a reason, best first."""
    order = list(ORDER[kind])
    known = [p for p, _ in order]
    order += [(p, "can do it, not its strength") for p in dict.fromkeys(
        p for rows in ORDER.values() for p, _ in rows) if p not in known]  # fmt: skip
    leaders = {p for p, n in won.items() if n >= WINS_TO_LEAD}
    ranked = sorted(
        order, key=lambda row: (row[0] not in leaders, -won[row[0]] if row[0] in leaders else 0)
    )
    ranked = [
        (p, f"won {won[p]} of your {KIND_LABELS[kind].lower()} shots") if p in leaders else (p, why)
        for p, why in ranked
    ]
    return [*ranked, PLACEHOLDER]
