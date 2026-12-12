"""Script upload and import, and the project Bible."""

import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel
from sqlmodel import select

from shortfilm.api.deps import SessionDep, StorageDep, get_or_404, project_or_404
from shortfilm.assets import create_asset
from shortfilm.models import Asset, AssetKind, BibleEntry, BibleKind, Scene, utcnow
from shortfilm.script import ScriptFormatError, parse_script
from shortfilm.script.importer import ImportConflict, import_screenplay
from shortfilm.storage import ProjectStorage

router = APIRouter(prefix="/api/projects/{project_id}", tags=["script"])

MAX_SCRIPT_BYTES = 20 * 1024 * 1024


class ScriptView(BaseModel):
    asset: Asset
    summary: dict[str, Any]


class ImportRequest(BaseModel):
    replace: bool = False


class BibleCreate(BaseModel):
    kind: BibleKind
    name: str
    description: str = ""
    attributes: dict[str, Any] = {}


class BibleUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    attributes: dict[str, Any] | None = None


def _active_script(session, project_id: str) -> Asset | None:
    stmt = select(Asset).where(
        Asset.project_id == project_id, Asset.kind == AssetKind.script, Asset.is_active
    )
    return session.exec(stmt).first()


def load_script(storage: ProjectStorage, asset: Asset):
    path = storage.resolve(asset.project_id, asset.path)
    return parse_script(asset.meta.get("filename", path.name), path.read_bytes())


# ---------- script ----------


@router.post("/script", status_code=201)
async def upload_script(
    project_id: str, session: SessionDep, storage: StorageDep, file: UploadFile = File(...)
) -> ScriptView:
    """Store a new script version and report what was parsed. Does not touch scenes yet."""
    project_or_404(session, project_id)
    data = await file.read(MAX_SCRIPT_BYTES + 1)
    if len(data) > MAX_SCRIPT_BYTES:
        raise HTTPException(413, "Script file is larger than 20 MB")
    filename = file.filename or "script.fountain"
    try:
        play = parse_script(filename, data)
    except ScriptFormatError as exc:
        raise HTTPException(400, str(exc)) from exc

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp) / "script"
        tmp_path.write_bytes(data)
        asset = create_asset(
            session,
            storage,
            project_id=project_id,
            kind=AssetKind.script,
            source_file=tmp_path,
            filename=filename,
            move=True,
            mime_type=file.content_type,
            provider="upload",
            meta={"filename": filename, "format": play.format, "title": play.title},
        )
    return ScriptView(asset=asset, summary=play.summary())


@router.get("/script")
def get_script(project_id: str, session: SessionDep, storage: StorageDep) -> ScriptView | None:
    project_or_404(session, project_id)
    asset = _active_script(session, project_id)
    if asset is None:
        return None
    return ScriptView(asset=asset, summary=load_script(storage, asset).summary())


@router.post("/script/import")
def import_script(
    project_id: str, body: ImportRequest, session: SessionDep, storage: StorageDep
) -> list[Scene]:
    """Create scenes (and starter Bible entries) from the active script version."""
    project_or_404(session, project_id)
    asset = _active_script(session, project_id)
    if asset is None:
        raise HTTPException(400, "Upload a script first")
    try:
        return import_screenplay(
            session, project_id, load_script(storage, asset), asset.id, body.replace
        )
    except ImportConflict as exc:
        raise HTTPException(409, str(exc)) from exc


# ---------- bible ----------


def _entry(session, project_id: str, entry_id: str) -> BibleEntry:
    entry = get_or_404(session, BibleEntry, entry_id)
    if entry.project_id != project_id:
        raise HTTPException(404, "Bible entry not found in project")
    return entry


@router.get("/bible")
def list_bible(
    project_id: str, session: SessionDep, kind: BibleKind | None = None
) -> list[BibleEntry]:
    project_or_404(session, project_id)
    stmt = select(BibleEntry).where(BibleEntry.project_id == project_id)
    if kind:
        stmt = stmt.where(BibleEntry.kind == kind)
    return list(session.exec(stmt.order_by(BibleEntry.kind, BibleEntry.name)))


def _ensure_unique(
    session, project_id: str, kind: BibleKind, name: str, skip_id: str | None = None
):
    clash = session.exec(
        select(BibleEntry).where(
            BibleEntry.project_id == project_id, BibleEntry.kind == kind, BibleEntry.name == name
        )
    ).first()
    if clash and clash.id != skip_id:
        raise HTTPException(409, f"A {kind} named {name!r} already exists")


@router.post("/bible", status_code=201)
def create_bible_entry(project_id: str, body: BibleCreate, session: SessionDep) -> BibleEntry:
    project_or_404(session, project_id)
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "Name is required")
    _ensure_unique(session, project_id, body.kind, name)
    entry = BibleEntry(project_id=project_id, **{**body.model_dump(), "name": name})
    session.add(entry)
    session.commit()
    session.refresh(entry)
    return entry


@router.patch("/bible/{entry_id}")
def update_bible_entry(
    project_id: str, entry_id: str, body: BibleUpdate, session: SessionDep
) -> BibleEntry:
    entry = _entry(session, project_id, entry_id)
    changes = body.model_dump(exclude_unset=True)
    if "name" in changes:
        changes["name"] = (changes["name"] or "").strip()
        if not changes["name"]:
            raise HTTPException(400, "Name is required")
        _ensure_unique(session, project_id, entry.kind, changes["name"], skip_id=entry.id)
    for key, value in changes.items():
        setattr(entry, key, value)
    entry.updated_at = utcnow()
    session.add(entry)
    session.commit()
    session.refresh(entry)
    return entry


@router.delete("/bible/{entry_id}", status_code=204)
def delete_bible_entry(project_id: str, entry_id: str, session: SessionDep) -> None:
    session.delete(_entry(session, project_id, entry_id))
    session.commit()
