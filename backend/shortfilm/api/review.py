"""Phase 6: notes on a cut or a take, and a package to send someone for their notes.

The package is a zip holding one web page, the video and the shot list. It opens in any browser
with no server and no account. The reviewer writes notes against the picture, saves them to a
file and sends that back; importing it adds the notes here.
"""

import json
import shutil
import tempfile
import zipfile
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError
from sqlmodel import select

from shortfilm.api.assets import _asset
from shortfilm.api.deps import (
    SessionDep,
    StorageDep,
    get_or_404,
    project_or_404,
    shot_in_project,
)
from shortfilm.models import Asset, AssetKind, ReviewNote, Scene, Shot
from shortfilm.storage import safe_filename

router = APIRouter(prefix="/api/projects/{project_id}/notes", tags=["review"])
PAGE = Path(__file__).parent.parent / "review_page.html"
SHAREABLE = {AssetKind.final_cut, AssetKind.animatic, AssetKind.video_take}
MAX_NOTES_BYTES = 2_000_000
MAX_NOTES = 2000


class NoteBody(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    at_s: float | None = Field(None, ge=0, le=36_000)
    author: str = Field("", max_length=80)
    asset_id: str | None = None
    shot_id: str | None = None


class NoteUpdate(BaseModel):
    text: str | None = Field(None, min_length=1, max_length=5000)
    resolved: bool | None = None


class NotesFile(BaseModel):
    asset_id: str
    notes: list[NoteBody] = Field(max_length=MAX_NOTES)


def _shot_at(cut: list[dict], at_s: float | None) -> str | None:
    """Which shot a moment of a cut belongs to."""
    if at_s is None:
        return None
    return next((c["shot_id"] for c in reversed(cut) if c["start_s"] <= at_s), None)


def _new_note(session, project_id: str, body: NoteBody) -> ReviewNote:
    shot_id = body.shot_id
    if body.shot_id:
        shot_in_project(session, project_id, body.shot_id)
    if body.asset_id:
        asset = _asset(session, project_id, body.asset_id)
        found = asset.shot_id or _shot_at((asset.meta or {}).get("cut") or [], body.at_s)
        # The cut may be older than the shot list: only point at shots that still exist.
        if not shot_id and found and session.get(Shot, found):
            shot_id = found
    return ReviewNote(project_id=project_id, **{**body.model_dump(), "shot_id": shot_id,
                                                "text": body.text.strip()})  # fmt: skip


def _note(session, project_id: str, note_id: str) -> ReviewNote:
    note = get_or_404(session, ReviewNote, note_id)
    if note.project_id != project_id:
        raise HTTPException(404, f"Note {note_id} not found in project")
    return note


@router.get("")
def list_notes(project_id: str, session: SessionDep, asset_id: str | None = None,
               shot_id: str | None = None, open_only: bool = False) -> list[ReviewNote]:  # fmt: skip
    project_or_404(session, project_id)
    stmt = select(ReviewNote).where(ReviewNote.project_id == project_id)
    if asset_id:
        stmt = stmt.where(ReviewNote.asset_id == asset_id)
    if shot_id:
        stmt = stmt.where(ReviewNote.shot_id == shot_id)
    if open_only:
        stmt = stmt.where(ReviewNote.resolved == False)
    return list(session.exec(stmt.order_by(ReviewNote.at_s, ReviewNote.created_at)))


@router.post("", status_code=201)
def add_note(project_id: str, body: NoteBody, session: SessionDep) -> ReviewNote:
    project_or_404(session, project_id)
    note = _new_note(session, project_id, body)
    if not note.text:
        raise HTTPException(400, "Write something in the note")
    session.add(note)
    session.commit()
    session.refresh(note)
    return note


@router.patch("/{note_id}")
def update_note(project_id: str, note_id: str, body: NoteUpdate, session: SessionDep) -> ReviewNote:
    note = _note(session, project_id, note_id)
    for key, value in body.model_dump(exclude_none=True).items():
        setattr(note, key, value)
    session.add(note)
    session.commit()
    session.refresh(note)
    return note


@router.delete("/{note_id}", status_code=204)
def delete_note(project_id: str, note_id: str, session: SessionDep) -> None:
    session.delete(_note(session, project_id, note_id))
    session.commit()


# ---------- sending a cut out, and getting notes back ----------


def _page(data: dict) -> str:
    """The review page with its data filled in. ``<`` is escaped so text can't end the script."""
    body = json.dumps(data).replace("<", "\\u003c")
    return PAGE.read_text().replace("/*DATA*/null", body)


def _title(session, project_name: str, asset: Asset) -> str:
    if asset.shot_id:
        shot = session.get(Shot, asset.shot_id)
        scene = session.get(Scene, shot.scene_id)
        return f"{project_name}: shot {scene.index + 1}.{shot.index + 1}, take {asset.version}"
    what = "animatic" if asset.kind == AssetKind.animatic else "cut"
    return f"{project_name}: {what} {asset.version}"


@router.get("/package/{asset_id}")
def review_package(project_id: str, asset_id: str, session: SessionDep, storage: StorageDep,
                   background: BackgroundTasks, with_notes: bool = False) -> FileResponse:  # fmt: skip
    """A zip to send a reviewer. Existing notes stay out of it unless asked for."""
    project = project_or_404(session, project_id)
    asset = _asset(session, project_id, asset_id)
    if asset.kind not in SHAREABLE or not asset.path:
        raise HTTPException(400, "Only cuts, animatics and takes can be sent for review")
    video = storage.resolve(project_id, asset.path)
    if not video.exists():
        raise HTTPException(404, "The video file is missing on disk")
    if shutil.disk_usage(tempfile.gettempdir()).free < video.stat().st_size + 100_000_000:
        raise HTTPException(507, "Not enough disk space to make the package")
    title = _title(session, project.name, asset)
    notes = list_notes(project_id, session, asset_id=asset_id) if with_notes else []
    page = _page({
        "asset_id": asset.id, "title": title, "video": f"film{video.suffix}",
        "shots": [{"label": c["label"], "start_s": c["start_s"]}
                  for c in (asset.meta or {}).get("cut") or []],
        "notes": [n.model_dump(include={"text", "at_s", "author"}) for n in notes],
    })  # fmt: skip
    folder = Path(tempfile.mkdtemp(prefix="shortfilm-"))
    background.add_task(shutil.rmtree, folder, ignore_errors=True)
    name = safe_filename(title.replace(":", ""))
    out = folder / "review.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:  # video doesn't compress
        z.writestr(f"{name}/Open me.html", page)
        z.write(video, f"{name}/film{video.suffix}")
    return FileResponse(out, media_type="application/zip", filename=f"{name}.zip",
                        background=background)  # fmt: skip


@router.post("/import", status_code=201)
async def import_notes(project_id: str, session: SessionDep,
                       file: UploadFile = File(...)) -> list[ReviewNote]:  # fmt: skip
    """Add the notes a reviewer sent back. Importing the same file twice adds nothing new."""
    project_or_404(session, project_id)
    raw = await file.read(MAX_NOTES_BYTES + 1)
    if len(raw) > MAX_NOTES_BYTES:
        raise HTTPException(413, "That notes file is too big")
    try:
        data = NotesFile.model_validate_json(raw)
    except ValidationError as exc:
        raise HTTPException(400, "This is not a notes file from a review page") from exc
    _asset(session, project_id, data.asset_id)
    have = {(n.author, n.at_s, n.text) for n in list_notes(project_id, session, data.asset_id)}
    added = []
    for body in data.notes:
        note = _new_note(session, project_id, body.model_copy(update={
            "asset_id": data.asset_id, "shot_id": None}))  # fmt: skip
        if note.text and (note.author, note.at_s, note.text) not in have:
            have.add((note.author, note.at_s, note.text))
            session.add(note)
            added.append(note)
    session.commit()
    for note in added:
        session.refresh(note)
    return added
