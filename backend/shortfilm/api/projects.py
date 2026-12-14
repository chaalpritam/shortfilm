"""Projects, scenes and shots."""

import json
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, delete, func, select, update

from shortfilm.api.deps import (
    SessionDep,
    StorageDep,
    project_or_404,
    scene_in_project,
    shot_in_project,
)
from shortfilm.api.settings import validate_stage_choices
from shortfilm.assets import recompute_stale
from shortfilm.breakdown.lint import Issue, lint_across_scenes, lint_scene
from shortfilm.costs import CostSummary, summarize
from shortfilm.lookdev.look import Look
from shortfilm.models import (
    ACTIVE_JOB_STATUSES,
    Asset,
    AssetInput,
    BibleEntry,
    CostEntry,
    Job,
    Project,
    QAReport,
    QualityMode,
    ReviewNote,
    Scene,
    Shot,
    SoundCue,
    Timeline,
    utcnow,
)

router = APIRouter(prefix="/api/projects", tags=["projects"])


# ---------- schemas ----------


class ProjectCreate(BaseModel):
    name: str
    description: str = ""
    fps: int = 24
    aspect_ratio: str = "16:9"
    quality_mode: QualityMode = QualityMode.draft
    budget_usd: float | None = None


class ProjectUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    fps: int | None = None
    aspect_ratio: str | None = None
    quality_mode: QualityMode | None = None
    budget_usd: float | None = None
    provider_overrides: dict[str, str] | None = None
    look: dict | None = None


class SceneCreate(BaseModel):
    heading: str = ""
    location: str = ""
    int_ext: str = ""
    time_of_day: str = ""
    synopsis: str = ""
    budget_usd: float | None = None


class SceneUpdate(BaseModel):
    heading: str | None = None
    location: str | None = None
    int_ext: str | None = None
    time_of_day: str | None = None
    synopsis: str | None = None
    locked: bool | None = None
    budget_usd: float | None = None
    index: int | None = None


class ShotCreate(BaseModel):
    spec: dict[str, Any] = {}
    duration_s: float = 3.0


class ShotUpdate(BaseModel):
    spec: dict[str, Any] | None = None
    duration_s: float | None = None
    provider_overrides: dict[str, str] | None = None
    index: int | None = None


def _apply(obj, update: BaseModel) -> None:
    for key, value in update.model_dump(exclude_unset=True).items():
        setattr(obj, key, value)


def _ensure_unlocked(scene: Scene) -> None:
    if scene.locked:
        raise HTTPException(409, "Scene is locked; unlock it to make changes")


def _next_index(session: Session, model, **where) -> int:
    stmt = select(func.max(model.index))
    for key, value in where.items():
        stmt = stmt.where(getattr(model, key) == value)
    current = session.exec(stmt).one()
    return 0 if current is None else current + 1


# ---------- projects ----------


@router.get("")
def list_projects(session: SessionDep) -> list[Project]:
    return list(session.exec(select(Project).order_by(Project.created_at.desc())))


@router.post("", status_code=201)
def create_project(body: ProjectCreate, session: SessionDep, storage: StorageDep) -> Project:
    project = Project(**body.model_dump())
    session.add(project)
    session.commit()
    session.refresh(project)
    storage.create(project.id)
    return project


@router.get("/{project_id}")
def get_project(project_id: str, session: SessionDep) -> Project:
    return project_or_404(session, project_id)


@router.patch("/{project_id}")
def update_project(project_id: str, body: ProjectUpdate, session: SessionDep) -> Project:
    project = project_or_404(session, project_id)
    if body.provider_overrides is not None:
        body.provider_overrides = validate_stage_choices(body.provider_overrides)
    if body.look is not None:
        try:
            body.look = Look.model_validate(body.look).model_dump()
        except ValueError as exc:
            raise HTTPException(400, f"Look: {exc}") from exc
    _apply(project, body)
    project.updated_at = utcnow()
    session.add(project)
    session.commit()
    session.refresh(project)
    return project


