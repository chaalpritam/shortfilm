"""Provider adapter interfaces.

Every external model (image, video, TTS, LLM, vision QA) sits behind one of these interfaces,
so a project or a single shot can switch models without touching pipeline code.
"""

from abc import ABC, abstractmethod
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from shortfilm.models import QualityMode, Stage

if TYPE_CHECKING:
    from shortfilm.jobs.context import JobContext


class ProviderType(StrEnum):
    image = "image"
    video = "video"
    tts = "tts"
    sound = "sound"
    lipsync = "lipsync"
    llm = "llm"
    vision = "vision"
    blockout = "blockout"


class ImageMode(StrEnum):
    text_to_image = "text_to_image"
    reference_images = "reference_images"  # identity / style references
    control = "control"  # depth / pose / edge guided composition
    edit = "edit"  # inpaint / instruction edit


class VideoMode(StrEnum):
    text_to_video = "text_to_video"
    image_to_video = "image_to_video"
    first_last_frame = "first_last_frame"
    video_to_video = "video_to_video"  # restyle / control from the blockout


class ProviderInfo(BaseModel):
    id: str
    name: str
    type: ProviderType
    stages: list[Stage]
    modes: list[str] = []
    secrets: list[str] = []  # names of API keys this provider needs
    # Keys it uses when present but can work without (e.g. falls back to the environment).
    optional_secrets: list[str] = []
    implemented: bool = True  # False = listed in the catalog, adapter not written yet
    upload_only: bool = False  # the user supplies files by hand (no API call)
    max_duration_s: float | None = None
    # Clip lengths a video model can make, when it only offers some; shortest first.
    durations_s: list[float] = []
    # Frame shapes a video model can make (empty = any).
    aspect_ratios: list[str] = []
    notes: str = ""
    # Picked first when no default is set for a stage (e.g. free local tools over mocks).
    preferred: bool = False
    # Set when the provider cannot run on this machine right now (e.g. Blender not found).
    problem: str | None = None


class ImageRequest(BaseModel):
    prompt: str
    negative_prompt: str = ""
    mode: ImageMode = ImageMode.text_to_image
    reference_images: list[Path] = []
    control_image: Path | None = None
    control_type: str | None = None  # depth | pose | canny | composition
    width: int = 1280
    height: int = 720
    count: int = Field(default=1, ge=1, le=8)
    seed: int | None = None
    quality: QualityMode = QualityMode.draft


class VideoRequest(BaseModel):
    prompt: str
    mode: VideoMode = VideoMode.image_to_video
    first_frame: Path | None = None
    last_frame: Path | None = None
    control_video: Path | None = None
    reference_images: list[Path] = []
    duration_s: float = Field(default=4.0, gt=0, le=60)
    fps: int = 24
    width: int = 1280
    height: int = 720
    seed: int | None = None
    quality: QualityMode = QualityMode.draft
    negative_prompt: str = ""
    with_audio: bool = False  # ask the model for its own sound, if it makes any


class GeneratedFile(BaseModel):
    path: Path
    mime_type: str
    seed: int | None = None
    model: str | None = None
    cost_usd: float = 0.0


class ProviderError(RuntimeError):
    pass


class ContentRefused(ProviderError):
    """The service's content filter turned the request down."""


class Provider(ABC):
    info: ProviderInfo

    def missing_secrets(self, secrets: dict[str, str]) -> list[str]:
        return [name for name in self.info.secrets if not secrets.get(name)]

    def problem(self) -> str | None:
        """Why this provider cannot run here right now, or None if it can."""
        return None

    def current_info(self) -> ProviderInfo:
        problem = self.problem()
        return self.info.model_copy(update={"problem": problem}) if problem else self.info


class ImageProvider(Provider):
    @abstractmethod
    def estimate(self, req: ImageRequest) -> float: ...

    @abstractmethod
    async def generate(
        self, req: ImageRequest, ctx: "JobContext", secrets: dict[str, str]
    ) -> list[GeneratedFile]: ...


class VideoProvider(Provider):
    def clip_length(self, wanted_s: float) -> float:
        """How long a clip this model returns when asked for at least ``wanted_s``."""
        lengths = self.info.durations_s
        return (
            next((d for d in lengths if d >= wanted_s - 0.01), lengths[-1]) if lengths else wanted_s
        )

    @abstractmethod
    def estimate(self, req: VideoRequest) -> float: ...

    @abstractmethod
    async def generate(
        self, req: VideoRequest, ctx: "JobContext", secrets: dict[str, str]
    ) -> list[GeneratedFile]: ...
