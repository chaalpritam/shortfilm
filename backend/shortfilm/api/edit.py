"""Phase 5: the edit, its sounds, exports, and bringing an edit back from another app."""

from fastapi import APIRouter, File, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from sqlmodel import select

from shortfilm.api.deps import (
    SessionDep,
    StorageDep,
    get_or_404,
    project_or_404,
    shot_in_project,
)
from shortfilm.edit.export import FORMATS, export, media_map
from shortfilm.edit.roundtrip import ImportResult, TimelineError, read_otio
from shortfilm.edit.timeline import Clip, EditSettings, EditView, load, resolve, save
from shortfilm.models import Asset, AssetKind, SoundCue
from shortfilm.storage import safe_filename

router = APIRouter(prefix="/api/projects/{project_id}/edit", tags=["edit"])
MAX_TIMELINE_BYTES = 20_000_000


@router.get("")
def get_edit(project_id: str, session: SessionDep) -> EditView:
    return resolve(session, project_or_404(session, project_id))


class ClipList(BaseModel):
    clips: list[Clip]


@router.put("/clips")
def put_clips(project_id: str, body: ClipList, session: SessionDep) -> EditView:
    """Replace the whole list: order, trims, transitions, hidden shots."""
    project = project_or_404(session, project_id)
    row = load(session, project_id)
    known = {c["shot_id"] for c in row.clips}
    if unknown := {c.shot_id for c in body.clips} - known:
        raise HTTPException(400, f"Not shots of this film: {', '.join(sorted(unknown))}")
    if len({c.id for c in body.clips}) != len(body.clips):
        raise HTTPException(400, "Every clip needs its own id")
    before = [c["shot_id"] for c in row.clips]
    after = [c.shot_id for c in body.clips]
    row.custom_order = row.custom_order or before != after
    row.clips = [c.model_dump() for c in body.clips]
    save(session, row)
    return resolve(session, project)


@router.patch("/settings")
def patch_settings(project_id: str, body: dict, session: SessionDep) -> EditView:
    project = project_or_404(session, project_id)
    row = load(session, project_id)
    try:
        settings = EditSettings.model_validate({**(row.settings or {}), **body})
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    for asset_id in (settings.lut_asset_id, settings.match_asset_id):
        if asset_id:
            _asset(session, project_id, asset_id)
    row.settings = settings.model_dump()
    save(session, row)
    return resolve(session, project)


@router.post("/reset")
def reset_edit(project_id: str, session: SessionDep) -> EditView:
    """Back to the shot list: script order, full lengths, straight cuts. Settings stay."""
    project = project_or_404(session, project_id)
    row = load(session, project_id)
    row.clips, row.custom_order = [], False
    save(session, row)
    return resolve(session, project)


def _asset(session, project_id: str, asset_id: str) -> Asset:
    asset = get_or_404(session, Asset, asset_id)
    if asset.project_id != project_id:
        raise HTTPException(404, f"Asset {asset_id} not found in project")
    return asset


# ---------- sounds in the film ----------


class CueBody(BaseModel):
    asset_id: str
    shot_id: str | None = None
    at_s: float = Field(0.0, ge=-60, le=7200)
    duration_s: float | None = Field(None, gt=0, le=7200)
    loop: bool = False
    gain_db: float = Field(0.0, ge=-60, le=12)
    fade_s: float = Field(0.0, ge=0, le=10)


def _check_cue(session, project_id: str, body: CueBody) -> None:
    asset = _asset(session, project_id, body.asset_id)
    if asset.kind not in (AssetKind.music, AssetKind.sfx):
        raise HTTPException(400, "Only music and effects can be placed in the film")
    if body.shot_id:
        shot_in_project(session, project_id, body.shot_id)


@router.post("/cues", status_code=201)
def add_cue(project_id: str, body: CueBody, session: SessionDep) -> SoundCue:
    project_or_404(session, project_id)
    _check_cue(session, project_id, body)
    cue = SoundCue(project_id=project_id, **body.model_dump())
    session.add(cue)
    session.commit()
    session.refresh(cue)
    return cue


def _cue(session, project_id: str, cue_id: str) -> SoundCue:
    cue = get_or_404(session, SoundCue, cue_id)
    if cue.project_id != project_id:
        raise HTTPException(404, f"Sound {cue_id} not found in project")
    return cue


@router.put("/cues/{cue_id}")
def update_cue(project_id: str, cue_id: str, body: CueBody, session: SessionDep) -> SoundCue:
    cue = _cue(session, project_id, cue_id)
    _check_cue(session, project_id, body)
    for key, value in body.model_dump().items():
        setattr(cue, key, value)
    session.add(cue)
    session.commit()
    session.refresh(cue)
    return cue


@router.delete("/cues/{cue_id}", status_code=204)
def delete_cue(project_id: str, cue_id: str, session: SessionDep) -> None:
    session.delete(_cue(session, project_id, cue_id))
    session.commit()


# ---------- other editing apps ----------


def _assets_in(session, view: EditView) -> dict[str, Asset]:
    ids = {c.source.asset_id for c in [*view.clips, *view.hidden]} | {c.asset_id for c in view.cues}
    ids |= {c.voice.asset_id for c in view.clips if c.voice}
    return {a.id: a for a in session.exec(select(Asset).where(Asset.id.in_([i for i in ids if i])))}


@router.get("/export/{fmt}")
def export_edit(project_id: str, fmt: str, session: SessionDep, storage: StorageDep) -> Response:
    project = project_or_404(session, project_id)
    if fmt not in FORMATS:
        raise HTTPException(404, f"Formats are {', '.join(FORMATS)}")
    view = resolve(session, project)
    if not view.clips:
        raise HTTPException(409, "There is nothing in the edit yet")
    files = media_map(view, _assets_in(session, view), lambda p: storage.resolve(project_id, p))
    _, mime, ext = FORMATS[fmt]
    filename = safe_filename(project.name) + ext
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    return Response(export(view, files, project.name, fmt), media_type=mime, headers=headers)


class ImportView(ImportResult):
    applied: bool = False


@router.post("/import")
async def import_edit(project_id: str, session: SessionDep, storage: StorageDep,
                      file: UploadFile = File(...), apply: bool = False) -> ImportView:  # fmt: skip
    """Read an .otio from Resolve, Premiere or another app. Only changes the edit with ``apply``."""
    project = project_or_404(session, project_id)
    raw = await file.read(MAX_TIMELINE_BYTES + 1)
    if len(raw) > MAX_TIMELINE_BYTES:
        raise HTTPException(413, "That timeline file is too big")
    view = resolve(session, project)
    files = {a.id: storage.resolve(project_id, a.path) for a in _assets_in(session, view).values()
             if a.path}  # fmt: skip
    try:
        result = read_otio(raw.decode("utf-8", errors="replace"), view, files)
    except TimelineError as exc:
        raise HTTPException(400, str(exc)) from exc
    if apply:
        row = load(session, project_id)
        row.clips, row.custom_order = [c.model_dump() for c in result.clips], True
        save(session, row)
    return ImportView(**result.model_dump(), applied=apply)