@router.delete("/{project_id}", status_code=204)
def delete_project(project_id: str, session: SessionDep, storage: StorageDep) -> None:
    project_or_404(session, project_id)
    active = select(Job.id).where(Job.project_id == project_id, Job.status.in_(ACTIVE_JOB_STATUSES))
    if session.exec(active).first():
        raise HTTPException(409, "Project has queued or running jobs; cancel them first")
    # Scenes point at their script asset and assets point at scenes: break the cycle first.
    session.exec(update(Scene).where(Scene.project_id == project_id).values(script_asset_id=None))
    session.exec(delete(BibleEntry).where(BibleEntry.project_id == project_id))
    asset_ids = select(Asset.id).where(Asset.project_id == project_id)
    session.exec(delete(AssetInput).where(AssetInput.asset_id.in_(asset_ids)))
    session.exec(delete(AssetInput).where(AssetInput.input_asset_id.in_(asset_ids)))
    for table in (QAReport, ReviewNote, SoundCue, Timeline):
        session.exec(delete(table).where(table.project_id == project_id))
    session.exec(delete(Asset).where(Asset.project_id == project_id))
    session.exec(delete(CostEntry).where(CostEntry.project_id == project_id))
    session.exec(delete(Job).where(Job.project_id == project_id))
    scene_ids = select(Scene.id).where(Scene.project_id == project_id)
    session.exec(delete(Shot).where(Shot.scene_id.in_(scene_ids)))
    session.exec(delete(Scene).where(Scene.project_id == project_id))
    session.exec(delete(Project).where(Project.id == project_id))
    session.commit()
    storage.delete(project_id)


# ---------- scenes ----------


@router.get("/{project_id}/scenes")
def list_scenes(project_id: str, session: SessionDep) -> list[Scene]:
    project_or_404(session, project_id)
    stmt = select(Scene).where(Scene.project_id == project_id).order_by(Scene.index)
    return list(session.exec(stmt))


@router.post("/{project_id}/scenes", status_code=201)
def create_scene(project_id: str, body: SceneCreate, session: SessionDep) -> Scene:
    project_or_404(session, project_id)
    scene = Scene(
        project_id=project_id,
        index=_next_index(session, Scene, project_id=project_id),
        **body.model_dump(),
    )
    session.add(scene)
    session.commit()
    session.refresh(scene)
    return scene


@router.patch("/{project_id}/scenes/{scene_id}")
def update_scene(project_id: str, scene_id: str, body: SceneUpdate, session: SessionDep) -> Scene:
    scene = scene_in_project(session, project_id, scene_id)
    changes = body.model_dump(exclude_unset=True)
    # Locking/unlocking is always allowed; other edits need the scene unlocked.
    if set(changes) - {"locked"}:
        _ensure_unlocked(scene)
    _apply(scene, body)
    session.add(scene)
    session.commit()
    session.refresh(scene)
    return scene


@router.delete("/{project_id}/scenes/{scene_id}", status_code=204)
def delete_scene(project_id: str, scene_id: str, session: SessionDep) -> None:
    scene = scene_in_project(session, project_id, scene_id)
    _ensure_unlocked(scene)
    has_assets = session.exec(select(Asset.id).where(Asset.scene_id == scene_id)).first()
    if has_assets:
        raise HTTPException(409, "Scene has assets; delete them first")
    shot_ids = select(Shot.id).where(Shot.scene_id == scene_id)
    for table in (ReviewNote, SoundCue):
        session.exec(delete(table).where(table.shot_id.in_(shot_ids)))
    session.exec(delete(Shot).where(Shot.scene_id == scene_id))
    session.delete(scene)
    session.commit()


# ---------- shots ----------


@router.get("/{project_id}/scenes/{scene_id}/shots")
def list_shots(project_id: str, scene_id: str, session: SessionDep) -> list[Shot]:
    scene_in_project(session, project_id, scene_id)
    stmt = select(Shot).where(Shot.scene_id == scene_id).order_by(Shot.index)
    return list(session.exec(stmt))


@router.post("/{project_id}/scenes/{scene_id}/shots", status_code=201)
def create_shot(project_id: str, scene_id: str, body: ShotCreate, session: SessionDep) -> Shot:
    scene = scene_in_project(session, project_id, scene_id)
    _ensure_unlocked(scene)
    shot = Shot(
        scene_id=scene_id,
        index=_next_index(session, Shot, scene_id=scene_id),
        **body.model_dump(),
    )
    session.add(shot)
    session.commit()
    session.refresh(shot)
    return shot


