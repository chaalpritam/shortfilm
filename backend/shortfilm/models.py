"""Database models.

Project → Scene → Shot form the film's structure. Everything the pipeline produces is an
Asset: versioned, with one active version per (owner, kind, slot), its inputs recorded in
AssetInput so a change upstream can mark everything downstream as stale.
"""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from sqlalchemy import JSON, Column, UniqueConstraint
from sqlmodel import Field, SQLModel


def new_id() -> str:
    return uuid4().hex[:12]


def utcnow() -> datetime:
    return datetime.now(UTC)


class Stage(StrEnum):
    """Pipeline stages, in order. Used for provider defaults and the UI."""

    breakdown = "breakdown"
    storyboard = "storyboard"
    dialogue = "dialogue"
    blockout = "blockout"
    lookdev = "lookdev"
    keyframes = "keyframes"
    qa = "qa"
    video = "video"
    sound = "sound"
    lipsync = "lipsync"
    assembly = "assembly"


class QualityMode(StrEnum):
    draft = "draft"  # low-res / cheap models, for iterating
    final = "final"  # full quality, for the approved cut


class AssetKind(StrEnum):
    script = "script"
    shot_list = "shot_list"
    storyboard = "storyboard"
    dialogue_audio = "dialogue_audio"
    music = "music"  # score: temp for the animatic, then the film's
    sfx = "sfx"  # sound effects and ambience
    animatic = "animatic"
    blockout_video = "blockout_video"
    control_pass = "control_pass"
    reference_character = "reference_character"
    reference_location = "reference_location"
    look_frame = "look_frame"
    keyframe = "keyframe"
    blockout_scene = "blockout_scene"  # the .blend file a blockout was rendered from
    video_take = "video_take"
    final_cut = "final_cut"
    other = "other"


class JobStatus(StrEnum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"


ACTIVE_JOB_STATUSES = (JobStatus.queued, JobStatus.running)


class Project(SQLModel, table=True):
    id: str = Field(default_factory=new_id, primary_key=True)
    name: str
    description: str = ""
    fps: int = 24
    aspect_ratio: str = "16:9"
    quality_mode: QualityMode = QualityMode.draft
    budget_usd: float | None = None  # None = no limit
    # Stage name → provider id, overriding the global defaults for this project.
    provider_overrides: dict[str, str] = Field(default_factory=dict, sa_column=Column(JSON))
    # The look bible (see shortfilm.lookdev.look.Look): style, palette, film stock, lens…
    look: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class Scene(SQLModel, table=True):
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    index: int
    heading: str = ""  # e.g. "INT. KITCHEN - NIGHT"
    location: str = ""
    int_ext: str = ""
    time_of_day: str = ""
    synopsis: str = ""
    locked: bool = False
    budget_usd: float | None = None
    scene_number: str | None = None
    characters: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    # Parsed script elements (action / dialogue / transition) for this scene.
    elements: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    # Not a DB foreign key (it would make a scene↔asset cycle); delete_asset guards it.
    script_asset_id: str | None = Field(default=None, index=True)
    created_at: datetime = Field(default_factory=utcnow)


class Shot(SQLModel, table=True):
    id: str = Field(default_factory=new_id, primary_key=True)
    scene_id: str = Field(foreign_key="scene.id", index=True)
    index: int
    # Free-form shot spec: shot size, lens, camera move, blocking beats, duration,
    # dialogue, continuity state… Its schema firms up in Phase 1.
    spec: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    duration_s: float = 3.0
    # Stage name → provider id for this shot only.
    provider_overrides: dict[str, str] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow)


class Asset(SQLModel, table=True):
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    scene_id: str | None = Field(default=None, foreign_key="scene.id", index=True)
    shot_id: str | None = Field(default=None, foreign_key="shot.id", index=True)
    kind: AssetKind
    # Distinguishes parallel assets of one kind on one owner, e.g. "first"/"last" keyframe,
    # "depth"/"pose" control pass, or a character name for a reference sheet.
    slot: str = "main"
    version: int = 1
    is_active: bool = False
    stale: bool = False
    path: str | None = None  # relative to the project folder
    mime_type: str | None = None
    # Reproducibility: everything needed to recreate this asset.
    provider: str | None = None
    model: str | None = None
    prompt: str | None = None
    seed: int | None = None
    params: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    meta: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    cost_usd: float = 0.0
    job_id: str | None = Field(default=None, foreign_key="job.id")
    notes: str = ""
    created_at: datetime = Field(default_factory=utcnow)


