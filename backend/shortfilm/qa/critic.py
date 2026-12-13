"""Critics: who judges a picture. Every review starts with the measured checks; a vision model
adds what can't be measured (is this the same person, are the hands right, does it play)."""

from abc import abstractmethod
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel

from shortfilm.models import Stage
from shortfilm.providers.base import Provider, ProviderError, ProviderInfo, ProviderType
from shortfilm.qa.measure import Box
from shortfilm.qa.report import Check

if TYPE_CHECKING:
    from shortfilm.jobs.context import JobContext


class Reference(BaseModel):
    role: str  # composition | character | location | style
    label: str
    path: Path


class CriticRequest(BaseModel):
    title: str
    brief: str  # what the shot asks for: the prompt it was made from
    expected: list[str] = []  # characters who should be in frame
    references: list[Reference] = []
    frames: list[Path] = []  # one still, or frames sampled from a clip in order
    is_clip: bool = False
    # Several pictures will be judged against the same references: worth caching them.
    reuse_references: bool = False


class CriticResult(BaseModel):
    checks: list[Check] = []
    summary: str = ""
    boxes: dict[str, Box] = {}  # where each expected character was found
    extras: int = 0  # people who should not be there
    located: bool = False  # whether the critic looked for people at all
    cost_usd: float = 0.0
    model: str | None = None


class CriticDeclined(ProviderError):
    """The model would not judge this one picture; the rest of the batch can go on."""

    def __init__(self, message: str, cost_usd: float = 0.0, model: str | None = None):
        super().__init__(message)
        self.cost_usd = cost_usd
        self.model = model


class Critic(Provider):
    @abstractmethod
    def estimate(self, req: CriticRequest) -> float: ...

    @abstractmethod
    async def review(
        self, req: CriticRequest, ctx: "JobContext", secrets: dict[str, str]
    ) -> CriticResult: ...


class MeasuredCritic(Critic):
    """Adds nothing to the measured checks, so a review is free and offline."""

    info = ProviderInfo(
        id="measured",
        name="Measured checks (offline)",
        type=ProviderType.vision,
        stages=[Stage.qa],
        preferred=True,
        notes="Free: size, shape, exposure, blank frames, clip length, and whether the outlines "
        "line up with the blockout. Does not judge faces, continuity or artifacts.",
    )

    def estimate(self, req: CriticRequest) -> float:
        return 0.0

    async def review(self, req: CriticRequest, ctx, secrets) -> CriticResult:
        return CriticResult()
