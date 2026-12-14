"""Assets: list versions, pick the active one, upload (manual provider), download, delete."""

import tempfile
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlmodel import select

from shortfilm.api.deps import SessionDep, StorageDep, get_or_404, project_or_404
from shortfilm.assets import (
    AssetError,
    create_asset,
    delete_asset,
    dependents_of,
    inputs_of,
    set_active,
)
from shortfilm.audio.job import probe_duration
from shortfilm.models import Asset, AssetKind
from shortfilm.providers.base import ProviderError
from shortfilm.video.lipsync import carried

router = APIRouter(prefix="/api/projects/{project_id}/assets", tags=["assets"])
TIMED = {AssetKind.video_take, AssetKind.dialogue_audio, AssetKind.music, AssetKind.sfx}


class AssetDetail(BaseModel):
    asset: Asset
    inputs: list[Asset]
    dependents: list[Asset]


class AssetUpdate(BaseModel):
    notes: str | None = None


def _asset(session, project_id: str, asset_id: str) -> Asset:
    asset = get_or_404(session, Asset, asset_id)
    if asset.project_id != project_id:
        raise HTTPException(404, f"Asset {asset_id} not found in project")
    return asset


@router.get("")
def list_assets(
    project_id: str,
    session: SessionDep,
    scene_id: str | None = None,
    shot_id: str | None = None,
    kind: AssetKind | None = None,
    active_only: bool = False,
    stale_only: bool = False,
) -> list[Asset]:
    project_or_404(session, project_id)
    stmt = select(Asset).where(Asset.project_id == project_id)
    if scene_id:
        stmt = stmt.where(Asset.scene_id == scene_id)
    if shot_id:
        stmt = stmt.where(Asset.shot_id == shot_id)
    if kind:
        stmt = stmt.where(Asset.kind == kind)
    if active_only:
        stmt = stmt.where(Asset.is_active)
    if stale_only:
        stmt = stmt.where(Asset.stale)
    stmt = stmt.order_by(Asset.kind, Asset.slot, Asset.version.desc())
    return list(session.exec(stmt))


@router.post("/upload", status_code=201)
async def upload_asset(
    project_id: str,
    session: SessionDep,
    storage: StorageDep,
    file: UploadFile = File(...),
    kind: AssetKind = Form(...),
    slot: str = Form("main"),
    scene_id: str | None = Form(None),
    shot_id: str | None = Form(None),
    inputs: str = Form(""),  # comma-separated asset ids
    prompt: str | None = Form(None),
    provider: str = Form("manual"),
    model: str | None = Form(None),  # what it was made with, e.g. "Midjourney video"
    notes: str = Form(""),
    from_take: str | None = Form(None),  # the take this is a finished version of (lip-sync, grade)
) -> Asset:
    """Add a version by hand, e.g. an image generated in Midjourney's own UI."""
    project_or_404(session, project_id)
    kept: dict = {}
    if from_take:
        source = _asset(session, project_id, from_take)
        if source.kind != AssetKind.video_take or kind != source.kind:
            raise HTTPException(400, "from_take needs a video take")
        shot_id = source.shot_id
        kept = {**carried(source), "lipsync_of": source.id}
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp) / "upload"
        with tmp_path.open("wb") as fh:
            while chunk := await file.read(1 << 20):
                fh.write(chunk)
        try:
            return create_asset(
                session,
                storage,
                project_id=project_id,
                kind=kind,
                slot=slot,
                scene_id=scene_id or None,
                shot_id=shot_id or None,
                inputs=[i for i in inputs.split(",") if i.strip()],
                source_file=tmp_path,
                filename=file.filename,
                move=True,
                mime_type=file.content_type,
                provider=provider,
                model=model or None,
                meta={**_measure(tmp_path, kind), **_named(file.filename, kind), **kept},
                prompt=prompt,
                notes=notes,
            )
        except AssetError as exc:
            raise HTTPException(400, str(exc)) from exc


def _named(filename: str | None, kind: AssetKind) -> dict:
    """Music and effects are picked from a list, so they need a name."""
    return (
        {"name": Path(filename or "Sound").stem} if kind in (AssetKind.music, AssetKind.sfx) else {}
    )


def _measure(path: Path, kind: AssetKind) -> dict:
    """Clips and sounds keep their length, so the edit knows how much there is to use."""
    if kind not in TIMED:
        return {}
    try:
        return {"duration_s": round(probe_duration(path), 3)}
    except ProviderError:
        return {}  # kept anyway; the quality check says what is wrong with it


@router.get("/{asset_id}")
def get_asset(project_id: str, asset_id: str, session: SessionDep) -> AssetDetail:
    asset = _asset(session, project_id, asset_id)
    return AssetDetail(
        asset=asset,
        inputs=inputs_of(session, asset_id),
        dependents=dependents_of(session, asset_id),
    )


@router.patch("/{asset_id}")
def update_asset(project_id: str, asset_id: str, body: AssetUpdate, session: SessionDep) -> Asset:
    asset = _asset(session, project_id, asset_id)
    if body.notes is not None:
        asset.notes = body.notes
    session.add(asset)
    session.commit()
    session.refresh(asset)
    return asset


@router.post("/{asset_id}/activate")
def activate_asset(project_id: str, asset_id: str, session: SessionDep) -> Asset:
    return set_active(session, _asset(session, project_id, asset_id))


@router.get("/{asset_id}/file")
def asset_file(project_id: str, asset_id: str, session: SessionDep, storage: StorageDep):
    asset = _asset(session, project_id, asset_id)
    if not asset.path:
        raise HTTPException(404, "Asset has no file")
    path = storage.resolve(project_id, asset.path)
    if not path.exists():
        raise HTTPException(404, "Asset file is missing on disk")
    return FileResponse(path, media_type=asset.mime_type)


@router.delete("/{asset_id}", status_code=204)
def remove_asset(project_id: str, asset_id: str, session: SessionDep, storage: StorageDep):
    try:
        delete_asset(session, storage, _asset(session, project_id, asset_id))
    except AssetError as exc:
        raise HTTPException(409, str(exc)) from exc
