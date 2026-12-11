"""Shared FastAPI dependencies and lookups."""

from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlmodel import Session

from shortfilm.db import get_session
from shortfilm.models import Project, Scene, Shot
from shortfilm.storage import ProjectStorage

SessionDep = Annotated[Session, Depends(get_session)]


def get_storage(request: Request) -> ProjectStorage:
    return request.app.state.storage


StorageDep = Annotated[ProjectStorage, Depends(get_storage)]


def get_or_404[T](session: Session, model: type[T], id_: str) -> T:
    obj = session.get(model, id_)
    if obj is None:
        raise HTTPException(404, f"{model.__name__} {id_} not found")
    return obj


def scene_in_project(session: Session, project_id: str, scene_id: str) -> Scene:
    scene = get_or_404(session, Scene, scene_id)
    if scene.project_id != project_id:
        raise HTTPException(404, f"Scene {scene_id} not found in project")
    return scene


def shot_in_project(session: Session, project_id: str, shot_id: str) -> tuple[Scene, Shot]:
    shot = get_or_404(session, Shot, shot_id)
    scene = scene_in_project(session, project_id, shot.scene_id)
    return scene, shot


def project_or_404(session: Session, project_id: str) -> Project:
    return get_or_404(session, Project, project_id)