@router.patch("/{project_id}/shots/{shot_id}")
def update_shot(project_id: str, shot_id: str, body: ShotUpdate, session: SessionDep) -> Shot:
    scene, shot = shot_in_project(session, project_id, shot_id)
    _ensure_unlocked(scene)
    if body.provider_overrides is not None:
        body.provider_overrides = validate_stage_choices(body.provider_overrides)
    _apply(shot, body)
    session.add(shot)
    session.flush()
    # A changed spec makes assets generated from the old spec stale.
    recompute_stale(session, project_id)
    session.commit()
    session.refresh(shot)
    return shot


@router.delete("/{project_id}/shots/{shot_id}", status_code=204)
def delete_shot(project_id: str, shot_id: str, session: SessionDep) -> None:
    scene, shot = shot_in_project(session, project_id, shot_id)
    _ensure_unlocked(scene)
    if session.exec(select(Asset.id).where(Asset.shot_id == shot_id)).first():
        raise HTTPException(409, "Shot has assets; delete them first")
    for table in (ReviewNote, SoundCue):
        session.exec(delete(table).where(table.shot_id == shot_id))
    session.delete(shot)
    session.commit()


# ---------- costs ----------


@router.get("/{project_id}/costs")
def project_costs(project_id: str, session: SessionDep) -> CostSummary:
    return summarize(session, project_or_404(session, project_id))


# ---------- shot list editing & checks ----------


class ShotOrder(BaseModel):
    shot_ids: list[str]


@router.post("/{project_id}/scenes/{scene_id}/shots/reorder")
def reorder_shots(
    project_id: str, scene_id: str, body: ShotOrder, session: SessionDep
) -> list[Shot]:
    scene = scene_in_project(session, project_id, scene_id)
    _ensure_unlocked(scene)
    shots = {s.id: s for s in session.exec(select(Shot).where(Shot.scene_id == scene_id))}
    if sorted(body.shot_ids) != sorted(shots):
        raise HTTPException(400, "shot_ids must list every shot in the scene exactly once")
    for i, shot_id in enumerate(body.shot_ids):
        shots[shot_id].index = i
        session.add(shots[shot_id])
    session.commit()
    return list(session.exec(select(Shot).where(Shot.scene_id == scene_id).order_by(Shot.index)))


@router.post("/{project_id}/shots/{shot_id}/duplicate", status_code=201)
def duplicate_shot(project_id: str, shot_id: str, session: SessionDep) -> Shot:
    """Insert a copy right after this shot, e.g. to split it in two."""
    scene, shot = shot_in_project(session, project_id, shot_id)
    _ensure_unlocked(scene)
    later = session.exec(
        select(Shot).where(Shot.scene_id == scene.id, Shot.index > shot.index)
    ).all()
    for other in later:
        other.index += 1
        session.add(other)
    copy = Shot(
        scene_id=scene.id,
        index=shot.index + 1,
        spec=json.loads(json.dumps(shot.spec)),
        duration_s=shot.duration_s,
        provider_overrides=dict(shot.provider_overrides),
    )
    session.add(copy)
    session.commit()
    session.refresh(copy)
    return copy


@router.get("/{project_id}/lint")
def lint_project(project_id: str, session: SessionDep, scene_id: str | None = None) -> list[Issue]:
    """Film-grammar and continuity advice for the shot lists."""
    project_or_404(session, project_id)
    scenes = list(
        session.exec(select(Scene).where(Scene.project_id == project_id).order_by(Scene.index))
    )
    by_scene = {
        s.id: list(session.exec(select(Shot).where(Shot.scene_id == s.id).order_by(Shot.index)))
        for s in scenes
    }
    issues = lint_across_scenes(scenes, by_scene)
    for scene in scenes:
        issues += lint_scene(scene, by_scene[scene.id])
    if scene_id:
        issues = [i for i in issues if i.scene_id == scene_id]
    order = {"error": 0, "warning": 1, "info": 2}
    index = {s.id: s.index for s in scenes}
    return sorted(issues, key=lambda i: (index.get(i.scene_id, 0), order[i.severity]))
