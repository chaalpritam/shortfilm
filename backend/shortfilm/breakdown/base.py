"""Breakdown provider interface and the context each scene is broken down with."""

from abc import abstractmethod
from typing import TYPE_CHECKING

from pydantic import BaseModel

from shortfilm.breakdown.spec import Continuity, SceneBreakdown
from shortfilm.providers.base import Provider

if TYPE_CHECKING:
    from shortfilm.jobs.context import JobContext


class BibleNote(BaseModel):
    kind: str
    name: str
    description: str = ""
    attributes: dict = {}


class BreakdownRequest(BaseModel):
    heading: str
    int_ext: str = ""
    location: str = ""
    time_of_day: str = ""
    scene_index: int
    scene_count: int
    scene_text: str  # the scene in screenplay format
    elements: list[dict] = []  # parsed elements (rule-based provider uses these)
    characters: list[str] = []
    bible: list[BibleNote] = []
    # Continuity at the end of the previous scene, so state carries across cuts.
    previous_continuity: Continuity | None = None
    previous_heading: str = ""
    aspect_ratio: str = "16:9"
    style_notes: str = ""


class BreakdownResult(BaseModel):
    breakdown: SceneBreakdown
    cost_usd: float = 0.0
    model: str | None = None


class BreakdownProvider(Provider):
    @abstractmethod
    def estimate(self, requests: list[BreakdownRequest]) -> float: ...

    @abstractmethod
    async def breakdown_scene(
        self, req: BreakdownRequest, ctx: "JobContext", secrets: dict[str, str]
    ) -> BreakdownResult: ...


def scene_to_screenplay(heading: str, elements: list[dict]) -> str:
    """Render parsed elements back into plain screenplay text for a language model."""
    out = [heading or "(UNTITLED SCENE)", ""]
    for el in elements:
        kind = el.get("type")
        if kind == "dialogue":
            cue = el.get("character", "")
            if el.get("extension"):
                cue += f" ({el['extension']})"
            out.append(cue)
            if el.get("parenthetical"):
                out.append(el["parenthetical"])
            out.append(el.get("text", ""))
        elif kind == "transition":
            out.append(el.get("text", "").upper())
        else:
            out.append(el.get("text", ""))
        out.append("")
    return "\n".join(out).strip() + "\n"