class AssetInput(SQLModel, table=True):
    """Lineage edge: `asset_id` was produced using `input_asset_id`."""

    asset_id: str = Field(foreign_key="asset.id", primary_key=True)
    input_asset_id: str = Field(foreign_key="asset.id", primary_key=True, index=True)


class Job(SQLModel, table=True):
    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    scene_id: str | None = Field(default=None, foreign_key="scene.id")
    shot_id: str | None = Field(default=None, foreign_key="shot.id")
    kind: str  # handler name, e.g. "demo.render"
    status: JobStatus = JobStatus.queued
    progress: float = 0.0  # 0..1
    message: str = ""
    params: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    result: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    error: str | None = None
    estimated_cost_usd: float = 0.0
    actual_cost_usd: float = 0.0
    created_at: datetime = Field(default_factory=utcnow)
    started_at: datetime | None = None
    finished_at: datetime | None = None


class QAReport(SQLModel, table=True):
    """One review of one picture or clip. Re-reviewing adds a row; the newest counts."""

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    asset_id: str = Field(foreign_key="asset.id", index=True)
    job_id: str | None = Field(default=None, foreign_key="job.id")
    provider: str  # the critic
    model: str | None = None
    verdict: str  # pass | warn | fail
    score: int
    summary: str = ""
    checks: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    # What it was compared with; the review is out of date once any of it changes.
    compared_with: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    shot_spec_hash: str | None = None
    cost_usd: float = 0.0
    # The user's own call, which beats the verdict: "accepted" or "rejected".
    decision: str | None = None
    created_at: datetime = Field(default_factory=utcnow)


class Timeline(SQLModel, table=True):
    """The film's edit (see shortfilm.edit.timeline). One per project."""

    project_id: str = Field(foreign_key="project.id", primary_key=True)
    clips: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    settings: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    # False: clips follow the shot list's order. True once the user has reordered the edit.
    custom_order: bool = False
    updated_at: datetime = Field(default_factory=utcnow)


class SoundCue(SQLModel, table=True):
    """Music or an effect placed in the film, from the film's start or a shot's."""

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    asset_id: str = Field(foreign_key="asset.id", index=True)
    shot_id: str | None = Field(default=None, foreign_key="shot.id", index=True)
    at_s: float = 0.0  # after the start of the shot (or the film)
    duration_s: float | None = None  # None = to the end of the sound (looped: of the shot/film)
    loop: bool = False
    gain_db: float = 0.0
    fade_s: float = 0.0  # in and out
    created_at: datetime = Field(default_factory=utcnow)


class ReviewNote(SQLModel, table=True):
    """A remark about a moment of a cut, a take or a picture."""

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    asset_id: str | None = Field(default=None, foreign_key="asset.id", index=True)
    shot_id: str | None = Field(default=None, foreign_key="shot.id", index=True)
    at_s: float | None = None  # seconds into the clip
    author: str = ""
    text: str
    resolved: bool = False
    created_at: datetime = Field(default_factory=utcnow)


class CostEntry(SQLModel, table=True):
    """One billable call to a provider. Project spend is the sum of these."""

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    scene_id: str | None = Field(default=None, foreign_key="scene.id", index=True)
    job_id: str | None = Field(default=None, foreign_key="job.id")
    provider: str
    model: str | None = None
    amount_usd: float
    description: str = ""
    created_at: datetime = Field(default_factory=utcnow)


class AppSetting(SQLModel, table=True):
    """App-wide settings (not secrets), e.g. default provider per stage."""

    key: str = Field(primary_key=True)
    value: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))


class BibleKind(StrEnum):
    character = "character"
    location = "location"
    prop = "prop"


class BibleEntry(SQLModel, table=True):
    """A character, location or prop that must look the same in every shot.

    Phase 1 fills names and descriptions from the script; Phase 3 adds locked reference sheets.
    """

    __table_args__ = (UniqueConstraint("project_id", "kind", "name"),)

    id: str = Field(default_factory=new_id, primary_key=True)
    project_id: str = Field(foreign_key="project.id", index=True)
    kind: BibleKind
    name: str
    description: str = ""
    # Free-form details: age, look, default wardrobe, key props, colour notes…
    attributes: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
